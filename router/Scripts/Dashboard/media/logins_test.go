package main

import (
	"crypto/pbkdf2"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestMediaRoleBoundaries(t *testing.T) {
	config, folder := t.TempDir(), t.TempDir()
	root, err := os.OpenRoot(folder)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	info, _ := root.Stat(".")
	device, ino := statID(info)
	for _, name := range []string{"clip.mp4", "private.txt"} {
		if err := os.WriteFile(filepath.Join(folder, name), []byte("0123456789"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	g := guest{device: device, slots: make(chan struct{}, 1), folder: func(p Pass) (*os.Root, error) {
		if p.FolderInode != ino {
			return nil, os.ErrPermission
		}
		return os.OpenRoot(folder)
	}}
	m := newMediaLogins(g, config)
	configure := func(role, mode, password string) {
		salt := make([]byte, 16)
		key, _ := pbkdf2.Key(sha256.New, password, salt, 600000, 32)
		b, _ := json.Marshal(mediaAccount{hex.EncodeToString(salt), hex.EncodeToString(key), ino, mode})
		if err := os.WriteFile(filepath.Join(config, "login-"+role+".json"), b, 0600); err != nil {
			t.Fatal(err)
		}
	}
	configure("guest", "watch", "guest-unit-test")
	configure("studio", "add", "studio-unit-test")
	request := func(role, method, query, body string, cookie *http.Cookie, expected int) *httptest.ResponseRecorder {
		t.Helper()
		req := httptest.NewRequest(method, "/media/"+role+"/?"+query, strings.NewReader(body))
		req.Header.Set("X-Devnet-Login", "1")
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Devnet-Write", "1")
		if strings.Contains(query, "play=1") {
			req.Header.Set("Range", "bytes=2-5")
		}
		if cookie != nil {
			req.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		m.ServeHTTP(w, req)
		if w.Code != expected {
			t.Fatalf("%s %s got %d: %s", role, query, w.Code, w.Body.String())
		}
		return w
	}
	request("guest", "GET", "op=list", "", nil, 401)
	request("guest", "POST", "op=login", `{"password":"wrong"}`, nil, 401)
	c := request("guest", "POST", "op=login", `{"password":"guest-unit-test"}`, nil, 200).Result().Cookies()[0]
	if !c.HttpOnly || !c.Secure || c.Path != "/media/guest/" {
		t.Fatal("insecure session cookie")
	}
	rows := request("guest", "GET", "op=list", "", c, 200).Body.String()
	if !strings.Contains(rows, "clip.mp4") || strings.Contains(rows, "private.txt") {
		t.Fatal(rows)
	}
	if request("guest", "GET", "op=file&name=clip.mp4&play=1", "", c, 206).Body.String() != "2345" {
		t.Fatal("wrong range")
	}
	request("guest", "GET", "op=file&name=clip.mp4", "", c, 403)
	request("guest", "GET", "op=file&name=private.txt&play=1", "", c, 403)
	request("guest", "POST", "op=upload&name=new.txt", "x", c, 403)
	request("guest", "POST", "op=remove&name=clip.mp4", "", c, 403)
	foreign := *c
	foreign.Name = "devnet_media_studio"
	request("studio", "GET", "op=list", "", &foreign, 401)
	sc := request("studio", "POST", "op=login", `{"password":"studio-unit-test"}`, nil, 200).Result().Cookies()[0]
	request("studio", "POST", "op=upload&name=new.txt", "x", sc, 200)
	request("studio", "POST", "op=upload&replace=1&name=new.txt", "y", sc, 403)
	request("studio", "POST", "op=remove&name=new.txt", "", sc, 403)
	request("studio", "POST", "op=logout", "", sc, 200)
	request("studio", "GET", "op=list", "", sc, 401)
	configure("guest", "watch", "different-password")
	request("guest", "GET", "op=list", "", c, 401)
}
