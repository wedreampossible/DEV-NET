// The router streams five finite downloads to memory. Fixed and automatic
// bracket a USB-only control so both policies are sampled early and late.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"math"
	"sync"
	"time"
)

const (
	largeCurrent  = "/tmp/wilko-dashboard-speed/large-current"
	largeResult   = "/tmp/wilko-dashboard-speed/large-result"
	largeSegment  = 4 * mib
	largeSegments = 48
)

type largeRun struct {
	Arm       string  `json:"arm"`
	Home      int     `json:"home"`
	Elapsed   []int64 `json:"elapsedMs"` // One milestone per 4 MiB, including zero.
	PathBytes [2]int  `json:"pathBytes"` // Home, USB
}
type largeTest struct {
	Source      string     `json:"source"`
	Started     int64      `json:"started"`
	Finished    int64      `json:"finished,omitempty"`
	Phase       string     `json:"phase"`
	Note        string     `json:"note,omitempty"`
	HomePercent int        `json:"homePercent"`
	Streams     int        `json:"streams"`
	Runs        []largeRun `json:"runs"`
}

type allocation struct {
	streams, first, second int
	delta                  float64
}

func largeAllocation(percent int) allocation {
	var best allocation
	for n := 4; n <= 16; n += 2 {
		total := int(math.RoundToEven(float64(2*n*percent) / 100))
		if total == n && percent != 50 {
			if percent > 50 {
				total++
			} else {
				total--
			}
		}
		// Each automatic repeat must sample both paths.
		total = max(2, min(2*n-2, total))
		c := allocation{n, total / 2, (total + 1) / 2, math.Abs(float64(total)*50/float64(n) - float64(percent))}
		if best.streams == 0 || betterAllocation(c, best) {
			best = c
		}
	}
	return best
}

func betterAllocation(a, b allocation) bool {
	if a.delta <= 0.6 && b.delta <= 0.6 {
		if a.second-a.first != b.second-b.first {
			return a.second-a.first < b.second-b.first
		}
		return a.streams < b.streams
	}
	if a.delta != b.delta {
		return a.delta < b.delta
	}
	if a.second-a.first != b.second-b.first {
		return a.second-a.first < b.second-b.first
	}
	return a.streams < b.streams
}

type milestones struct {
	sync.Mutex
	start   time.Time
	bytes   [2]int
	elapsed []int64
	step    int
}

func (m *milestones) count(path, n int) {
	m.Lock()
	defer m.Unlock()
	m.bytes[path] += n
	if (m.bytes[0]+m.bytes[1])/m.step >= len(m.elapsed) {
		m.elapsed = append(m.elapsed, time.Since(m.start).Milliseconds())
	}
}
func (m *milestones) snapshot(r *largeRun) {
	m.Lock()
	defer m.Unlock()
	r.Elapsed = append([]int64(nil), m.elapsed...)
	r.PathBytes = m.bytes
}

func readSegment(ctx context.Context, s *stream, size int, buf []byte, count func(int)) error {
	res, err := s.request(ctx, false, size, nil)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.ContentLength >= 0 && res.ContentLength != int64(size) {
		s.conn.Close()
		return errors.New("unexpected download size")
	}
	var received int
	for {
		n, err := res.Body.Read(buf)
		received += n
		if received > size {
			s.conn.Close()
			return errors.New("oversized download segment")
		}
		if n > 0 {
			count(n)
		}
		if err == io.EOF && received == size {
			return nil
		}
		if err != nil {
			s.conn.Close()
			return fmt.Errorf("incomplete download segment (%d bytes): %w", received, err)
		}
	}
}

