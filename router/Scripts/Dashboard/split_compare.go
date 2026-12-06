// Compare per-connection steering on the two eligible uplinks. Both arms run the
// same finite-file workload; the throughput includes connection setup and TLS.
package main

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"os/exec"
	"sync"
	"time"
)

const compareFile = "/tmp/wilko-dashboard-speed/comparison"
const blockFlows = 25
const comparisonBlocks = 4
const parallelFlows = 4
const smallUpload = mib / 8

type splitBlock struct {
	Arm       string `json:"arm"`
	Direction string `json:"direction"`
	HomeFlows int    `json:"homeFlows"`
	USBFlows  int    `json:"usbFlows"`
	Ns        int64  `json:"elapsedNs"`
}

type splitRates struct {
	Down float64 `json:"down,omitempty"`
	Up   float64 `json:"up,omitempty"`
}

type comparison struct {
	Started     int64        `json:"started"`
	Finished    int64        `json:"finished,omitempty"`
	HomePercent int          `json:"homePercent,omitempty"`
	Phase       string       `json:"phase"`
	Note        string       `json:"note,omitempty"`
	Fixed       splitRates   `json:"fixed"`
	Auto        splitRates   `json:"auto"`
	Blocks      []splitBlock `json:"blocks,omitempty"`
}

func automaticPercent(ctx context.Context) (int, error) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	data, err := exec.CommandContext(ctx, "/usr/libexec/wilko-uplink-policy", "rpc", "status").Output()
	if err != nil {
		return 0, errors.New("Cannot read the automatic split")
	}
	var s struct {
		OK       bool
		Settings struct {
			Mode      string
			Home, USB bool
		}
		Effective []int
	}
	if json.Unmarshal(data, &s) != nil || !s.OK {
		return 0, errors.New("Uplink status unavailable")
	}
	if s.Settings.Mode != "auto" {
		return 0, errors.New("Select Automatic in Adjust balance to compare splits")
	}
	if !s.Settings.Home || !s.Settings.USB || len(s.Effective) != 2 || s.Effective[0] < 1 || s.Effective[1] < 1 || s.Effective[0]+s.Effective[1] != 100 {
		return 0, errors.New("Both uplinks must be active")
	}
	return s.Effective[0], nil
}

// Use the same evenly spaced allocation as a weighted cycle. Over 100 new
// connections every integer percentage is representable, including 49/51.
func comparisonPaths(percent, block int) []string {
	paths := make([]string, blockFlows)
	for i := range paths {
		slot := block*blockFlows + i
		paths[i] = usb
		if ((slot+1)*percent)/100 > (slot*percent)/100 {
			paths[i] = home
		}
	}
	return paths
}

func runFlows(ctx context.Context, paths []string, transfer func(context.Context, string) error) error {
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	jobs := make(chan string, len(paths))
	for _, path := range paths {
		jobs <- path
	}
	close(jobs)
	var workers sync.WaitGroup
	for range parallelFlows {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for path := range jobs {
				if ctx.Err() != nil {
					return
				}
				if err := transfer(ctx, path); err != nil {
					cancel(err)
					return
				}
			}
		}()
	}
	workers.Wait()
	return context.Cause(ctx)
}

func checkComparison(ctx context.Context, homePercent int) error {
	if why := unavailable(ctx, "both"); why != "" {
		return errors.New(why)
	}
	current, err := automaticPercent(ctx)
	if err != nil {
		return err
	}
	if current != homePercent {
		return errors.New("The automatic split changed. Run the comparison again")
	}
	return nil
}

func watchSplit(ctx context.Context, percent int) (context.Context, context.CancelCauseFunc) {
	ctx, cancel := context.WithCancelCause(ctx)
	go func() {
		ticker := time.NewTicker(time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				if err := checkComparison(ctx, percent); err != nil {
					cancel(err)
					return
				}
			}
		}
	}()
	return ctx, cancel
}

func compareTransfers(ctx context.Context, c *comparison, ip string, payload []byte) error {
	ctx, cancel := watchSplit(ctx, c.HomePercent)
	defer cancel(nil)
	for direction, name := range []string{"download", "upload"} {
		upload := direction == 1
		size := mib
		if upload {
			size = smallUpload
		}
		elapsed := [2]time.Duration{}
		for block := range comparisonBlocks {
			for turn := range 2 {
				// Counterbalance order over time and reverse it for upload.
				arm := (block + direction + turn) % 2
				percent, label := 50, "fixed"
				if arm == 1 {
					percent, label = c.HomePercent, "auto"
				}
				paths := comparisonPaths(percent, block)
				c.Phase = fmt.Sprintf("%s %d/%d · %s · %d/%d", name, block+1, comparisonBlocks, label, percent, 100-percent)
				writeResult(compareFile, c)
				start := time.Now()
				err := runFlows(ctx, paths, func(ctx context.Context, dev string) error {
					s, err := openStream(ctx, dev, ip)
					if err != nil {
						return err
					}
					defer s.conn.Close()
					stop := context.AfterFunc(ctx, func() { s.conn.Close() })
					defer stop()
					return s.transfer(ctx, upload, size, payload)
				})
				took := time.Since(start)
				if cause := context.Cause(ctx); cause != nil {
					return cause
				}
				if err != nil {
					return fmt.Errorf("Incomplete %s batch on %s (%w)", name, label, err)
				}
				if err := checkComparison(ctx, c.HomePercent); err != nil {
					return err
				}
				homeFlows := 0
				for _, path := range paths {
					if path == home {
						homeFlows++
					}
				}
				c.Blocks = append(c.Blocks, splitBlock{label, name, homeFlows, len(paths) - homeFlows, took.Nanoseconds()})
				elapsed[arm] += took
			}
		}
		for arm, r := range []*splitRates{&c.Fixed, &c.Auto} {
			rate := float64(blockFlows*comparisonBlocks*size) * 8 / elapsed[arm].Seconds() / 1e6
			if upload {
				r.Up = rate
			} else {
				r.Down = rate
			}
		}
	}
	return nil
}

func runComparison() {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	c := comparison{Started: time.Now().Unix(), Phase: "Reading automatic split"}
	writeResult(compareFile, &c)
	defer func() { c.Finished = time.Now().Unix(); c.Phase = "Finished"; writeResult(compareFile, &c) }()
	percent, err := automaticPercent(ctx)
	if err != nil {
		c.Note = err.Error()
		return
	}
	c.HomePercent = percent
	if err := checkComparison(ctx, percent); err != nil {
		c.Note = err.Error()
		return
	}
	if percent == 50 {
		c.Note = "Automatic already uses 50/50. Both policies have the same split."
		return
	}
	ip, err := testServerIP(ctx)
	if err != nil {
		c.Note = "Test server unavailable"
		return
	}
	payload := make([]byte, smallUpload)
	if _, err := rand.Read(payload); err != nil {
		c.Note = "Cannot prepare the upload"
		return
	}
	if err := compareTransfers(ctx, &c, ip, payload); err != nil {
		c.Note = err.Error()
	}
}
