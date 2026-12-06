package main

import (
	"bufio"
	"context"
	"fmt"
	"net"
	"net/http"
	"strings"
	"testing"
	"time"
)

// A slow lane has delivered measured bytes and then stalls indefinitely. The
// other lane can finish the aggregate sample without waiting for that socket.
func TestSharedDownloadFinishesWithSlowResponseOpen(t *testing.T) {
	const goal = 48 * 1024
	meter := newDownloadMeter(0, goal)
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	startFast := make(chan struct{})
	slowPartial := make(chan struct{})
	stopServers := make(chan struct{})
	defer close(stopServers)
	results := make(chan error, 2)
	for _, device := range []string{home, usb} {
		client, peer := net.Pipe()
		defer client.Close()
		go func(dev string) {
			defer peer.Close()
			req, err := http.ReadRequest(bufio.NewReader(peer))
			if err != nil {
				return
			}
			if req.URL.Query().Get("ckSize") != "36" {
				return
			}
			fmt.Fprintf(peer, "HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n", downloadSize)
			if dev == usb {
				peer.Write([]byte(strings.Repeat("s", 4096)))
				close(slowPartial)
			} else {
				select {
				case <-startFast:
				case <-stopServers:
					return
				}
				peer.Write([]byte(strings.Repeat("f", goal)))
			}
			<-stopServers
		}(device)
		go func(dev string) { s := stream{client, bufio.NewReader(client)}; results <- s.download(ctx, dev, meter) }(device)
	}
	select {
	case <-slowPartial:
	case <-ctx.Done():
		t.Fatal("slow lane never started")
	}
	// net.Pipe's Write completing only guarantees the reader received the bytes.
	for {
		meter.mu.Lock()
		slow := meter.byPath[usb]
		meter.mu.Unlock()
		if slow == 4096 {
			break
		}
		if ctx.Err() != nil {
			t.Fatal("slow lane progress was never recorded")
		}
		time.Sleep(time.Millisecond)
	}
	close(startFast)
	select {
	case <-meter.complete:
	case <-ctx.Done():
		t.Fatal("sample waited on unfinished response")
	}
	if meter.byPath[usb] != 4096 || meter.byPath[home] != goal-4096 || meter.finish.IsZero() {
		t.Fatal(meter.byPath)
	}
	if err := <-results; err != nil {
		t.Fatal(err)
	}
}

func TestShortDownloadCannotCompleteSample(t *testing.T) {
	client, peer := net.Pipe()
	defer client.Close()
	go func() {
		defer peer.Close()
		http.ReadRequest(bufio.NewReader(peer))
		fmt.Fprint(peer, "HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort")
	}()
	s := stream{client, bufio.NewReader(client)}
	meter := newDownloadMeter(0, 100)
	if s.download(context.Background(), home, meter) == nil || !meter.finish.IsZero() || meter.byPath[home] != 5 {
		t.Fatal("incomplete body counted as a completed test")
	}
}

func TestWarmupBytesAndRequestLatencyExcluded(t *testing.T) {
	meter := newDownloadMeter(12, 20)
	before := time.Now()
	meter.count(home, 8)
	if !meter.start.IsZero() || len(meter.byPath) != 0 {
		t.Fatal("warmup counted")
	}
	meter.count(usb, 10)
	if meter.byPath[usb] != 6 || meter.remaining != 14 || meter.first.Before(before) || meter.start.Before(meter.first) {
		t.Fatal("boundary bytes counted incorrectly")
	}
	if !meter.count(home, 19) || meter.byPath[home] != 14 || meter.finish.Before(meter.start) {
		t.Fatal("budget or timer incorrect")
	}
}
