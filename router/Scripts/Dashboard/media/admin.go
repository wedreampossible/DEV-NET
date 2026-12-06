package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"encoding/pem"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/cgi"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"path"
	"strings"
	"syscall"
	"time"
)

type Input struct {
	Library, Folder, Mode, ID, Name, Destination string
	Remote, Enabled                              bool
	Days, Skip                                   int
}
type Endpoints struct{ Local, Public, Admin, LocalAdmin string }

const settings = "/etc/devnet-media/endpoints.json"

func endpoints() Endpoints {
	var a Endpoints
	b, _ := os.ReadFile(settings)
	json.Unmarshal(b, &a)
	return a
}
func internetReady() bool {
	u, err := url.Parse(endpoints().Public)
	if err != nil || u.Host == "" {
		return false
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	b, err := exec.CommandContext(ctx, "tailscale", "funnel", "status", "--json").Output()
	var c struct {
		AllowFunnel map[string]bool
		Web         map[string]struct {
			Handlers map[string]struct{ Proxy string }
		}
	}
	return err == nil && json.Unmarshal(b, &c) == nil && c.AllowFunnel[u.Host] && c.Web[u.Host].Handlers["/"].Proxy == "unix:"+runDir+"/guest.sock"
}
func grants() ([]Pass, error) {
	names, e := os.ReadDir(records)
	if e != nil {
		return nil, e
	}
	out := []Pass{}
	for _, f := range names {
		if !validID(f.Name()) {
			continue
		}
		p, e := readPass(f.Name())
		if e != nil {
			return nil, e
		}
		if p.Until > time.Now().Unix() {
			out = append(out, p)
		}
	}
	return out, nil
}
func history(on bool) error {
	svc := "/etc/init.d/devnet-recent"
	cmd := func(arg string) error { return exec.Command(svc, arg).Run() }
	if on {
		if cmd("running") == nil {
			return cmd("enable")
		}
		if e := cmd("start"); e != nil {
			return e
		}
		if e := cmd("running"); e != nil {
			return e
		}
		return cmd("enable")
	}
	// Give the writer its regular flush before stopping and removing its packet counters.
	if cmd("running") == nil {
		end := time.Now().Add(43 * time.Second)
		for {
			b, e := exec.Command("ubus", "-t", "3", "call", "devnet.history", "groups").Output()
			var j struct {
				Archive struct {
					Pending *int
					State   string
				}
			}
			if e == nil && json.Unmarshal(b, &j) == nil && j.Archive.Pending != nil && *j.Archive.Pending == 0 && j.Archive.State == "Recording" {
				break
			}
			if time.Now().After(end) {
				return errors.New("History is still saving. Try again shortly.")
			}
			time.Sleep(400 * time.Millisecond)
		}
		if e := cmd("stop"); e != nil {
			return e
		}
	}
	return cmd("disable")
}
func rpc(method string, a Input) (any, error) {
	if method == "browse" {
		r, e := directory(a.Library, a.Folder)
		if e != nil {
			return nil, e
		}
		defer r.Close()
		return listing(r, a.Skip, card)
	}
	if method == "state" {
		p, e := grants()
		if e != nil {
			return nil, e
		}
		for i := range p {
			p[i].Secret = ""
		}
		msg, _ := os.ReadFile("/var/run/devnet-history-change")
		return map[string]any{"historyTask": string(msg), "internetReady": internetReady(), "passes": p, "endpoints": endpoints(), "history": exec.Command("/etc/init.d/devnet-recent", "running").Run() == nil}, nil
	}
	lock, e := os.OpenFile("/var/lock/devnet-media-admin.lock", os.O_CREATE|os.O_RDWR, 0600)
	if e != nil {
		return nil, e
	}
	defer lock.Close()
	if e = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX); e != nil {
		return nil, e
	}
	switch method {
	case "move":
		if _, ok := exports[a.Library]; !ok {
			return nil, os.ErrPermission
		}
		base, err := library(a.Library)
		if err != nil {
			return nil, err
		}
		defer base.Close()
		source, err := descend(base, a.Folder, card)
		if err != nil {
			return nil, err
		}
		defer source.Close()
		return true, moveFile(base, source, a.Name, a.Destination, card)
	case "history":
		flag := "off"
		if a.Enabled {
			flag = "on"
		}
		job := exec.Command("/usr/libexec/devnet-media", "history-task", flag)
		if err := job.Start(); err != nil {
			return nil, err
		}
		return true, job.Process.Release()
	case "link":
		p, e := readPass(a.ID)
		if e != nil || !allowed(p) {
			return nil, errors.New("Enable an unexpired link first")
		}
		return p, nil
	case "create":
		if a.Library == "Apps" && a.Mode != "read" {
			return nil, errors.New("App downloads are read only")
		}
		if a.Mode != "read" && a.Mode != "write" || a.Days != 1 && a.Days != 7 && a.Days != 30 {
			return nil, os.ErrInvalid
		}
		names, e := os.ReadDir(records)
		if e != nil {
			return nil, e
		}
		active := 0
		for _, v := range names {
			if !validID(v.Name()) {
				continue
			}
			p, e := readPass(v.Name())
			if e != nil {
				return nil, e
			}
			if p.Until <= time.Now().Unix() {
				if e = os.Remove(path.Join(records, p.ID)); e != nil {
					return nil, e
				}
			} else {
				active++
			}
		}
		if active >= 128 {
			return nil, errors.New("Remove an existing link before creating another")
		}
		r, e := directory(a.Library, a.Folder)
		if e != nil {
			return nil, e
		}
		defer r.Close()
		fi, e := r.Stat(".")
		if e != nil {
			return nil, e
		}
		_, ino := statID(fi)
		p := Pass{ID: token(12), Secret: token(24), Library: a.Library, Folder: a.Folder, Mode: a.Mode, Remote: a.Remote, Enabled: true, Until: time.Now().AddDate(0, 0, a.Days).Unix(), FolderInode: ino}
		return p, savePass(p)
	case "update", "revoke":
		p, e := readPass(a.ID)
		if e != nil {
			return nil, e
		}
		if method == "revoke" {
			return true, os.Remove(path.Join(records, p.ID))
		}
		if (p.Library == "Apps" && a.Mode != "read") || (a.Mode != "read" && a.Mode != "write") {
			return nil, os.ErrInvalid
		}
		p.Enabled = a.Enabled
		p.Mode = a.Mode
		p.Remote = a.Remote
		return p, savePass(p)
	}
	return nil, os.ErrInvalid
}

