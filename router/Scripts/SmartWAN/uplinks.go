// Router-side policy for new forwarded IPv4 connections on the enrolled uplinks.
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"hash/fnv"
	"io"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const config = "/etc/nftables.d/42-wilko-uplinks.nft"
const stateDir = "/var/run/wilko-balance"
const snapshot = stateDir + "/adaptive.json"
const table = "wilko_uplink_selection"

var devices = [2]string{"phy0-sta0", "usb0"}

type settings struct {
	Mode    string `json:"mode"`
	Percent int    `json:"percent"`
	Home    bool   `json:"home"`
	USB     bool   `json:"usb"`
}

var defaults = settings{"auto", 50, true, true}

func bit(b bool) int {
	if b {
		return 1
	}
	return 0
}
func valid(s settings) bool {
	return (s.Mode == "auto" || s.Mode == "manual") && s.Percent >= 1 && s.Percent <= 99
}
func include(s settings) string {
	var b strings.Builder
	fmt.Fprintf(&b, "# smartwan-uplinks %s %d %d %d\nchain %s {\n    type filter hook forward priority -11; policy accept;\n", s.Mode, s.Percent, bit(s.Home), bit(s.USB), table)
	for i, on := range []bool{s.Home, s.USB} {
		if !on {
			fmt.Fprintf(&b, "    iifname \"br-lan\" oifname %q counter drop\n", devices[i])
		}
	}
	b.WriteString("}\n")
	return b.String()
}
func get() (settings, error) {
	raw, e := os.ReadFile(config)
	if os.IsNotExist(e) {
		return defaults, nil
	}
	if e != nil {
		return settings{}, e
	}
	f := strings.Fields(strings.SplitN(string(raw), "\n", 2)[0])
	if len(f) != 6 {
		return settings{}, errors.New("unrecognized settings file")
	}
	n, _ := strconv.Atoi(f[3])
	s := settings{f[2], n, f[4] == "1", f[5] == "1"}
	if !valid(s) || include(s) != string(raw) {
		return settings{}, errors.New("unrecognized settings file")
	}
	return s, nil
}
func atomic(path string, data []byte) error {
	f, e := os.CreateTemp(filepath.Dir(path), ".smartwan-*")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	_, e = f.Write(data)
	closeErr := f.Close()
	if e != nil {
		return e
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(f.Name(), path)
}
func command(in string, name string, args ...string) error {
	c := exec.Command(name, args...)
	c.Stdin = strings.NewReader(in)
	if out, e := c.CombinedOutput(); e != nil {
		return fmt.Errorf("%s: %s", name, strings.TrimSpace(string(out)))
	}
	return nil
}
func program(s settings, exists bool) string {
	text := ""
	if exists {
		text = "flush chain inet fw4 " + table + "\n"
	}
	return text + "table inet fw4 {\n" + include(s) + "}\n"
}
func save(s settings) error {
	if !valid(s) {
		return errors.New("invalid mode or share")
	}
	lock, e := os.OpenFile("/var/lock/wilko-uplinks.lock", os.O_CREATE|os.O_RDWR, 0600)
	if e != nil {
		return e
	}
	defer lock.Close()
	if e = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX); e != nil {
		return e
	}
	old, e := get()
	if e != nil {
		return e
	}
	_, e = os.Stat(config)
	previous := e == nil
	exists := exec.Command("nft", "list", "chain", "inet", "fw4", table).Run() == nil
	if exists && !previous {
		return errors.New("chain name already occupied")
	}
	text := program(s, exists)
	if e = command(text, "nft", "-c", "-f", "-"); e != nil {
		return e
	}
	if e = atomic(config, []byte(include(s))); e != nil {
		return e
	}
	if e = command("", "fw4", "check"); e == nil {
		e = command(text, "nft", "-f", "-")
	}
	if e != nil {
		if previous {
			if undo := atomic(config, []byte(include(old))); undo != nil {
				return undo
			}
		} else {
			if undo := os.Remove(config); undo != nil {
				return undo
			}
		}
		return e
	}
	return nil
}

