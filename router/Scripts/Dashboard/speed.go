// Fixed-destination IPv4 throughput test for the SmartWAN LuCI dashboard.
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	home       = "phy0-sta0"
	usb        = "usb0"
	server     = "la.speedtest.clouvider.net"
	resultFile = "/tmp/wilko-dashboard-speed/result"
	mib        = 1024 * 1024
)

type row struct {
	WarmupMs      int64          `json:"downloadWarmupMs,omitempty"`
	FirstByteMs   int64          `json:"downloadFirstByteMs,omitempty"`
	DownloadMs    int64          `json:"downloadMs,omitempty"`
	DownloadBytes map[string]int `json:"downloadBytes,omitempty"`
	Down          float64        `json:"down,omitempty"`
	Up            float64        `json:"up,omitempty"`
	Note          string         `json:"note,omitempty"`
}
type result struct {
	Started  int64           `json:"started"`
	Finished int64           `json:"finished,omitempty"`
	Phase    string          `json:"phase"`
	Rows     map[string]*row `json:"rows"`
}

func (r *result) save(phase string) {
	r.Phase = phase
	writeResult(resultFile, r)
}

func writeResult(path string, v any) {
	data, err := json.Marshal(v)
	if err != nil {
		panic(err)
	}
	if err := os.WriteFile(path+".new", data, 0600); err != nil {
		panic(err)
	}
	if err := os.Rename(path+".new", path); err != nil {
		panic(err)
	}
}
func file(path string) string {
	data, _ := os.ReadFile(path)
	return strings.TrimSpace(string(data))
}

// Exclude the known Wi-Fi/tether loop from the measurements. Routing stays untouched.
func phoneOnLAN(ctx context.Context) (bool, error) {
	if _, err := os.Stat("/sys/class/net/phy0-ap0"); os.IsNotExist(err) {
		return false, nil
	}
	leases, err := os.ReadFile("/tmp/dhcp.leases")
	if err != nil {
		return false, err
	}
	clients := map[string]bool{}
	for _, line := range strings.Split(string(leases), "\n") {
		f := strings.Fields(line)
		if len(f) >= 4 && strings.EqualFold(f[3], "OnePlus-15") {
			clients[strings.ToLower(f[1])] = true
		}
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, "/usr/sbin/iw", "dev", "phy0-ap0", "station", "dump").Output()
	if err != nil {
		return false, err
	}
	for _, line := range strings.Split(string(out), "\n") {
		f := strings.Fields(line)
		if len(f) >= 2 && f[0] == "Station" && clients[strings.ToLower(f[1])] {
			return true, nil
		}
	}
	return false, nil
}
func hasDefault(dev string) bool {
	for _, line := range strings.Split(file("/proc/net/route"), "\n") {
		f := strings.Fields(line)
		if len(f) >= 8 && f[0] == dev && f[1] == "00000000" && f[7] == "00000000" {
			flags, _ := strconv.ParseUint(f[3], 16, 32)
			if flags&1 != 0 {
				return true
			}
		}
	}
	return false
}

const turnOff = "Turn off OnePlus Wi-Fi"

func unavailable(ctx context.Context, mode string) string {
	first, _, _ := strings.Cut(file("/etc/nftables.d/42-wilko-uplinks.nft"), "\n")
	f := strings.Fields(first)
	if len(f) == 6 && f[1] == "smartwan-uplinks" {
		if mode != "usb" && f[4] == "0" {
			return "Home Wi-Fi excluded"
		}
		if mode != "home" && f[5] == "0" {
			return "USB tether excluded"
		}
	}
	if mode != "usb" && !hasDefault(home) {
		return "Home Wi-Fi unavailable"
	}
	if mode == "home" {
		return ""
	}
	if file("/sys/class/net/usb0/device/../idVendor") != "22d9" || file("/sys/class/net/usb0/device/../product") != "OnePlus 15" || !hasDefault(usb) {
		return "USB tether unavailable"
	}
	assoc, err := phoneOnLAN(ctx)
	if err != nil {
		return "Cannot verify phone Wi-Fi"
	}
	if assoc {
		return turnOff
	}
	plan := file("/var/run/wilko-balance/current")
	if mode == "both" && !strings.HasPrefix(plan, "BEGIN balanced ") {
		return "Both uplinks must be eligible"
	}
	if !strings.HasPrefix(plan, "BEGIN balanced ") && !strings.HasPrefix(plan, "BEGIN cellular ") {
		return "Tether not ready"
	}
	return ""
}