// uhttpd's CGI gateway omits Range. Terminate nearby TLS on the LAN interface
// and proxy to the same unprivileged worker that serves the public folder UI.
func lanProxy() error {
	u, e := url.Parse(endpoints().Local)
	if e != nil {
		return e
	}
	if net.ParseIP(u.Hostname()).To4() == nil || u.Port() != "9443" {
		return errors.New("Invalid LAN endpoint")
	}
	cert, e := os.ReadFile("/etc/uhttpd.crt")
	if e != nil {
		return e
	}
	key, e := os.ReadFile("/etc/uhttpd.key")
	if e != nil {
		return e
	}
	if block, _ := pem.Decode(cert); block == nil {
		cert = pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: cert})
	}
	if block, _ := pem.Decode(key); block == nil {
		key = pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: key})
	}
	pair, e := tls.X509KeyPair(cert, key)
	if e != nil {
		return e
	}
	cfg := net.ListenConfig{Control: func(_, _ string, c syscall.RawConn) error {
		var err error
		if e := c.Control(func(fd uintptr) {
			err = syscall.SetsockoptString(int(fd), syscall.SOL_SOCKET, syscall.SO_BINDTODEVICE, "br-lan")
		}); e != nil {
			return e
		}
		return err
	}}
	l, e := cfg.Listen(context.Background(), "tcp4", u.Host)
	if e != nil {
		return e
	}
	proxy := &httputil.ReverseProxy{Rewrite: func(r *httputil.ProxyRequest) {
		r.Out.URL.Scheme = "http"
		r.Out.URL.Host = "localhost"
		r.Out.Host = "localhost"
	},
		Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
			return (&net.Dialer{Timeout: 3 * time.Second}).DialContext(ctx, "unix", runDir+"/nearby.sock")
		}}}
	server := http.Server{Handler: proxy, ReadHeaderTimeout: 8 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16 << 10,
		TLSConfig: &tls.Config{Certificates: []tls.Certificate{pair}, MinVersion: tls.VersionTLS12}}
	return server.ServeTLS(l, "", "")
}

// Reuse the media worker's role authentication for private dashboard peers whose
// Tailscale grant permits 8443 but not the separate public media listener.
func privateUpdate(w http.ResponseWriter, r *http.Request) {
	admin, err := url.Parse(endpoints().Admin)
	role := r.URL.Query().Get("role")
	lib, _ := mediaRole(role)
	if err != nil || r.TLS == nil || admin.Hostname() == "" || os.Getenv("SERVER_ADDR") != admin.Hostname() || lib == "" {
		http.NotFound(w, r)
		return
	}
	op := r.URL.Query().Get("op")
	query := url.Values{"op": {op}}
	switch {
	case r.Method == "GET" && (op == "app-version" || op == "app-release"):
	case r.Method == "POST" && op == "login":
		// uhttpd's CGI adapter drops custom request headers. Require a native
		// JSON POST; browsers cannot send cross-origin JSON without preflight.
		if r.Header.Get("Content-Type") != "application/json" || r.Header.Get("Origin") != "" {
			http.Error(w, "Native media sign-in required", http.StatusForbidden)
			return
		}
		r.Body = http.MaxBytesReader(w, r.Body, 1024)
	case r.Method == "GET" && op == "file":
		query.Set("release", "android")
		query.Set("name", apkName)
		query.Set("sha256", r.URL.Query().Get("sha256"))
	default:
		http.NotFound(w, r)
		return
	}
	proxy := httputil.ReverseProxy{Rewrite: func(req *httputil.ProxyRequest) {
		req.Out.URL = &url.URL{Scheme: "http", Host: "localhost", Path: "/media/" + role + "/", RawQuery: query.Encode()}
		req.Out.Host = "localhost"
		req.Out.Header = make(http.Header)
		if op == "login" {
			req.Out.Header.Set("Content-Type", req.In.Header.Get("Content-Type"))
			req.Out.Header.Set("X-Devnet-Login", "1")
		}
		if cookie, err := req.In.Cookie("devnet_media_" + role); err == nil {
			req.Out.AddCookie(cookie)
		}
	}, Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{Timeout: 3 * time.Second}).DialContext(ctx, "unix", runDir+"/guest.sock")
	}}}
	proxy.ServeHTTP(w, r)
}