type link struct {
	RX, TX                                             uint64
	Down, Up, LimitDown, LimitUp, RTT, Floor, Delivery float64
}
type speedResult struct {
	Finished int64
	Rows     map[string]struct {
		Down, Up      float64
		DownloadMs    int64
		DownloadBytes map[string]int64
	}
}

// With equal numbers of simultaneous connections, the per-path byte counts
// reveal relative delivery that separate speed tests can miss.
type downloadCalibration struct {
	Finished       int64
	HomeOddsFactor float64
}

func calibrate(result speedResult) downloadCalibration {
	c := downloadCalibration{Finished: result.Finished}
	both := result.Rows["both"]
	home, usb := result.Rows["home"].Down, result.Rows["usb"].Down
	h, u := both.DownloadBytes[devices[0]], both.DownloadBytes[devices[1]]
	if home <= 0 || usb <= 0 || both.Down <= 0 || both.DownloadMs <= 0 || h <= 0 || u <= 0 || len(both.DownloadBytes) != 2 {
		return c
	}
	// Require byte counts consistent with the completed aggregate download.
	measured := (float64(h) + float64(u)) * 8 / float64(both.DownloadMs) / 1000
	if math.Abs(measured/both.Down-1) > .02 {
		return c
	}
	// Blend the solo and simultaneous ratios in log space. Bound the
	// correction so a single short speed test cannot dominate the controller.
	c.HomeOddsFactor = bounded(math.Sqrt((float64(h)/float64(u))/(home/usb)), .5, 2)
	return c
}

func (c downloadCalibration) weight(now int64) float64 {
	age := now - c.Finished
	if c.HomeOddsFactor < .5 || c.HomeOddsFactor > 2 || c.Finished <= 0 || age < 0 {
		return 1
	}
	// The paired observation loses half its influence each hour.
	return math.Pow(c.HomeOddsFactor, math.Exp2(-float64(age)/3600))
}

// Only the two fixed, equal-connection runs measure relative delivery without
// feeding our chosen weights back into their own calibration.
type largeSample struct {
	Source, Phase     string
	Started, Finished int64
	Streams           int
	Runs              []struct {
		Arm       string
		Home      int
		ElapsedMs []int64
		PathBytes []int64
	}
}

type sustainedDownload struct {
	GatewaySince int64
	Finished     int64
	Mbps         [2]float64
}

func (d *sustainedDownload) observe(s largeSample, now int64) {
	if s.Source != "router" || s.Phase != "Finished" || s.Started <= d.GatewaySince ||
		s.Finished <= d.Finished || s.Finished < s.Started || s.Finished > now ||
		s.Streams < 4 || s.Streams > 16 || s.Streams%2 != 0 || len(s.Runs) != 5 {
		return
	}
	const step = 4 * 1024 * 1024
	const total = 48 * step
	var bytes [2]int64
	var elapsed int64
	for i, arm := range []string{"fixed", "auto", "usb", "auto", "fixed"} {
		r := s.Runs[i]
		if r.Arm != arm {
			return
		}
		if arm != "fixed" {
			continue
		}
		if r.Home != s.Streams/2 || len(r.PathBytes) != 2 || len(r.ElapsedMs) != 49 ||
			r.ElapsedMs[0] != 0 || r.ElapsedMs[48] <= 0 ||
			r.PathBytes[0] < int64(r.Home)*step || r.PathBytes[1] < int64(r.Home)*step ||
			r.PathBytes[0] > total || r.PathBytes[1] != total-r.PathBytes[0] {
			return
		}
		for j := 1; j < len(r.ElapsedMs); j++ {
			if r.ElapsedMs[j] < r.ElapsedMs[j-1] {
				return
			}
		}
		elapsed += r.ElapsedMs[48]
		for j := range bytes {
			bytes[j] += r.PathBytes[j]
		}
	}
	for i := range bytes {
		d.Mbps[i] = float64(bytes[i]) * 8 / float64(elapsed) / 1000
	}
	d.Finished = s.Finished
}

func (d sustainedDownload) confidence(now int64) float64 {
	age := now - d.Finished
	if d.Finished <= 0 || age < 0 || age >= 8*3600 || d.Mbps[0] <= 0 || d.Mbps[1] <= 0 {
		return 0
	}
	return math.Exp2(-float64(age) / 3600)
}

