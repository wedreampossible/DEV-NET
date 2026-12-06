package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"syscall"
	"time"
	"unicode"
	"unsafe"
)

const records = "/etc/devnet-media/passes"
const pageSize = 100
const card = 179<<8 | 3

var exports = map[string]string{"WILKO": "/tmp/wilko-smb-export", "STUDIO": "/tmp/wilko-studio-export"}

type Pass struct {
	ID          string `json:"id"`
	Secret      string `json:"secret"`
	Library     string `json:"library"`
	Folder      string `json:"folder"`
	Mode        string `json:"mode"`
	Enabled     bool   `json:"enabled"`
	Remote      bool   `json:"remote"`
	Until       int64  `json:"until"`
	FolderInode uint64 `json:"inode"`
}
type Entry struct {
	Name string `json:"name"`
	Dir  bool   `json:"dir"`
	Size int64  `json:"size"`
}
type Page struct {
	Items []Entry `json:"items"`
	Next  int     `json:"next"`
}

func token(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}
func validID(id string) bool { _, err := hex.DecodeString(id); return len(id) == 24 && err == nil }
func validName(s string) bool {
	return s != "" && len(s) <= 255 && s != "." && s != ".." && !strings.HasPrefix(s, ".devnet-upload-") && !strings.ContainsAny(s, "/\\") && strings.IndexFunc(s, unicode.IsControl) < 0
}
func statID(info os.FileInfo) (uint64, uint64) {
	st := info.Sys().(*syscall.Stat_t)
	return uint64(st.Dev), st.Ino
}
func components(s string) ([]string, error) {
	if s == "" {
		return nil, nil
	}
	if len(s) > 4096 {
		return nil, errors.New("Folder path is too long")
	}
	parts := strings.Split(s, "/")
	for _, p := range parts {
		if !validName(p) {
			return nil, errors.New("Invalid folder name")
		}
	}
	return parts, nil
}

// Pin each real directory before resolving the next name. Renaming a directory
// or replacing it with a symlink cannot redirect an already opened Root.
func descend(base *os.Root, folder string, device uint64) (*os.Root, error) {
	parts, err := components(folder)
	if err != nil {
		return nil, err
	}
	dir, err := base.OpenRoot(".")
	if err != nil {
		return nil, err
	}
	for _, part := range parts {
		fi, e := dir.Lstat(part)
		if e != nil || !fi.IsDir() {
			dir.Close()
			return nil, os.ErrNotExist
		}
		next, e := dir.OpenRoot(part)
		dir.Close()
		if e != nil {
			return nil, e
		}
		opened, e := next.Stat(".")
		if e != nil || !os.SameFile(fi, opened) {
			next.Close()
			return nil, os.ErrNotExist
		}
		dev, _ := statID(opened)
		if dev != device {
			next.Close()
			return nil, os.ErrPermission
		}
		dir = next
	}
	return dir, nil
}

// Move a regular file between pinned directories on the same library. Linux
// RENAME_NOREPLACE gives SMB and web clients the same atomic collision check.
func moveFile(base, source *os.Root, name, destination string, device uint64) error {
	if !validName(name) {
		return os.ErrInvalid
	}
	target, err := descend(base, destination, device)
	if err != nil {
		return err
	}
	defer target.Close()
	fi, err := source.Lstat(name)
	if err != nil {
		return err
	}
	dev, _ := statID(fi)
	if !fi.Mode().IsRegular() || dev != device || fi.Sys().(*syscall.Stat_t).Nlink != 1 {
		return os.ErrPermission
	}
	from, err := source.Open(".")
	if err != nil {
		return err
	}
	defer from.Close()
	to, err := target.Open(".")
	if err != nil {
		return err
	}
	defer to.Close()
	// syscall is frozen. These are the Linux renameat2 syscall numbers on the
	// build workstation and router respectively. Fail closed on other targets.
	var number uintptr
	switch runtime.GOARCH {
	case "amd64":
		number = 316
	case "arm64":
		number = 276
	default:
		return syscall.ENOSYS
	}
	filename, err := syscall.BytePtrFromString(name)
	if err != nil {
		return err
	}
	const renameNoReplace = 1
	_, _, errno := syscall.Syscall6(number, from.Fd(), uintptr(unsafe.Pointer(filename)), to.Fd(), uintptr(unsafe.Pointer(filename)), renameNoReplace, 0)
	if errno == syscall.EEXIST {
		return errors.New("A file or folder with that name already exists in the destination.")
	}
	if errno != 0 {
		return errno
	}
	return nil
}

