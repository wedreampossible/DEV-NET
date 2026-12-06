package main

import (
	"crypto/subtle"
	_ "embed"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net"
	"net/http"
	"os"
	"path"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

//go:embed guest.html
var guestPage []byte

type guest struct {
	remote  bool
	load    func(string) (Pass, error)
	folder  func(Pass) (*os.Root, error)
	device  uint64
	uploads *uploadPool
}

// Both listeners share the same card. Reserve only the bytes that active
// writers still need, leaving room for ordinary router and SMB activity.
type uploadPool struct {
	mu     sync.Mutex
	active map[*uploadWriter]struct{}
}
type uploadWriter struct {
	file      *os.File
	remaining atomic.Int64
}

func (u *uploadWriter) Write(b []byte) (int, error) {
	n, err := u.file.Write(b)
	u.remaining.Add(-int64(n))
	return n, err
}
func (p *uploadPool) start(f *os.File, length int64) (*uploadWriter, int, string) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if len(p.active) >= 3 {
		return nil, 429, "Three uploads are active. Try again when one finishes."
	}
	needed := uint64(length) + (128 << 20)
	for writer := range p.active {
		needed += uint64(writer.remaining.Load())
	}
	var space syscall.Statfs_t
	if err := syscall.Fstatfs(int(f.Fd()), &space); err != nil {
		return nil, 503, "Storage unavailable"
	}
	if needed > uint64(space.Bavail)*uint64(space.Bsize) {
		return nil, 507, "Not enough space for this upload"
	}
	writer := &uploadWriter{file: f}
	writer.remaining.Store(length)
	if p.active == nil {
		p.active = make(map[*uploadWriter]struct{})
	}
	p.active[writer] = struct{}{}
	return writer, 0, ""
}
func (p *uploadPool) finish(w *uploadWriter) {
	p.mu.Lock()
	delete(p.active, w)
	p.mu.Unlock()
}
func respond(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(v)
}
func (g guest) active(id, secret string) (Pass, bool) {
	p, e := g.load(id)
	ok := e == nil && allowed(p) && (!g.remote || p.Remote) && len(secret) == 48 && subtle.ConstantTimeCompare([]byte(p.Secret), []byte(secret)) == 1
	return p, ok
}
func mediaHeaders(w http.ResponseWriter) {
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; media-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
}

func (g guest) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	mediaHeaders(w)
	if r.URL.Path != "/" {
		http.NotFound(w, r)
		return
	}
	q := r.URL.Query()
	op := q.Get("op")
	if op == "" && r.Method == "GET" {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		w.Write(guestPage)
		return
	}
	id := q.Get("id")
	if !validID(id) {
		http.NotFound(w, r)
		return
	}
	secret := ""
	key := "dn_" + id
	if op == "session" && r.Method == "POST" {
		secret = strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
	} else if c, e := r.Cookie(key); e == nil {
		secret = c.Value
	}
	p, ok := g.active(id, secret)
	if !ok {
		http.Error(w, "This link is unavailable or has expired.", 403)
		return
	}
	if op == "session" && r.Method == "POST" {
		base, e := g.folder(p)
		if e != nil {
			http.Error(w, "Shared folder is offline.", 503)
			return
		}
		base.Close()
		http.SetCookie(w, &http.Cookie{Name: key, Value: secret, Path: "/", HttpOnly: true, Secure: true, SameSite: http.SameSiteStrictMode, Expires: time.Unix(p.Until, 0)})
		respond(w, map[string]bool{"ok": true})
		return
	}
	g.content(w, r, p, func() bool {
		latest, ok := g.active(id, secret)
		return ok && latest.Mode == p.Mode
	})
}

