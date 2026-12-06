package main

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"
)

func TestComparisonAllocations(t *testing.T) {
	for pct := 1; pct < 100; pct++ {
		homeCount, usbCount := 0, 0
		for block := range comparisonBlocks {
			paths := comparisonPaths(pct, block)
			for _, dev := range paths {
				switch dev {
				case home:
					homeCount++
				case usb:
					usbCount++
				default:
					t.Fatal(dev)
				}
			}
		}
		if homeCount != pct || usbCount != 100-pct {
			t.Fatalf("%d%% produced %d/%d", pct, homeCount, usbCount)
		}
	}
}

func TestCompareCompletesOnlyAfterEveryTransfer(t *testing.T) {
	var active, finished atomic.Int32
	err := runFlows(context.Background(), comparisonPaths(43, 0), func(context.Context, string) error {
		if active.Add(1) > parallelFlows {
			t.Error("too many simultaneous flows")
		}
		time.Sleep(time.Millisecond)
		active.Add(-1)
		finished.Add(1)
		return nil
	})
	if err != nil || finished.Load() != blockFlows || active.Load() != 0 {
		t.Fatal(err, finished.Load(), active.Load())
	}
}

func TestCompareRejectsPartialBatch(t *testing.T) {
	failure := errors.New("link dropped")
	var attempts atomic.Int32
	err := runFlows(context.Background(), comparisonPaths(43, 0), func(ctx context.Context, _ string) error {
		if attempts.Add(1) == 1 {
			return failure
		}
		<-ctx.Done()
		return ctx.Err()
	})
	if !errors.Is(err, failure) || attempts.Load() > parallelFlows {
		t.Fatal(err, attempts.Load())
	}
}