func releaseRoot() (*os.Root, error) {
	data, err := os.ReadFile("/proc/self/mountinfo")
	if err != nil {
		return nil, err
	}
	mounts := 0
	for _, line := range strings.Split(string(data), "\n") {
		f := strings.Fields(line)
		if len(f) < 10 {
			continue
		}
		if strings.HasPrefix(f[4], "/mnt/nas/") {
			return nil, os.ErrPermission
		}
		if f[4] == "/mnt/nas" && f[3] == "/" && f[2] == "179:3" && f[len(f)-3] == "ext4" && f[len(f)-2] == "/dev/mmcblk0p3" {
			mounts++
		}
	}
	if mounts != 1 {
		return nil, errors.New("App storage is offline")
	}
	base, err := os.OpenRoot("/mnt/nas")
	if err != nil {
		return nil, err
	}
	defer base.Close()
	return descend(base, "DEV-NET-Apps", card)
}
func library(name string) (*os.Root, error) {
	if name == "Apps" {
		// This release directory and its parent are root-owned. The guest worker can only read them.
		return releaseRoot()
	}
	where, ok := exports[name]
	if !ok {
		return nil, os.ErrNotExist
	}
	want := "/shared"
	if name == "STUDIO" {
		want = "/STUDIO"
	}
	data, err := os.ReadFile("/proc/self/mountinfo")
	if err != nil {
		return nil, err
	}
	found := 0
	for _, line := range strings.Split(string(data), "\n") {
		f := strings.Fields(line)
		if len(f) < 10 {
			continue
		}
		if strings.HasPrefix(f[4], where+"/") {
			return nil, os.ErrPermission
		}
		if f[4] == where && f[2] == "179:3" && f[3] == want && f[len(f)-3] == "ext4" {
			found++
		}
	}
	if found != 1 {
		return nil, errors.New("Shared drive is offline")
	}
	root, err := os.OpenRoot(where)
	if err != nil {
		return nil, err
	}
	fi, err := root.Stat(".")
	if err != nil {
		root.Close()
		return nil, err
	}
	dev, _ := statID(fi)
	if dev != card {
		root.Close()
		return nil, os.ErrPermission
	}
	return root, nil
}
func directory(lib, folder string) (*os.Root, error) {
	r, e := library(lib)
	if e != nil {
		return nil, e
	}
	defer r.Close()
	return descend(r, folder, card)
}
func listing(dir *os.Root, skip int, device uint64) (Page, error) {
	return listEntries(dir, skip, device, false)
}
func listEntries(dir *os.Root, skip int, device uint64, videoOnly bool) (Page, error) {
	p := Page{Items: []Entry{}, Next: -1}
	if skip < 0 || skip > 1000000 {
		return p, errors.New("Invalid page")
	}
	f, e := dir.Open(".")
	if e != nil {
		return p, e
	}
	defer f.Close()
	n := 0
	for {
		items, err := f.ReadDir(100)
		for _, it := range items {
			if !validName(it.Name()) || it.Type()&os.ModeSymlink != 0 {
				continue
			}
			fi, e := dir.Lstat(it.Name())
			if e != nil || (!fi.IsDir() && !fi.Mode().IsRegular()) {
				continue
			}
			dev, _ := statID(fi)
			if dev != device || (!fi.IsDir() && fi.Sys().(*syscall.Stat_t).Nlink != 1) {
				continue
			}
			if videoOnly && !fi.IsDir() && videoType(it.Name()) == "" {
				continue
			}
			if n >= skip {
				if len(p.Items) == pageSize {
					p.Next = n
					break
				}
				p.Items = append(p.Items, Entry{it.Name(), fi.IsDir(), fi.Size()})
			}
			n++
		}
		if p.Next >= 0 || err == io.EOF {
			break
		}
		if err != nil {
			return p, err
		}
	}
	sort.Slice(p.Items, func(i, j int) bool {
		a, b := p.Items[i], p.Items[j]
		if a.Dir != b.Dir {
			return a.Dir
		}
		return strings.ToLower(a.Name) < strings.ToLower(b.Name)
	})
	return p, nil
}
func readPass(id string) (Pass, error) {
	var p Pass
	if !validID(id) {
		return p, os.ErrNotExist
	}
	b, e := os.ReadFile(path.Join(records, id))
	if e != nil {
		return p, e
	}
	e = json.Unmarshal(b, &p)
	if e != nil || p.ID != id || len(p.Secret) != 48 {
		return Pass{}, os.ErrInvalid
	}
	return p, nil
}
func savePass(p Pass) error {
	b, e := json.Marshal(p)
	if e != nil {
		return e
	}
	f, e := os.CreateTemp(records, ".pass-")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	fi, e := os.Stat(records)
	if e != nil {
		f.Close()
		return e
	}
	if e = f.Chown(0, int(fi.Sys().(*syscall.Stat_t).Gid)); e == nil {
		e = f.Chmod(0640)
	}
	if e == nil {
		_, e = f.Write(b)
	}
	if e == nil {
		e = f.Sync()
	}
	ce := f.Close()
	if e != nil {
		return e
	}
	if ce != nil {
		return ce
	}
	return os.Rename(f.Name(), path.Join(records, p.ID))
}
func shareOnline() bool {
	enabled, _ := filepath.Glob("/etc/rc.d/S*ksmbd")
	b, _ := os.ReadFile("/sys/class/ksmbd-control/stats")
	fields := strings.Fields(string(b))
	return len(enabled) > 0 && len(fields) >= 3 && fields[1] == "running" && fields[2] == "445"
}
func passDir(p Pass) (*os.Root, error) {
	if !shareOnline() {
		return nil, errors.New("File sharing is off")
	}
	r, e := directory(p.Library, p.Folder)
	if e != nil {
		return nil, e
	}
	fi, e := r.Stat(".")
	if e != nil {
		r.Close()
		return nil, e
	}
	_, ino := statID(fi)
	if ino != p.FolderInode {
		r.Close()
		return nil, errors.New("Shared folder changed")
	}
	return r, nil
}
func allowed(p Pass) bool {
	return p.Enabled && p.Until > time.Now().Unix() && (p.Mode == "read" || p.Mode == "write")
}
func errText(e error) string {
	if errors.Is(e, os.ErrNotExist) {
		return "Folder or file is unavailable"
	}
	if errors.Is(e, os.ErrPermission) {
		return "Access denied"
	}
	var pe *os.PathError
	if errors.As(e, &pe) {
		return fmt.Sprintf("Storage operation failed: %v", pe.Err)
	}
	return e.Error()
}
