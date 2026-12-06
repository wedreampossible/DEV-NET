package main

import (
	"bytes"
	"crypto/pbkdf2"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path"
	"strings"
	"sync"
	"syscall"
	"time"
)

// Role directories are owner-selected publishing folders, outside the credentials store.
func mediaRole(role string) (library, folder string) {
	switch role {
	case "guest":
		return "WILKO", "Guest Videos"
	case "studio":
		return "STUDIO", "Work Media"
	}
	return "", ""
}

func videoType(name string) string {
	switch strings.ToLower(path.Ext(name)) {
	case ".mp4", ".m4v":
		return "video/mp4"
	case ".webm":
		return "video/webm"
	case ".mov":
		return "video/quicktime"
	case ".ogv":
		return "video/ogg"
	}
	return ""
}

type mediaAccount struct {
	Salt  string
	Hash  string
	Inode uint64
	Mode  string
}

type mediaSession struct {
	Role    string
	Account mediaAccount
	Expires time.Time
}

type mediaLogins struct {
	unit      bool
	guest     guest
	config    string
	mu        sync.Mutex
	sessions  map[string]mediaSession
	attempts  map[string][]time.Time
	verifying chan struct{}
}

func newMediaLogins(g guest, config string) *mediaLogins {
	return &mediaLogins{guest: g, config: config, sessions: make(map[string]mediaSession), attempts: make(map[string][]time.Time), verifying: make(chan struct{}, 1)}
}

func validRoleMode(role, mode string) bool {
	return (role == "guest" && mode == "watch") || (role == "studio" && (mode == "read" || mode == "add" || mode == "write"))
}
func (m *mediaLogins) account(role string) (mediaAccount, error) {
	var a mediaAccount
	b, err := os.ReadFile(path.Join(m.config, "login-"+role+".json"))
	if err != nil {
		return a, err
	}
	if json.Unmarshal(b, &a) != nil || a.Inode == 0 || len(a.Salt) != 32 || len(a.Hash) != 64 ||
		!validRoleMode(role, a.Mode) {
		return a, errors.New("Invalid media account")
	}
	return a, nil
}

func (m *mediaLogins) permitAttempt(role string, now time.Time) bool {
	m.mu.Lock()
	defer m.mu.Unlock()
	attempts := m.attempts[role]
	for len(attempts) > 0 && now.Sub(attempts[0]) >= time.Minute {
		attempts = attempts[1:]
	}
	if len(attempts) >= 8 {
		return false
	}
	m.attempts[role] = append(attempts, now)
	return true
}

func (m *mediaLogins) session(key, role string, a mediaAccount) (mediaSession, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	v, ok := m.sessions[key]
	return v, ok && v.Role == role && v.Account == a && time.Now().Before(v.Expires)
}

func (m *mediaLogins) signIn(w http.ResponseWriter, r *http.Request, role string, a mediaAccount) {
	// A custom JSON request prevents a foreign site from submitting a browser login.
	if r.Header.Get("Content-Type") != "application/json" || r.Header.Get("X-Devnet-Login") != "1" {
		http.Error(w, "Invalid sign-in request", 400)
		return
	}
	var data struct{ Password string }
	raw, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1024))
	if err != nil || json.Unmarshal(raw, &data) != nil || len(data.Password) == 0 || len(data.Password) > 256 {
		http.Error(w, "Enter the password", 400)
		return
	}
	now := time.Now()
	select {
	case m.verifying <- struct{}{}:
		defer func() { <-m.verifying }()
	default:
		http.Error(w, "Another sign-in is in progress. Try again.", 429)
		return
	}
	if !m.permitAttempt(role, now) {
		w.Header().Set("Retry-After", "60")
		http.Error(w, "Wait one minute before signing in again.", 429)
		return
	}
	salt, err := hex.DecodeString(a.Salt)
	sum, e := pbkdf2.Key(sha256.New, data.Password, salt, 600000, 32)
	want, e2 := hex.DecodeString(a.Hash)
	if err != nil || e != nil || e2 != nil || subtle.ConstantTimeCompare(sum, want) != 1 {
		http.Error(w, "Incorrect password", 401)
		return
	}
	expires := now.Add(8 * time.Hour)
	key := token(32)
	m.mu.Lock()
	for k, v := range m.sessions {
		if !now.Before(v.Expires) {
			delete(m.sessions, k)
		}
	}
	if len(m.sessions) >= 512 {
		m.mu.Unlock()
		http.Error(w, "All sign-in slots are in use", 503)
		return
	}
	m.sessions[key] = mediaSession{role, a, expires}
	m.mu.Unlock()
	http.SetCookie(w, &http.Cookie{Name: "devnet_media_" + role, Value: key, Path: r.URL.Path, HttpOnly: true, Secure: true, SameSite: http.SameSiteStrictMode, Expires: expires})
	respond(w, true)
}

