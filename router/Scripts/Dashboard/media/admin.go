package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/cgi"
	"net/url"
	"os"
	"os/exec"
	"path"
	"strings"
	"syscall"
	"time"
)

type Input struct {
	Library, Folder, Mode, ID string
	Remote, Enabled           bool
	Days, Skip                int
}
type Endpoints struct{ Local, Public, Admin string }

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
		if a.Mode != "read" && a.Mode != "write" {
			return nil, os.ErrInvalid
		}
		p.Enabled = a.Enabled
		p.Mode = a.Mode
		p.Remote = a.Remote
		return p, savePass(p)
	}
	return nil, os.ErrInvalid
}

func localGuest(w http.ResponseWriter, r *http.Request) {
	local, err := url.Parse(endpoints().Local)
	if err != nil || local.Hostname() == "" || r.TLS == nil || os.Getenv("SERVER_ADDR") != local.Hostname() {
		http.NotFound(w, r)
		return
	}
	tr := &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{Timeout: 3 * time.Second}).DialContext(ctx, "unix", runDir+"/nearby.sock")
	}}
	defer tr.CloseIdleConnections()
	req, err := http.NewRequestWithContext(r.Context(), r.Method, "http://localhost/?"+r.URL.RawQuery, r.Body)
	if err != nil {
		http.Error(w, "Bad request", 400)
		return
	}
	req.ContentLength = r.ContentLength
	for _, k := range []string{"Cookie", "Range", "If-Range", "Authorization", "X-Devnet-Write", "Content-Type"} {
		if v := r.Header.Get(k); v != "" {
			req.Header.Set(k, v)
		}
	}
	resp, err := tr.RoundTrip(req)
	if err != nil {
		http.Error(w, "The file service is offline", 503)
		return
	}
	defer resp.Body.Close()
	for k, vs := range resp.Header {
		if k == "Connection" || k == "Transfer-Encoding" {
			continue
		}
		for _, v := range vs {
			w.Header().Add(k, v)
		}
	}
	w.WriteHeader(resp.StatusCode)
	io.Copy(w, resp.Body)
}
func main() {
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
		io.WriteString(os.Stdout, `{"browse":{"library":"String","folder":"String","skip":"Integer"},"state":{},"link":{"id":"String"},"create":{"library":"String","folder":"String","mode":"String","days":"Integer","remote":"Boolean"},"update":{"id":"String","mode":"String","enabled":"Boolean","remote":"Boolean"},"revoke":{"id":"String"},"history":{"enabled":"Boolean"}}`)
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
