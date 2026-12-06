package main

import (
	"bytes"
	"io"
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
	}, folder: func(Pass) (*os.Root, error) { return base.OpenRoot(".") }, device: dev, slots: make(chan struct{}, 1)}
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