type stats struct {
	Calibration  downloadCalibration
	Sustained    sustainedDownload
	Benchmarking bool
	Time         float64
	Updated      float64
	Seed         int64
	HomeShare    int
	Links        [2]link
	Gateways     [2]string
	Flows        map[string]flow
}

func read(path string) string           { b, _ := os.ReadFile(path); return strings.TrimSpace(string(b)) }
func previous() stats                   { var s stats; json.Unmarshal([]byte(read(snapshot)), &s); return s }
func bounded(v, lo, hi float64) float64 { return math.Max(lo, math.Min(hi, v)) }
func counter(path string) uint64        { n, _ := strconv.ParseUint(read(path), 10, 64); return n }
func probe(dev string) float64 {
	ctx, stop := context.WithTimeout(context.Background(), 1500*time.Millisecond)
	defer stop()
	b, _ := exec.CommandContext(ctx, "ping", "-4", "-n", "-c", "1", "-W", "1", "-I", dev, "1.1.1.1").Output()
	for _, field := range strings.Fields(string(b)) {
		if strings.HasPrefix(field, "time=") {
			n, _ := strconv.ParseFloat(strings.TrimPrefix(field, "time="), 64)
			return n
		}
	}
	return 0
}

// Compare an established transfer to its own recent best delivery rate. Drop
// idle/completed flows from the estimate; an idle link is not a slow link.
type flow struct {
	Bytes uint64
	Peak  float64
}

