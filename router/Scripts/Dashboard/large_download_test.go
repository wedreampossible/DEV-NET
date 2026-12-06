package main

import (
	"bufio"
	"bytes"
	"context"
	"fmt"
	"net"
	"net/http"
	"testing"
	"time"
)

func TestLargeAllocation(t *testing.T) {
	for _, test := range []struct{ percent, n, a, b int }{{48, 16, 7, 8}, {50, 4, 2, 2}, {70, 10, 7, 7}, {40, 10, 4, 4}} {
		got := largeAllocation(test.percent)
		if got.streams != test.n || got.first != test.a || got.second != test.b {
			t.Errorf("%d got %+v", test.percent, got)
		}
	}
	for p := 1; p < 100; p++ {
		a := largeAllocation(p)
		if a.first < 1 || a.second >= a.streams || a.streams%2 != 0 {
			t.Fatal(p, a)
		}
	}
}

// Exercise persistent HTTP requests, per-interface allocation, the finite byte
// budget and an early EOF without consuming any tether data.
func TestLargeFiniteDownload(t *testing.T) {
	for _, short := range []bool{false, true} {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		body := bytes.Repeat([]byte("x"), mib)
		open := func(ctx context.Context, dev string) (*stream, error) {
			a, b := net.Pipe()
			go func() {
				defer b.Close()
				reader := bufio.NewReader(b)
				for {
					req, err := http.ReadRequest(reader)
					if err != nil {
						return
					}
					if req.URL.Query().Get("ckSize") != "1" {
						return
					}
					fmt.Fprintf(b, "HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n", len(body))
					if short && dev == usb {
						b.Write(body[:1024])
						return
					}
					if _, err = b.Write(body); err != nil {
						return
					}
				}
			}()
			return &stream{a, bufio.NewReader(a)}, nil
		}
		r := largeRun{Arm: "auto", Home: 1}
		err := measureLarge(ctx, &r, 4, mib, 12, open, func() {})
		cancel()
		if short {
			if err == nil || len(r.Elapsed) == 13 {
				t.Fatal("short segment accepted")
			}
		} else {
			if err != nil || len(r.Elapsed) != 13 || r.PathBytes[0] < mib || r.PathBytes[1] < 3*mib || r.PathBytes[0]+r.PathBytes[1] != 12*mib {
				t.Fatal(r, err)
			}
			for i := 1; i < len(r.Elapsed); i++ {
				if r.Elapsed[i] < r.Elapsed[i-1] {
					t.Fatal("time reversed")
				}
			}
		}
	}
}
