package main

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"net/http"
	"os"
	"syscall"
)

const apkName = "DEV-NET-latest.apk"
const maxAPKBytes = 64 << 20

type appRelease struct {
	Package string `json:"package"`
	Code    int    `json:"code"`
	Version string `json:"version"`
	SHA256  string `json:"sha256"`
	Bytes   int64  `json:"bytes"`
}

// Read metadata from the same opened APK that will be served. Publishing renames
// the complete file atomically, so a request cannot cross two releases.
func releaseHeader(f *os.File, size int64) (appRelease, error) {
	var release appRelease
	if size < 1 || size > maxAPKBytes {
		return release, errors.New("invalid APK size")
	}
	z, err := zip.NewReader(f, size)
	if err != nil {
		return release, err
	}
	entry, err := z.Open("assets/devnet-release.json")
	if err != nil {
		return release, err
	}
	defer entry.Close()
	b, err := io.ReadAll(io.LimitReader(entry, 1025))
	if err != nil || len(b) > 1024 || json.Unmarshal(b, &release) != nil ||
		release.Package != "com.wilko.devnet.mobile" || release.Code < 1 || release.Version == "" {
		return release, errors.New("invalid release metadata")
	}
	return release, nil
}

func readRelease(f *os.File, size int64) (appRelease, error) {
	release, err := releaseHeader(f, size)
	if err != nil {
		return release, err
	}
	h := sha256.New()
	if _, err = io.Copy(h, io.NewSectionReader(f, 0, size)); err != nil {
		return release, err
	}
	release.SHA256 = hex.EncodeToString(h.Sum(nil))
	release.Bytes = size
	return release, nil
}

func serveAppRelease(w http.ResponseWriter, r *http.Request, op string) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		http.Error(w, "Read-only release", 405)
		return
	}
	root, err := releaseRoot()
	if err != nil {
		http.Error(w, "Router SD card is offline", 503)
		return
	}
	defer root.Close()
	f, err := root.OpenFile(apkName, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		http.Error(w, "No published app", 503)
		return
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || uint64(info.Sys().(*syscall.Stat_t).Dev) != card || info.Sys().(*syscall.Stat_t).Nlink != 1 {
		http.Error(w, "Invalid release file", 503)
		return
	}
	if op == "app-version" {
		header, err := releaseHeader(f, info.Size())
		if err != nil {
			http.Error(w, "No published version available", 503)
			return
		}
		respond(w, map[string]any{"code": header.Code, "version": header.Version})
		return
	}
	release, err := readRelease(f, info.Size())
	if err != nil {
		http.Error(w, "The next app release is not ready", 503)
		return
	}
	if op == "app-release" {
		respond(w, release)
		return
	}
	q := r.URL.Query()
	if q.Get("name") != apkName || q.Get("sha256") != release.SHA256 {
		http.Error(w, "The release changed. Check for updates again.", 409)
		return
	}
	w.Header().Set("Content-Type", "application/vnd.android.package-archive")
	w.Header().Set("Content-Disposition", `attachment; filename="DEV-NET-latest.apk"`)
	http.ServeContent(w, r, apkName, info.ModTime(), f)
}

func releaseAt(name string) (appRelease, error) {
	var release appRelease
	f, err := os.Open(name)
	if err != nil {
		return release, err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil {
		return release, err
	}
	return readRelease(f, info.Size())
}

// The first publication can replace an APK made before embedded metadata existed.
// Later publications must advance the version or retry the exact same build.
func checkPublish(candidate, current string) error {
	next, err := releaseAt(candidate)
	if err != nil {
		return errors.New("candidate has no valid DEV-NET release metadata")
	}
	old, err := releaseAt(current)
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if next.Code > old.Code || next.SHA256 == old.SHA256 {
		return nil
	}
	return errors.New("this version code was already published or superseded")
}
