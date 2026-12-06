package main

import (
	"bytes"
	"io"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"
)

func TestFolderPassLifecycle(t *testing.T) {
	dir := t.TempDir()
	base, e := os.OpenRoot(dir)
	if e != nil {
		t.Fatal(e)
	}
	defer base.Close()
	fi, _ := base.Stat(".")
	dev, _ := statID(fi)
	p := Pass{ID: token(12), Secret: token(24), Library: "STUDIO", Enabled: true, Mode: "read", Until: time.Now().Add(time.Hour).Unix()}
	g := guest{remote: true, load: func(id string) (Pass, error) {
		if id != p.ID {
			return Pass{}, os.ErrNotExist
		}
		return p, nil
	}, folder: func(Pass) (*os.Root, error) { return base.OpenRoot(".") }, device: dev, uploads: &uploadPool{}}
	request := func(method, op, dir, name, body string, headers map[string]string) *httptest.ResponseRecorder {
		values := url.Values{"id": {p.ID}, "op": {op}, "dir": {dir}, "name": {name}}
		r := httptest.NewRequest(method, "https://media.test/?"+values.Encode(), strings.NewReader(body))
		r.AddCookie(&http.Cookie{Name: "dn_" + p.ID, Value: p.Secret})
		for k, v := range headers {
			r.Header.Set(k, v)
		}
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		return w
	}
	check := func(w *httptest.ResponseRecorder, code int) {
		t.Helper()
		if w.Code != code {
			t.Fatalf("got %d, want %d: %s", w.Code, code, w.Body.String())
		}
	}
	check(request("GET", "list", "", "", "", nil), 403)
	p.Remote = true
	check(request("POST", "session", "", "", "", map[string]string{"Authorization": "Bearer invalid"}), 403)
	login := request("POST", "session", "", "", "", map[string]string{"Authorization": "Bearer " + p.Secret})
	check(login, 200)
	cs := login.Result().Cookies()
	if len(cs) != 1 || !cs[0].HttpOnly || !cs[0].Secure {
		t.Fatal("missing protected session cookie")
	}
	mut := map[string]string{"X-Devnet-Write": "1"}
	check(request("POST", "upload", "", "sample.txt", "hello", mut), 403)
	p.Mode = "write"
	check(request("POST", "mkdir", "", "Movies", "", mut), 200)
	check(request("POST", "upload", "Movies", "sample.txt", "hello", nil), 403)
	check(request("POST", "upload", "Movies", "sample.txt", "hello", mut), 200)
	check(request("POST", "upload", "Movies", "sample.txt", "new", mut), 409)
	data := request("GET", "file", "Movies", "sample.txt", "", map[string]string{"Range": "bytes=1-3"})
	check(data, 206)
	if !bytes.Equal(data.Body.Bytes(), []byte("ell")) {
		t.Fatal("incorrect media range")
	}
	if e := os.Symlink(t.TempDir(), dir+"/outside"); e != nil {
		t.Fatal(e)
	}
	check(request("GET", "list", "outside", "", "", nil), 404)
	check(request("GET", "list", "..", "", "", nil), 404)
	list := request("GET", "list", "Movies", "", "", nil)
	check(list, 200)
	if !strings.Contains(list.Body.String(), "sample.txt") {
		t.Fatal("missing upload")
	}
	p.Enabled = false
	check(request("GET", "file", "Movies", "sample.txt", "", nil), 403)
	p.Enabled = true
	p.Mode = "read"
	check(request("POST", "remove", "Movies", "sample.txt", "", mut), 403)
	p.Mode = "write"
	check(request("POST", "remove", "Movies", "sample.txt", "", mut), 200)
	p.Until = time.Now().Add(-time.Second).Unix()
	check(request("GET", "list", "", "", "", nil), 403)
	for _, uri := range []string{"/cgi-bin/luci", "/ubus"} {
		r := httptest.NewRequest("GET", uri, nil)
		w := httptest.NewRecorder()
		g.ServeHTTP(w, r)
		check(w, 404)
		io.Copy(io.Discard, w.Result().Body)
	}
}