type stream struct {
	conn   net.Conn
	reader *bufio.Reader
}

func openStream(ctx context.Context, dev, ip string) (*stream, error) {
	iface, err := net.InterfaceByName(dev)
	if err != nil {
		return nil, err
	}
	dial := net.Dialer{Timeout: 6 * time.Second, Control: func(network, address string, c syscall.RawConn) error {
		var bindErr error
		err := c.Control(func(fd uintptr) { bindErr = syscall.BindToDevice(int(fd), dev) })
		if err != nil {
			return err
		}
		return bindErr
	}}
	raw, err := dial.DialContext(ctx, "tcp4", net.JoinHostPort(ip, "443"))
	if err != nil {
		return nil, err
	}
	addrs, err := iface.Addrs()
	valid := false
	for _, a := range addrs {
		if addr, ok := a.(*net.IPNet); ok && addr.IP.Equal(raw.LocalAddr().(*net.TCPAddr).IP) {
			valid = true
		}
	}
	if err != nil || !valid {
		raw.Close()
		return nil, errors.New("uplink source changed")
	}
	conn := tls.Client(raw, &tls.Config{ServerName: server, MinVersion: tls.VersionTLS12})
	if err = conn.HandshakeContext(ctx); err != nil {
		conn.Close()
		return nil, err
	}
	return &stream{conn, bufio.NewReaderSize(conn, 32*1024)}, nil
}
func (s *stream) request(ctx context.Context, upload bool, size int, payload []byte) (*http.Response, error) {
	path := "/backend/garbage.php?ckSize=" + strconv.Itoa(size/mib)
	method := "GET"
	var body io.Reader
	if upload {
		path = "/backend/empty.php"
		method = "POST"
		body = bytes.NewReader(payload[:size])
	}
	req, err := http.NewRequestWithContext(ctx, method, "https://"+server+path, body)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Accept-Encoding", "identity")
	if upload {
		req.Header.Set("Content-Type", "application/octet-stream")
	}
	deadline := time.Now().Add(12 * time.Second)
	if t, ok := ctx.Deadline(); ok && t.Before(deadline) {
		deadline = t
	}
	if err = s.conn.SetDeadline(deadline); err != nil {
		return nil, err
	}
	if err = req.Write(s.conn); err != nil {
		return nil, err
	}
	res, err := http.ReadResponse(s.reader, req)
	if err != nil {
		return nil, err
	}
	if res.StatusCode != 200 {
		s.conn.Close()
		res.Body.Close()
		return nil, fmt.Errorf("HTTP %d", res.StatusCode)
	}
	return res, nil
}
func (s *stream) transfer(ctx context.Context, upload bool, size int, payload []byte) error {
	res, err := s.request(ctx, upload, size, payload)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	limit := int64(size)
	if upload {
		limit = 4096
	}
	n, err := io.Copy(io.Discard, io.LimitReader(res.Body, limit+1))
	if err != nil || n > limit || (!upload && n != limit) {
		s.conn.Close()
		return errors.New("incomplete transfer")
	}
	return nil
}

// All readers contribute to one timed byte budget. Closing complete publishes
// an immutable result at the instant the final bytes arrive.
type downloadMeter struct {
	mu                   sync.Mutex
	warmLeft             int
	remaining            int
	byPath               map[string]int
	first, start, finish time.Time
	complete             chan struct{}
}

