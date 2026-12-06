package main

import (
	"encoding/json"
	"math"
	"strings"
	"testing"
)

func TestNewConnectionShare(t *testing.T) {
	base := link{LimitDown: 100, LimitUp: 20, RTT: 20, Floor: 20, Delivery: 1}
	st := stats{Links: [2]link{base, base}, HomeShare: 50}
	if target(st, 1000) != 50 {
		t.Fatal("equal capacity")
	}
	st.Links[1].LimitDown = 200
	if target(st, 1000) != 40 {
		t.Fatal("limit abrupt weight changes")
	}
	st.HomeShare = 34
	if target(st, 1000) != 34 {
		t.Fatal("deadband")
	}
	st.Links[1].Delivery = .25
	if target(st, 1000) != 44 {
		t.Fatal("declining USB delivery")
	}
	st.Links[1] = base
	st.Links[1].RTT = 140
	if score(st.Links[1]) >= score(base) {
		t.Fatal("USB queuing")
	}
	st.Links[1] = base
	st.Links[1].Up = 19
	if score(st.Links[1]) >= score(base) {
		t.Fatal("upstream saturation")
	}
	if delivery(.5, nil) <= .5 || delivery(1, []float64{.3}) >= 1 {
		t.Fatal("delivery recovery or response")
	}
}
func TestEnrolledLinksOnly(t *testing.T) {
	for _, on := range []bool{false, true} {
		s := settings{"manual", 30, true, on}
		if !valid(s) || strings.Contains(include(s), "usb0") == on || strings.Contains(include(s), "phy0-sta0") {
			t.Fatal(s)
		}
		if !strings.HasPrefix(program(s, true), "flush chain inet fw4 "+table+"\n") {
			t.Fatal("atomic replacement")
		}
	}
	if strings.Count(include(settings{"manual", 1, false, false}), "counter drop") != 2 {
		t.Fatal("pause both")
	}
	if valid(settings{"manual", 0, true, true}) || valid(settings{"fixed", 50, true, true}) {
		t.Fatal("invalid settings accepted")
	}
}

func TestPairedDownloadCalibration(t *testing.T) {
	// Solo results slightly favor home. On a simultaneous 2+2 test, USB
	// delivered three times as many measured bytes as home.
	var sample speedResult
	err := json.Unmarshal([]byte(`{"finished":1000,"rows":{"home":{"down":110},"usb":{"down":90},"both":{"down":128,"downloadMs":2000,"downloadBytes":{"phy0-sta0":8000000,"usb0":24000000}}}}`), &sample)
	if err != nil {
		t.Fatal(err)
	}
	c := calibrate(sample)
	if c.weight(1000) >= 1 || c.weight(4600) <= c.weight(1000) || math.Abs(c.weight(4600)*c.weight(4600)-c.weight(1000)) > 1e-12 {
		t.Fatal(c)
	}
	st := stats{Calibration: c, Links: [2]link{{LimitDown: 110, LimitUp: 20}, {LimitDown: 90, LimitUp: 20}}}
	if got := target(st, 1000); got != 39 {
		t.Fatalf("home share %d", got)
	}
	if c.weight(999) != 1 || (downloadCalibration{}).weight(1000) != 1 {
		t.Fatal("legacy or clock rollback")
	}
	both := sample.Rows["both"]
	both.DownloadBytes[devices[0]], both.DownloadBytes[devices[1]] = 31999999, 1
	if calibrate(sample).weight(1000) != 2 {
		t.Fatal("uncapped home correction")
	}
	both.DownloadBytes[devices[0]], both.DownloadBytes[devices[1]] = 1, 31999999
	if calibrate(sample).weight(1000) != .5 {
		t.Fatal("uncapped USB correction")
	}
	both.DownloadBytes[devices[0]] = 1000000
	if calibrate(sample).weight(1000) != 1 {
		t.Fatal("inconsistent byte budget")
	}
	delete(sample.Rows, "both")
	if calibrate(sample).weight(1000) != 1 {
		t.Fatal("missing paired result")
	}
}

func sustainedFixture(t *testing.T) largeSample {
	t.Helper()
	var s largeSample
	const sample = `{"source":"router","phase":"Finished","started":1000,"finished":1030,"streams":14,
	"runs":[{"arm":"fixed","home":7,"pathBytes":[71303168,130023424]},
	{"arm":"auto"},{"arm":"usb"},{"arm":"auto"},{"arm":"fixed","home":7,"pathBytes":[62914560,138412032]}]}`
	if err := json.Unmarshal([]byte(sample), &s); err != nil {
		t.Fatal(err)
	}
	for _, i := range []int{0, 4} {
		for j := 0; j <= 48; j++ {
			s.Runs[i].ElapsedMs = append(s.Runs[i].ElapsedMs, int64(j*125))
		}
	}
	return s
}

func TestSustainedDownloadWeight(t *testing.T) {
	s := sustainedFixture(t)
	var d sustainedDownload
	d.observe(s, 1030)
	if d.confidence(1030) != 1 || d.confidence(4630) != .5 || d.confidence(1029) != 0 ||
		d.confidence(1030+8*3600) != 0 || math.Abs(d.Mbps[0]-89.47848533) > .0001 || d.Mbps[1] != 2*d.Mbps[0] {
		t.Fatal(d)
	}
	st := stats{Links: [2]link{{LimitDown: 98.4, LimitUp: 22}, {LimitDown: 120.2, LimitUp: 10}},
		Calibration: downloadCalibration{Finished: 1030, HomeOddsFactor: 1.30}, Sustained: d}
	if got := target(st, 1030); got != 33 {
		t.Fatalf("equal-stream download target %d", got)
	}
	st.HomeShare = 53
	if target(st, 1030) != 43 {
		t.Fatal("slew limit bypassed")
	}
	st.HomeShare = 0
	st.Links[1].Down = d.Mbps[1] * .9
	if target(st, 1030) <= 50 {
		t.Fatal("sustained sample suppressed current congestion")
	}
}

func TestSustainedDownloadRejectsUnusableEvidence(t *testing.T) {
	for _, change := range []func(*largeSample){
		func(s *largeSample) { s.Source = "wired-laptop" }, func(s *largeSample) { s.Phase = "Stopped" },
		func(s *largeSample) { s.Runs = s.Runs[:4] }, func(s *largeSample) { s.Runs[4].Home = 8 },
		func(s *largeSample) { s.Runs[0].PathBytes[1]-- }, func(s *largeSample) { s.Runs[4].ElapsedMs = nil },
		func(s *largeSample) { s.Runs[0].ElapsedMs[30] = -1 }, func(s *largeSample) { s.Runs[4].Arm = "auto" },
		func(s *largeSample) { s.Started = 900 }, func(s *largeSample) { s.Finished = 1200 },
	} {
		s := sustainedFixture(t)
		change(&s)
		d := sustainedDownload{GatewaySince: 900, Finished: 990, Mbps: [2]float64{10, 20}}
		saved := d
		d.observe(s, 1100)
		if d != saved {
			t.Fatal("invalid measurement replaced last calibration", d)
		}
	}
}