func TestMoveBetweenFolders(t *testing.T) {
	base, err := os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer base.Close()
	fi, _ := base.Stat(".")
	dev, _ := statID(fi)
	if err := base.Mkdir("movies", 0755); err != nil {
		t.Fatal(err)
	}
	if err := base.WriteFile("film.mp4", []byte("sample"), 0644); err != nil {
		t.Fatal(err)
	}
	if err := base.Symlink(t.TempDir(), "elsewhere"); err != nil {
		t.Fatal(err)
	}
	g := guest{device: dev, folder: func(Pass) (*os.Root, error) { return base.OpenRoot(".") }}
	move := func(mode, lib, dir, name, target string, active bool) int {
		q := url.Values{"dir": {dir}, "op": {"move"}, "name": {name}, "destination": {target}}
		r := httptest.NewRequest("POST", "/?"+q.Encode(), nil)
		r.Header.Set("X-Devnet-Write", "1")
		w := httptest.NewRecorder()
		g.content(w, r, Pass{Mode: mode, Library: lib}, func() bool { return active })
		return w.Code
	}
	for _, mode := range []string{"watch", "read", "add"} {
		if code := move(mode, "STUDIO", "", "film.mp4", "movies", true); code != 403 {
			t.Fatalf("%s got %d", mode, code)
		}
	}
	if move("write", "Apps", "", "film.mp4", "movies", true) != 403 || move("write", "STUDIO", "", "film.mp4", "movies", false) != 403 {
		t.Fatal("move permission")
	}
	for _, target := range []string{"..", "elsewhere", "movies/../movies", "not-there", "/movies", ""} {
		if move("write", "STUDIO", "", "film.mp4", target, true) == 200 {
			t.Fatal("accepted", target)
		}
	}
	for _, name := range []string{"elsewhere", "movies"} {
		if move("write", "STUDIO", "", name, "movies", true) == 200 {
			t.Fatal("accepted non-file", name)
		}
	}
	if err := base.WriteFile("movies/film.mp4", []byte("existing"), 0644); err != nil {
		t.Fatal(err)
	}
	if code := move("write", "STUDIO", "", "film.mp4", "movies", true); code != 409 {
		t.Fatal(code)
	}
	if b, _ := base.ReadFile("movies/film.mp4"); string(b) != "existing" {
		t.Fatal("overwrote destination")
	}
	if err := base.Remove("movies/film.mp4"); err != nil {
		t.Fatal(err)
	}
	original, _ := base.Stat("film.mp4")
	if code := move("write", "STUDIO", "", "film.mp4", "movies", true); code != 200 {
		t.Fatal(code)
	}
	moved, err := base.Stat("movies/film.mp4")
	if err != nil || !os.SameFile(original, moved) {
		t.Fatal("expected same inode")
	}
	if _, err := base.Stat("film.mp4"); !os.IsNotExist(err) {
		t.Fatal("old path remains")
	}
	if code := move("write", "STUDIO", "movies", "film.mp4", "", true); code != 200 {
		t.Fatal(code)
	}
}
func TestOverlappingUploads(t *testing.T) {
	base, err := os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer base.Close()
	st, _ := base.Stat(".")
	dev, _ := statID(st)
	g := guest{device: dev, uploads: &uploadPool{}, folder: func(Pass) (*os.Root, error) { return base.OpenRoot(".") }}
	upload := func(name string, body io.Reader) int {
		r := httptest.NewRequest("POST", "/?op=upload&name="+name, body)
		r.ContentLength = 3
		r.Header.Set("X-Devnet-Write", "1")
		w := httptest.NewRecorder()
		g.content(w, r, Pass{Mode: "write", Library: "STUDIO"}, func() bool { return true })
		return w.Code
	}
	writers := make([]*io.PipeWriter, 3)
	done := make(chan int, 3)
	for i, name := range []string{"first", "second", "third"} {
		r, w := io.Pipe()
		writers[i] = w
		go func() { done <- upload(name, r); r.Close() }()
		// Writing a prefix blocks until the handler has reserved space and
		// started streaming. Leave all three bodies unfinished.
		if _, err := w.Write([]byte("a")); err != nil {
			t.Fatal(err)
		}
	}
	if code := upload("fourth", strings.NewReader("abc")); code != 429 {
		t.Fatal(code)
	}
	for i, w := range writers {
		if i != 2 {
			if _, err := w.Write([]byte("bc")); err != nil {
				t.Fatal(err)
			}
		}
		w.Close()
	}
	var successes, aborts int
	for range writers {
		switch <-done {
		case 200:
			successes++
		case 400:
			aborts++
		}
	}
	if successes != 2 || aborts != 1 {
		t.Fatal(successes, aborts)
	}
	if code := upload("fourth", strings.NewReader("xyz")); code != 200 {
		t.Fatal(code)
	}
	for _, name := range []string{"first", "second"} {
		b, e := base.ReadFile(name)
		if e != nil || string(b) != "abc" {
			t.Fatal(name, e)
		}
	}
	if _, e := base.Stat("third"); !os.IsNotExist(e) {
		t.Fatal("partial file visible")
	}
	entries, e := fs.ReadDir(base.FS(), ".")
	if e != nil || len(entries) != 3 {
		t.Fatal("unexpected files", entries, e)
	}
}