func localGuest(w http.ResponseWriter, r *http.Request) {
	if r.URL.Query().Get("update") == "android" {
		privateUpdate(w, r)
		return
	}
	ep, e := url.Parse(endpoints().Local)
	if e != nil || ep.Hostname() == "" || r.TLS == nil || os.Getenv("SERVER_ADDR") != ep.Hostname() {
		http.NotFound(w, r)
		return
	}
	ep.RawQuery = r.URL.RawQuery
	http.Redirect(w, r, ep.String(), http.StatusTemporaryRedirect)
}
func main() {
	if len(os.Args) > 1 {
		var e error
		switch os.Args[1] {
		case "unit-account":
			if len(os.Args) != 4 {
				os.Exit(2)
			}
			e = unitAccount(os.Args[2], os.Args[3])
		case "unit-fingerprint":
			if len(os.Args) != 3 {
				os.Exit(2)
			}
			e = unitFingerprint(os.Args[2])
		case "unit-cert":
			if len(os.Args) != 3 {
				os.Exit(2)
			}
			e = unitCert(os.Args[2])
		case "unit-web":
			if len(os.Args) != 5 {
				os.Exit(2)
			}
			e = unitWeb(os.Args[2], os.Args[3], os.Args[4])
		default:
			goto standard
		}
		if e != nil {
			os.Stderr.WriteString(e.Error() + "\n")
			os.Exit(1)
		}
		return
	}
standard:
	if len(os.Args) == 4 && os.Args[1] == "check-publish" {
		if err := checkPublish(os.Args[2], os.Args[3]); err != nil {
			os.Stderr.WriteString(err.Error() + "\n")
			os.Exit(1)
		}
		return
	}
	if len(os.Args) == 3 && os.Args[1] == "configure-login" {
		if err := configureLogin(os.Args[2]); err != nil {
			os.Stderr.WriteString(err.Error() + "\n")
			os.Exit(1)
		}
		return
	}
	if len(os.Args) == 2 && os.Args[1] == "lan-proxy" {
		if lanProxy() != nil {
			os.Exit(1)
		}
		return
	}
	if len(os.Args) == 3 && os.Args[1] == "history-task" {
		l, e := os.OpenFile("/var/lock/devnet-media-history.lock", os.O_CREATE|os.O_RDWR, 0600)
		if e != nil {
			os.Exit(1)
		}
		defer l.Close()
		if syscall.Flock(int(l.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
			return
		}
		const marker = "/var/run/devnet-history-change"
		os.WriteFile(marker, []byte("Saving"), 0600)
		e = history(os.Args[2] == "on")
		if e != nil {
			os.WriteFile(marker, []byte(errText(e)), 0600)
			os.Exit(1)
		}
		os.Remove(marker)
		return
	}
	if len(os.Args) > 1 && os.Args[1] == "serve" {
		if serve() != nil {
			os.Exit(1)
		}
		return
	}
	if os.Getenv("GATEWAY_INTERFACE") != "" || os.Getenv("REQUEST_METHOD") != "" {
		if e := cgi.Serve(http.HandlerFunc(localGuest)); e != nil {
			os.Exit(1)
		}
		return
	}
	if len(os.Args) == 2 && os.Args[1] == "list" {
		io.WriteString(os.Stdout, `{"move":{"library":"String","folder":"String","name":"String","destination":"String"},"browse":{"library":"String","folder":"String","skip":"Integer"},"state":{},"link":{"id":"String"},"create":{"library":"String","folder":"String","mode":"String","days":"Integer","remote":"Boolean"},"update":{"id":"String","mode":"String","enabled":"Boolean","remote":"Boolean"},"revoke":{"id":"String"},"history":{"enabled":"Boolean"}}`)
		return
	}
	if len(os.Args) != 3 || os.Args[1] != "call" {
		os.Exit(2)
	}
	var in Input
	b, e := io.ReadAll(io.LimitReader(os.Stdin, 16385))
	if e != nil || len(b) > 16384 {
		os.Exit(2)
	}
	if strings.TrimSpace(string(b)) != "" && json.Unmarshal(b, &in) != nil {
		os.Exit(2)
	}
	value, e := rpc(os.Args[2], in)
	out := map[string]any{"ok": e == nil}
	if e != nil {
		out["error"] = errText(e)
	} else {
		out["value"] = value
	}
	json.NewEncoder(os.Stdout).Encode(out)
}