// Pre-open every socket, then release the first request on each together.
// Remaining segments go to the first free connection (as on the wired client).
func measureLarge(ctx context.Context, r *largeRun, n, size, segments int,
	open func(context.Context, string) (*stream, error), publish func()) error {
	ctx, cancel := context.WithTimeout(ctx, 90*time.Second)
	defer cancel()
	meter := milestones{elapsed: []int64{0}, step: size}
	extra := make(chan struct{}, segments-n)
	for range segments - n {
		extra <- struct{}{}
	}
	close(extra)
	start := make(chan struct{})
	ready, done := make(chan error, n), make(chan error, n)
	var workers sync.WaitGroup
	defer func() { cancel(); workers.Wait(); meter.snapshot(r) }()
	for i := range n {
		dev, path := usb, 1
		if i < r.Home {
			dev, path = home, 0
		}
		workers.Add(1)
		go func() {
			defer workers.Done()
			s, err := open(ctx, dev)
			ready <- err
			if err != nil {
				return
			}
			defer s.conn.Close()
			stop := context.AfterFunc(ctx, func() { s.conn.Close() })
			defer stop()
			select {
			case <-ctx.Done():
				return
			case <-start:
			}
			buf := make([]byte, 32*1024)
			for {
				err = readSegment(ctx, s, size, buf, func(bytes int) { meter.count(path, bytes) })
				if err != nil {
					break
				}
				if _, more := <-extra; !more {
					break
				}
			}
			done <- err
		}()
	}
	for range n {
		select {
		case <-ctx.Done():
			return context.Cause(ctx)
		case err := <-ready:
			if err != nil {
				return err
			}
		}
	}
	meter.start = time.Now()
	close(start)
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for pending := n; pending > 0; {
		select {
		case <-ctx.Done():
			return context.Cause(ctx)
		case err := <-done:
			if err != nil {
				return err
			}
			pending--
		case <-ticker.C:
			meter.snapshot(r)
			publish()
		}
	}
	meter.snapshot(r)
	if len(r.Elapsed) != segments+1 || r.PathBytes[0]+r.PathBytes[1] != segments*size ||
		r.PathBytes[0] < r.Home*size || r.PathBytes[1] < (n-r.Home)*size {
		return errors.New("incomplete download or missing uplink data")
	}
	return nil
}

func collectLarge(ctx context.Context, t *largeTest) error {
	percent, err := automaticPercent(ctx)
	if err != nil {
		return err
	}
	t.HomePercent = percent
	if err = checkComparison(ctx, percent); err != nil {
		return err
	}
	ctx, stop := watchSplit(ctx, percent)
	defer stop(nil)
	ip, err := testServerIP(ctx)
	if err != nil {
		return errors.New("Download server unavailable")
	}
	opener := func(ctx context.Context, dev string) (*stream, error) { return openStream(ctx, dev, ip) }
	a := largeAllocation(percent)
	t.Streams = a.streams
	plan := []largeRun{{Arm: "fixed", Home: a.streams / 2}, {Arm: "auto", Home: a.first}, {Arm: "usb"}, {Arm: "auto", Home: a.second}, {Arm: "fixed", Home: a.streams / 2}}
	names := map[string]string{"fixed": "Fixed 50/50", "auto": "Automatic", "usb": "OnePlus alone"}
	for i, arm := range plan {
		t.Phase = fmt.Sprintf("Download %d of %d · %s", i+1, len(plan), names[arm.Arm])
		t.Runs = append(t.Runs, arm)
		publish := func() { writeResult(largeCurrent, t) }
		publish()
		err = measureLarge(ctx, &t.Runs[i], t.Streams, largeSegment, largeSegments, opener, publish)
		if cause := context.Cause(ctx); cause != nil {
			return cause
		}
		if err != nil {
			return fmt.Errorf("%s · %w", t.Phase, err)
		}
		if err = checkComparison(ctx, percent); err != nil {
			return err
		}
	}
	return nil
}

func runLargeDownload() {
	ctx, cancel := context.WithTimeout(context.Background(), 6*time.Minute)
	defer cancel()
	t := largeTest{Source: "router", Started: time.Now().Unix(), Phase: "Reading automatic split"}
	writeResult(largeCurrent, &t)
	err := collectLarge(ctx, &t)
	t.Finished = time.Now().Unix()
	if err != nil {
		t.Phase = "Stopped"
		t.Note = err.Error()
	} else {
		t.Phase = "Finished"
		writeResult(largeResult, &t)
	}
	writeResult(largeCurrent, &t)
}