func (m *mediaLogins) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	mediaHeaders(w)
	role := strings.TrimPrefix(strings.TrimSuffix(r.URL.Path, "/"), "/media/")
	lib, folder := mediaRole(role)
	if lib == "" || r.URL.Path != "/media/"+role+"/" {
		http.NotFound(w, r)
		return
	}
	op := r.URL.Query().Get("op")
	if op == "" && r.Method == "GET" {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		if m.unit {
			w.Write(bytes.Replace(guestPage, []byte("const standaloneUnit=false"), []byte("const standaloneUnit=true"), 1))
		} else {
			w.Write(guestPage)
		}
		return
	}
	if m.unit && (op == "app-version" || op == "app-release" || r.URL.Query().Get("release") != "") {
		http.NotFound(w, r)
		return
	}
	if op == "app-version" {
		serveAppRelease(w, r, op)
		return
	}
	a, e := m.account(role)
	if e != nil {
		http.Error(w, "This library is currently unavailable", 503)
		return
	}
	if op == "login" && r.Method == "POST" {
		m.signIn(w, r, role, a)
		return
	}
	key := ""
	name := "devnet_media_" + role
	if c, e := r.Cookie(name); e == nil {
		key = c.Value
	}
	if op == "logout" && r.Method == "POST" && r.Header.Get("X-Devnet-Login") == "1" {
		m.mu.Lock()
		delete(m.sessions, key)
		m.mu.Unlock()
		http.SetCookie(w, &http.Cookie{Name: name, Path: r.URL.Path, MaxAge: -1, HttpOnly: true, Secure: true, SameSite: http.SameSiteStrictMode})
		respond(w, true)
		return
	}
	s, ok := m.session(key, role, a)
	if !ok {
		http.Error(w, "Sign in to open this library", 401)
		return
	}
	if op == "app-release" || (op == "file" && r.URL.Query().Get("release") == "android") {
		serveAppRelease(w, r, op)
		return
	}
	p := Pass{Library: lib, Folder: folder, FolderInode: a.Inode, Mode: a.Mode, Until: s.Expires.Unix(), Enabled: true}
	m.guest.content(w, r, p, func() bool {
		current, err := m.account(role)
		_, ok := m.session(key, role, current)
		return err == nil && ok
	})
}

// configureLogin runs locally on the router as root and reads a salted verifier on stdin.
// The publishing folder is created only if missing. Pin its inode so replacements fail closed.
func configureLogin(role string) error {
	lib, folder := mediaRole(role)
	if lib == "" || os.Geteuid() != 0 {
		return os.ErrPermission
	}
	var a mediaAccount
	if err := json.NewDecoder(io.LimitReader(os.Stdin, 2048)).Decode(&a); err != nil {
		return err
	}
	salt, e := hex.DecodeString(a.Salt)
	hash, e2 := hex.DecodeString(a.Hash)
	if e != nil || e2 != nil || len(salt) != 16 || len(hash) != 32 || !validRoleMode(role, a.Mode) {
		return os.ErrInvalid
	}
	if !shareOnline() {
		return errors.New("Enable file sharing first")
	}
	base, err := library(lib)
	if err != nil {
		return err
	}
	defer base.Close()
	e = base.Mkdir(folder, 0770)
	created := e == nil
	if e != nil && !errors.Is(e, os.ErrExist) {
		return e
	}
	dir, err := descend(base, folder, card)
	if err != nil {
		return err
	}
	defer dir.Close()
	f, err := dir.Open(".")
	if err != nil {
		return err
	}
	defer f.Close()
	if created {
		info, err := base.Stat(".")
		if err != nil {
			return err
		}
		st := info.Sys().(*syscall.Stat_t)
		if err = f.Chown(int(st.Uid), int(st.Gid)); err != nil {
			return err
		}
		if err = f.Chmod(info.Mode() & (os.ModePerm | os.ModeSetgid)); err != nil {
			return err
		}
	}
	fi, err := f.Stat()
	if err != nil {
		return err
	}
	_, a.Inode = statID(fi)
	const dirName = "/etc/devnet-media"
	owner, err := os.Stat(dirName)
	if err != nil {
		return err
	}
	file, err := os.CreateTemp(dirName, ".login-")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	if err = file.Chown(0, int(owner.Sys().(*syscall.Stat_t).Gid)); err == nil {
		err = file.Chmod(0640)
	}
	if err == nil {
		err = json.NewEncoder(file).Encode(a)
	}
	if err == nil {
		err = file.Sync()
	}
	cerr := file.Close()
	if err != nil {
		return err
	}
	if cerr != nil {
		return cerr
	}
	return os.Rename(file.Name(), path.Join(dirName, "login-"+role+".json"))
}