func observeFlows(prev map[string]flow, dt float64) (map[string]flow, [2][]float64) {
	seen := map[string]flow{}
	var ratios [2][]float64
	f, e := os.Open("/proc/net/nf_conntrack")
	if e != nil {
		return seen, ratios
	}
	defer f.Close()
	scan := bufio.NewScanner(f)
	for scan.Scan() && len(seen) < 768 {
		fields := strings.Fields(scan.Text())
		if len(fields) < 18 || fields[2] != "tcp" || fields[5] != "ESTABLISHED" {
			continue
		}
		var bytesRX, mark uint64
		for _, v := range fields[10:] {
			if n, ok := strings.CutPrefix(v, "bytes="); ok {
				bytesRX, _ = strconv.ParseUint(n, 10, 64)
			}
			if n, ok := strings.CutPrefix(v, "mark="); ok {
				mark, _ = strconv.ParseUint(n, 10, 32)
			}
		}
		idx := 0
		switch mark & 0x30000000 {
		case 0x10000000:
		case 0x20000000:
			idx = 1
		default:
			continue
		}
		h := fnv.New64a()
		fmt.Fprint(h, idx, strings.Join(fields[6:10], " "))
		key := strconv.FormatUint(h.Sum64(), 16)
		old, ok := prev[key]
		item := flow{Bytes: bytesRX}
		if ok && dt > 0 && dt < 35 && bytesRX >= old.Bytes {
			rate := float64(bytesRX-old.Bytes) * 8 / dt / 1e6
			item.Peak = math.Max(rate, old.Peak*math.Exp(-dt/120))
			if old.Peak >= 1 && rate >= .2 {
				ratios[idx] = append(ratios[idx], bounded(rate/old.Peak, .15, 1))
			}
		}
		seen[key] = item
	}
	return seen, ratios
}
func delivery(old float64, samples []float64) float64 {
	if old <= 0 {
		old = 1
	}
	if len(samples) == 0 {
		return old + .12*(1-old)
	}
	sort.Float64s(samples)
	return old + .45*(samples[len(samples)/2]-old)
}
func score(l link) float64 {
	// Compare available capacity. Idle traffic alone supplies no speed estimate.
	eff := l.Delivery
	if eff <= 0 {
		eff = 1
	}
	down := math.Max(1, l.LimitDown*eff)
	up := math.Max(1, l.LimitUp)
	used := math.Max(l.Down/down, l.Up/up)
	quality := 1.0
	if l.RTT > 0 && l.Floor > 0 {
		quality = bounded((l.Floor+12)/l.RTT, .2, 1)
	}
	return down * bounded(1-used, .15, 1) * quality
}
func target(st stats, now int64) int {
	// Fresh sustained delivery supersedes the short calibration. As it ages,
	// blend back towards the short estimate while applying live load and RTT.
	w := st.Sustained.confidence(now)
	links := st.Links
	if w > 0 {
		for i := range links {
			base := math.Max(1, links[i].LimitDown)
			links[i].LimitDown = base * math.Pow(st.Sustained.Mbps[i]/base, w)
		}
	}
	a, b := score(links[0])*math.Pow(st.Calibration.weight(now), 1-w), score(links[1])
	want := int(math.Round(bounded(100*a/(a+b), 10, 90)))
	if st.HomeShare == 0 {
		return want
	}
	if abs(want-st.HomeShare) < 4 {
		return st.HomeShare
	}
	return int(bounded(float64(want), float64(st.HomeShare-10), float64(st.HomeShare+10)))
}
func abs(n int) int {
	if n < 0 {
		return -n
	}
	return n
}
func benchmarkActive() bool {
	lock, err := os.Open("/tmp/wilko-dashboard-speed/lock")
	if err != nil {
		return false
	}
	defer lock.Close()
	err = syscall.Flock(int(lock.Fd()), syscall.LOCK_SH|syscall.LOCK_NB)
	return err == syscall.EWOULDBLOCK
}
func tick(s settings, gates [2]string) (int, error) {
	st := previous()
	f := strings.Fields(read("/proc/uptime"))
	if len(f) == 0 {
		return 50, errors.New("clock unavailable")
	}
	now, _ := strconv.ParseFloat(f[0], 64)
	dt := now - st.Time
	var speed speedResult
	json.Unmarshal([]byte(read("/tmp/wilko-dashboard-speed/result")), &speed)
	benchmark := benchmarkActive()
	cleanInterval := !benchmark && !st.Benchmarking
	st.Benchmarking = benchmark
	wall := time.Now().Unix()
	if st.Gateways != gates {
		// Do not carry a measured correction across an uplink replacement.
		st.Calibration = downloadCalibration{Finished: st.Seed}
		st.Sustained = sustainedDownload{GatewaySince: wall}
	}
	if speed.Finished > st.Calibration.Finished && speed.Finished >= st.Seed && gates[0] != "-" && gates[1] != "-" {
		st.Calibration = calibrate(speed)
	}
	if st.Gateways != gates || !cleanInterval {
		st.Flows = nil
	}
	flows, ratios := observeFlows(st.Flows, dt)
	st.Flows = flows
	var rtt [2]float64
	active := cleanInterval && s.Mode == "auto" && s.Home && s.USB && gates[0] != "-" && gates[1] != "-"
	if active && (now-st.Updated >= 10 || st.Updated == 0) {
		c := make(chan float64, 1)
		go func() { c <- probe(devices[0]) }()
		rtt[1] = probe(devices[1])
		rtt[0] = <-c
	}
	for i, name := range []string{"home", "usb"} {
		l := &st.Links[i]
		base := "/sys/class/net/" + devices[i] + "/statistics/"
		rx, tx := counter(base+"rx_bytes"), counter(base+"tx_bytes")
		fresh := st.Time == 0 || dt <= 0 || dt > 35 || st.Gateways[i] != gates[i] || rx < l.RX || tx < l.TX
		if fresh {
			l.Down = 0
			l.Up = 0
			l.RTT = 0
			l.Floor = 0
			l.Delivery = 1
		} else if cleanInterval {
			// EWMA of delivered Mbps, with a roughly ten-second time constant.
			l.Delivery = delivery(l.Delivery, ratios[i])
			alpha := 1 - math.Exp(-dt/10)
			l.Down += (float64(rx-l.RX)*8/dt/1e6 - l.Down) * alpha
			l.Up += (float64(tx-l.TX)*8/dt/1e6 - l.Up) * alpha
		}
		l.RX = rx
		l.TX = tx
		if l.LimitDown <= 0 {
			l.LimitDown = 100
			l.LimitUp = 20
		}
		v := speed.Rows[name]
		if speed.Finished > st.Seed {
			if v.Down > 0 {
				l.LimitDown = v.Down
			}
			if v.Up > 0 {
				l.LimitUp = v.Up
			}
		}
		l.LimitDown = math.Max(l.LimitDown, l.Down)
		l.LimitUp = math.Max(l.LimitUp, l.Up)
		if rtt[i] > 0 {
			if l.Floor == 0 {
				l.Floor = rtt[i]
				l.RTT = rtt[i]
			} else {
				l.Floor = math.Min(rtt[i], l.Floor*1.005)
				l.RTT = .5*l.RTT + .5*rtt[i]
			}
		}
	}
	if active && (now-st.Updated >= 10 || st.Updated == 0) {
		var sample largeSample
		if json.Unmarshal([]byte(read("/tmp/wilko-dashboard-speed/large-result")), &sample) == nil {
			st.Sustained.observe(sample, wall)
		}
		st.HomeShare = target(st, wall)
		st.Updated = now
	}
	if st.HomeShare == 0 {
		st.HomeShare = 50
	}
	st.Gateways = gates
	st.Time = now
	if speed.Finished > st.Seed {
		st.Seed = speed.Finished
	}
	b, e := json.Marshal(st)
	if e == nil {
		e = atomic(snapshot, b)
	}
	return st.HomeShare, e
}
func emit(v any) { json.NewEncoder(os.Stdout).Encode(v) }
func rpc(method string) {
	s, e := get()
	if e != nil {
		emit(map[string]any{"ok": false, "error": e.Error()})
		return
	}
	switch method {
	case "status":
		st := previous()
		var effective [2]int
		plan := strings.Fields(strings.SplitN(read(stateDir+"/current"), "\n", 2)[0])
		if len(plan) == 4 {
			switch plan[1] {
			case "balanced":
				for _, line := range strings.Split(read(stateDir+"/current"), "\n") {
					_, rest, ok := strings.Cut(line, "numgen inc mod 100 { ")
					if ok {
						slots, _, ok := strings.Cut(rest, " }")
						if ok {
							effective[0] = len(strings.Split(slots, ","))
							effective[1] = 100 - effective[0]
						}
					}
				}
			case "home":
				effective[0] = 100
			case "cellular":
				effective[1] = 100
			}
		} else if s.Home && hasDefault(devices[0]) {
			effective[0] = 100
		}
		if !s.Home {
			effective[0] = 0
		}
		if !s.USB {
			effective[1] = 0
		}
		st.Flows = nil
		emit(map[string]any{"ok": true, "settings": s, "effective": effective, "connected": []bool{hasDefault(devices[0]), hasDefault(devices[1])}, "stats": st})
	case "set":
		var req struct {
			Mode    *string `json:"mode"`
			Percent *int    `json:"percent"`
			Home    *bool   `json:"home"`
			USB     *bool   `json:"usb"`
		}
		raw, e := io.ReadAll(io.LimitReader(os.Stdin, 2049))
		if e != nil || len(raw) > 2048 || json.NewDecoder(bytes.NewReader(raw)).Decode(&req) != nil || req.Mode == nil || req.Percent == nil || req.Home == nil || req.USB == nil {
			emit(map[string]any{"ok": false, "error": "Invalid settings"})
			return
		}
		s = settings{*req.Mode, *req.Percent, *req.Home, *req.USB}
		if e = save(s); e != nil {
			emit(map[string]any{"ok": false, "error": e.Error()})
			return
		}
		emit(map[string]bool{"ok": true})
	default:
		os.Exit(2)
	}
}
func hasDefault(dev string) bool {
	for _, line := range strings.Split(read("/proc/net/route"), "\n") {
		f := strings.Fields(line)
		if len(f) > 7 && f[0] == dev && f[1] == "00000000" && f[7] == "00000000" {
			return true
		}
	}
	return false
}
func main() {
	if len(os.Args) == 3 && os.Args[1] == "rpc" {
		rpc(os.Args[2])
		return
	}
	if len(os.Args) != 4 || os.Args[1] != "decision" {
		os.Exit(2)
	}
	s, e := get()
	if e != nil {
		fmt.Fprintln(os.Stderr, e)
		os.Exit(1)
	}
	share, e := tick(s, [2]string{os.Args[2], os.Args[3]})
	if e != nil {
		share = 50
	}
	if s.Mode == "manual" {
		share = s.Percent
	}
	fmt.Println(share, bit(s.Home), bit(s.USB))
}