func newDownloadMeter(warm, size int) *downloadMeter {
	return &downloadMeter{warmLeft: warm, remaining: size, byPath: make(map[string]int), complete: make(chan struct{})}
}

func (m *downloadMeter) count(dev string, n int) bool {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.remaining == 0 {
		return true
	}
	if m.start.IsZero() {
		now := time.Now()
		if m.first.IsZero() {
			m.first = now
		}
		warm := min(n, m.warmLeft)
		m.warmLeft -= warm
		n -= warm
		if m.warmLeft > 0 {
			return false
		}
		m.start = now
	}
	take := min(n, m.remaining)
	m.byPath[dev] += take
	m.remaining -= take
	if m.remaining > 0 {
		return false
	}
	m.finish = time.Now()
	close(m.complete)
	return true
}

const downloadSize = 32 * mib
const downloadWarmup = 4 * mib

func (s *stream) download(ctx context.Context, dev string, meter *downloadMeter) error {
	res, err := s.request(ctx, false, downloadWarmup+downloadSize, nil)
	if err != nil {
		return err
	}
	// Each response can be larger than its share of the sample. Close the
	// socket before the body so net/http never drains the surplus on teardown.
	defer res.Body.Close()
	defer s.conn.Close()
	// A continuous body can take longer than one small warmup request.
	if deadline, ok := ctx.Deadline(); ok {
		if err := s.conn.SetReadDeadline(deadline); err != nil {
			return err
		}
	}
	buf := make([]byte, 32*1024)
	for {
		n, err := res.Body.Read(buf)
		if n > 0 && meter.count(dev, n) {
			return nil
		}
		if err != nil {
			return err
		}
	}
}

type measurement struct {
	firstByte, warmup, duration time.Duration
	mbps                        float64
	byPath                      map[string]int
}

func measure(ctx context.Context, ip, mode string, upload bool, payload []byte) (measurement, error) {
	ctx, cancel := context.WithTimeout(ctx, 40*time.Second)
	defer cancel()
	var uploads chan struct{}
	var meter *downloadMeter
	if upload {
		// Each of four connections sends one MiB, then shares four more.
		uploads = make(chan struct{}, 4)
		for range 4 {
			uploads <- struct{}{}
		}
		close(uploads)
	} else {
		meter = newDownloadMeter(downloadWarmup, downloadSize)
	}
	devs := [4]string{home, home, home, home}
	if mode == "usb" {
		devs = [4]string{usb, usb, usb, usb}
	} else if mode == "both" {
		devs = [4]string{home, usb, home, usb}
	}
	ready := make(chan error, 4)
	done := make(chan error, 4)
	start := make(chan struct{})
	var workers sync.WaitGroup
	defer func() { cancel(); workers.Wait() }()
	for _, dev := range devs {
		workers.Add(1)
		go func(dev string) {
			defer workers.Done()
			s, err := openStream(ctx, dev, ip)
			if err == nil {
				defer s.conn.Close()
				stop := context.AfterFunc(ctx, func() { s.conn.Close() })
				defer stop()
				if upload {
					err = s.transfer(ctx, true, mib/4, payload)
				}
			}
			ready <- err
			if err != nil {
				return
			}
			select {
			case <-ctx.Done():
				return
			case <-start:
			}
			if !upload {
				err = s.download(ctx, dev, meter)
			} else if err = s.transfer(ctx, true, mib, payload); err == nil {
				for range uploads {
					if err = s.transfer(ctx, true, mib, payload); err != nil {
						break
					}
				}
			}
			done <- err
		}(dev)
	}
	for range devs {
		select {
		case err := <-ready:
			if err != nil {
				return measurement{}, err
			}
		case <-ctx.Done():
			return measurement{}, ctx.Err()
		}
	}
	begin := time.Now()
	close(start)
	if !upload {
		select {
		case <-meter.complete:
		case err := <-done:
			// A successful reader finishes only when the byte budget was met.
			if err != nil {
				return measurement{}, err
			}
		case <-ctx.Done():
			return measurement{}, ctx.Err()
		}
		for _, dev := range devs {
			if meter.byPath[dev] == 0 {
				return measurement{}, errors.New("no measured data on " + dev)
			}
		}
		duration := meter.finish.Sub(meter.start)
		return measurement{mbps: float64(downloadSize) * 8 / duration.Seconds() / 1e6, byPath: meter.byPath, firstByte: meter.first.Sub(begin), warmup: meter.start.Sub(begin), duration: duration}, nil
	}
	for range devs {
		select {
		case err := <-done:
			if err != nil {
				return measurement{}, err
			}
		case <-ctx.Done():
			return measurement{}, ctx.Err()
		}
	}
	return measurement{mbps: float64(8*mib) * 8 / time.Since(begin).Seconds() / 1e6}, nil
}