// Folder capabilities and signed-in users share the same confined file operations.
func (g guest) content(w http.ResponseWriter, r *http.Request, p Pass, active func() bool) {
	q := r.URL.Query()
	op := q.Get("op")
	base, e := g.folder(p)
	if e != nil {
		http.Error(w, "Shared folder is offline.", 503)
		return
	}
	defer base.Close()
	dir, e := descend(base, q.Get("dir"), g.device)
	if e != nil {
		http.NotFound(w, r)
		return
	}
	defer dir.Close()
	if op == "list" && r.Method == "GET" {
		n, _ := strconv.Atoi(q.Get("skip"))
		pg, e := listEntries(dir, n, g.device, p.Mode == "watch")
		if e != nil {
			http.Error(w, "Cannot list folder", 400)
			return
		}
		name := path.Base(p.Folder)
		if p.Folder == "" {
			name = p.Library
		}
		respond(w, map[string]any{"name": name, "mode": p.Mode, "until": p.Until, "items": pg.Items, "next": pg.Next})
		return
	}
	name := q.Get("name")
	if !validName(name) {
		http.Error(w, "Invalid name", 400)
		return
	}
	if op == "file" && (r.Method == "GET" || r.Method == "HEAD") {
		f, e := dir.OpenFile(name, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
		if e != nil {
			http.NotFound(w, r)
			return
		}
		defer f.Close()
		fi, e := f.Stat()
		if e != nil || !fi.Mode().IsRegular() || fi.Sys().(*syscall.Stat_t).Nlink != 1 || uint64(fi.Sys().(*syscall.Stat_t).Dev) != g.device {
			http.NotFound(w, r)
			return
		}
		ct := mime.TypeByExtension(strings.ToLower(path.Ext(name)))
		if video := videoType(name); video != "" {
			ct = video
		}
		if p.Mode == "watch" {
			ct = videoType(name)
			if ct == "" || q.Get("play") != "1" {
				http.Error(w, "Choose a video to play", http.StatusForbidden)
				return
			}
		}
		disposition := "attachment"
		if q.Get("play") == "1" && (strings.HasPrefix(ct, "video/") || strings.HasPrefix(ct, "audio/")) {
			disposition = "inline"
		} else {
			ct = "application/octet-stream"
		}
		w.Header().Set("Content-Type", ct)
		w.Header().Set("Content-Disposition", mime.FormatMediaType(disposition, map[string]string{"filename": name}))
		// Treat all uploaded bytes as untrusted, even when opened directly.
		w.Header().Set("Content-Security-Policy", "sandbox; default-src 'none'")
		stream := &checkedFile{File: f, check: active}
		http.ServeContent(w, r, name, fi.ModTime(), stream)
		return
	}
	if op == "upload-target" && r.Method == "GET" {
		if p.Library == "Apps" || (p.Mode != "write" && p.Mode != "add") {
			http.Error(w, "Write access required", 403)
			return
		}
		info, err := dir.Lstat(name)
		if err != nil && !errors.Is(err, os.ErrNotExist) {
			http.Error(w, "Cannot check filename", 403)
			return
		}
		respond(w, map[string]bool{"exists": err == nil, "replaceable": err == nil && info.Mode().IsRegular() && p.Mode == "write"})
		return
	}
	canAdd := p.Mode == "add" && (op == "mkdir" || (op == "upload" && q.Get("replace") != "1"))
	if p.Library == "Apps" || !(p.Mode == "write" || canAdd) || r.Method != "POST" || r.Header.Get("X-Devnet-Write") != "1" {
		http.Error(w, "Write access required", 403)
		return
	}
	if op == "move" {
		if !q.Has("destination") {
			http.Error(w, "Choose a destination folder", 400)
			return
		}
		if !active() {
			http.Error(w, "Access changed", 403)
			return
		}
		if err := moveFile(base, dir, name, q.Get("destination"), g.device); err != nil {
			http.Error(w, errText(err), 409)
			return
		}
		respond(w, true)
		return
	}
	if op == "mkdir" {
		if e = dir.Mkdir(name, 0770); e != nil {
			http.Error(w, "Cannot create folder", 409)
			return
		}
		respond(w, true)
		return
	}
	if op == "remove" {
		fi, e := dir.Lstat(name)
		if e != nil || (!fi.Mode().IsRegular() && !(strings.HasPrefix(r.URL.Path, "/media/") && fi.IsDir())) {
			http.NotFound(w, r)
			return
		}
		if e = dir.Remove(name); e != nil {
			http.Error(w, "Cannot delete file", 403)
			return
		}
		respond(w, true)
		return
	}
	if op != "upload" {
		http.NotFound(w, r)
		return
	}
	length := r.ContentLength
	if length < 0 || length > 16<<30 {
		http.Error(w, "File size unavailable or above 16 GiB", 413)
		return
	}
	tmp := ".devnet-upload-" + token(12)
	f, e := dir.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0660)
	if e != nil {
		http.Error(w, "Cannot write here", 403)
		return
	}
	defer dir.Remove(tmp)
	writer, code, message := g.uploads.start(f, length)
	if code != 0 {
		f.Close()
		http.Error(w, message, code)
		return
	}
	defer g.uploads.finish(writer)
	n, e := io.CopyN(writer, r.Body, length)
	if e == nil {
		e = f.Sync()
	}
	ce := f.Close()
	if e != nil || ce != nil || n != length {
		http.Error(w, "Upload incomplete", 400)
		return
	}
	// Recheck permission after a long upload. Link installs a completed file
	// atomically and refuses to overwrite an existing name.
	if !active() {
		http.Error(w, "Access changed", 403)
		return
	}
	if q.Get("replace") == "1" {
		fi, err := dir.Lstat(name)
		if err != nil || !fi.Mode().IsRegular() {
			http.Error(w, "Original file changed", 409)
			return
		}
		e = dir.Rename(tmp, name)
	} else {
		e = dir.Link(tmp, name)
	}
	if e != nil {
		if errors.Is(e, os.ErrExist) {
			http.Error(w, "Name already exists. Rename the upload.", 409)
		} else {
			http.Error(w, "Cannot save file", 403)
		}
		return
	}
	respond(w, true)
}

type checkedFile struct {
	File  *os.File
	next  time.Time
	check func() bool
}

func (f *checkedFile) Seek(n int64, whence int) (int64, error) { return f.File.Seek(int64(n), whence) }
func (f *checkedFile) Read(buf []byte) (int, error) {
	if time.Now().After(f.next) {
		if !f.check() {
			return 0, os.ErrPermission
		}
		f.next = time.Now().Add(2 * time.Second)
	}
	return f.File.Read(buf)
}

const runDir = "/var/run/devnet-media"

func serve() error {
	uploads := &uploadPool{}
	errs := make(chan error, 2)
	for _, scope := range []string{"nearby", "guest"} {
		sock := path.Join(runDir, scope+".sock")
		if fi, e := os.Lstat(sock); e == nil {
			if fi.Mode()&os.ModeSocket == 0 {
				return errors.New("Unexpected socket path")
			}
			if e = os.Remove(sock); e != nil {
				return e
			}
		}
		l, e := net.Listen("unix", sock)
		if e != nil {
			return e
		}
		defer l.Close()
		if e = os.Chmod(sock, 0600); e != nil {
			return e
		}
		g := guest{scope == "guest", readPass, passDir, card, uploads}
		mux := http.NewServeMux()
		mux.Handle("/", g)
		mux.Handle("/media/", newMediaLogins(g, "/etc/devnet-media"))
		s := &http.Server{Handler: mux, ReadHeaderTimeout: 8 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16 << 10}
		go func() { errs <- s.Serve(l) }()
	}
	return <-errs
}