func testServerIP(ctx context.Context) (string, error) {
	ips, err := net.DefaultResolver.LookupIP(ctx, "ip4", server)
	if err != nil {
		return "", err
	}
	for _, ip := range ips {
		if ip.IsGlobalUnicast() && !ip.IsPrivate() {
			return ip.String(), nil
		}
	}
	return "", errors.New("test server unavailable")
}

func run() {
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Minute)
	defer cancel()
	r := result{Started: time.Now().Unix(), Rows: map[string]*row{}}
	r.save("Starting")
	ip, err := testServerIP(ctx)
	payload := make([]byte, mib)
	_, randomErr := rand.Read(payload)
	for _, mode := range []string{"home", "usb", "both"} {
		row := &row{}
		r.Rows[mode] = row
		reason := unavailable(ctx, mode)
		if mode == "usb" && reason == turnOff {
			r.save("Waiting for OnePlus Wi-Fi to turn off (up to 60 seconds)")
			until := time.Now().Add(time.Minute)
			for reason == turnOff && time.Now().Before(until) && ctx.Err() == nil {
				time.Sleep(time.Second)
				reason = unavailable(ctx, mode)
			}
		}
		if reason != "" {
			row.Note = reason
			continue
		}
		if err != nil || ip == "" || randomErr != nil {
			row.Note = "Test server unavailable"
			continue
		}
		label := map[string]string{"home": "Home Wi-Fi", "usb": "OnePlus USB", "both": "50/50"}[mode]
		for _, upload := range []bool{false, true} {
			dir := "download"
			if upload {
				dir = "upload"
			}
			r.save("Testing " + label + " " + dir)
			phase, stop := context.WithCancel(ctx)
			// Discard a measurement if a route drops or the phone starts sharing Wi-Fi.
			watched := make(chan string, 1)
			go func() {
				ticker := time.NewTicker(time.Second)
				defer ticker.Stop()
				for {
					select {
					case <-phase.Done():
						watched <- ""
						return
					case <-ticker.C:
						if why := unavailable(phase, mode); why != "" && phase.Err() == nil {
							watched <- why
							stop()
							return
						}
					}
				}
			}()
			rate, e := measure(phase, ip, mode, upload, payload)
			stop()
			why := <-watched
			if why == "" {
				why = unavailable(ctx, mode)
			}
			if why != "" {
				row.Note = why
				break
			}
			if e != nil {
				row.Note = "Could not finish " + dir
				break
			}
			if upload {
				row.Up = rate.mbps
			} else {
				row.Down = rate.mbps
				row.DownloadBytes = rate.byPath
				row.FirstByteMs = rate.firstByte.Milliseconds()
				row.WarmupMs = rate.warmup.Milliseconds()
				row.DownloadMs = rate.duration.Milliseconds()
			}
		}
	}
	r.Finished = time.Now().Unix()
	r.save("Finished")
}
func main() {
	if len(os.Args) == 2 && os.Args[1] == "large" {
		runLargeDownload()
		return
	}
	if len(os.Args) == 2 && os.Args[1] == "compare" {
		runComparison()
		return
	}
	if len(os.Args) != 1 {
		os.Exit(2)
	}
	run()
}
