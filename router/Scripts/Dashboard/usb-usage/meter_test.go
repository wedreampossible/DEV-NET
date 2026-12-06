package main

import (
	"os"
	"path/filepath"
	"syscall"
	"testing"
)

func TestLifetime(t *testing.T) {
	s := ledger{Version: 1, Boot: "one"}
	check := func(id uint32, raw counts, deleted bool, want counts, gap bool) {
		t.Helper()
		s.observe(id, raw, deleted, 123)
		if s.Usage != want || s.Gap != gap {
			t.Fatalf("after index %d %#v: %+v; want %+v gap=%v", id, raw, s, want, gap)
		}
	}
	check(15, counts{900, 400}, false, counts{}, false)
	check(15, counts{1000, 450}, false, counts{100, 50}, false)
	check(15, counts{1030, 480}, true, counts{130, 80}, false)
	check(15, counts{1030, 480}, true, counts{130, 80}, false)
	check(0, counts{}, false, counts{130, 80}, false)
	check(22, counts{1100, 18}, false, counts{1230, 98}, false)
	check(22, counts{1100, 18}, false, counts{1230, 98}, false)
	check(22, counts{3, 20}, false, counts{1233, 100}, true)
	check(22, counts{10, 1}, false, counts{1240, 101}, true)
	p := filepath.Join(t.TempDir(), "state")
	if err := publish(p, s, true); err != nil {
		t.Fatal(err)
	}
	same, err := restore(p, "one")
	if err != nil || same != s {
		t.Fatal(same, err)
	}
	same.observe(22, counts{20, 11}, false, 124)
	if same.Usage != (counts{1250, 111}) {
		t.Fatal(same)
	}
	other, err := restore(p, "two")
	if err != nil {
		t.Fatal(err)
	}
	other.observe(22, counts{80, 5}, false, 125)
	if other.Usage != (counts{1320, 106}) || !other.Gap {
		t.Fatal(other)
	}
	if err = os.WriteFile(p, []byte("{"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = restore(p, "two"); err == nil {
		t.Fatal("silently reset corrupt history")
	}
}

func TestInitiallyUnpluggedAndMissedDelete(t *testing.T) {
	s := ledger{}
	s.observe(0, counts{}, false, 100)
	s.observe(3, counts{50, 3}, false, 101)
	s.observe(4, counts{100, 4}, false, 102)
	if s.Usage != (counts{150, 7}) || !s.Gap {
		t.Fatal(s)
	}
}

func TestMissingNameWithSameLiveIndex(t *testing.T) {
	s := ledger{}
	s.observe(3, counts{200, 100}, false, 100)
	s.observe(0, counts{}, false, 101)
	s.observe(3, counts{270, 150}, false, 102)
	if s.Usage != (counts{70, 50}) {
		t.Fatal(s)
	}
	s.observe(0, counts{}, false, 103)
	s.observe(3, counts{275, 155}, true, 104)
	s.observe(3, counts{275, 155}, true, 105)
	s.observe(3, counts{35, 3}, false, 106) // Explicit index reuse after a real deletion.
	if s.Usage != (counts{110, 58}) {
		t.Fatal(s)
	}
}

// Read an actual kernel reply without changing any device or sending packets.
func TestNetlink(t *testing.T) {
	fd, err := syscall.Socket(syscall.AF_NETLINK, syscall.SOCK_RAW, syscall.NETLINK_ROUTE)
	if err != nil {
		t.Fatal(err)
	}
	defer syscall.Close(fd)
	if err = syscall.SetsockoptTimeval(fd, syscall.SOL_SOCKET, syscall.SO_RCVTIMEO, &syscall.Timeval{Sec: 2}); err != nil {
		t.Fatal(err)
	}
	s := ledger{}
	for seq, name := range []string{"lo", "no-such-usb0"} {
		if err = query(fd, name, uint32(seq+1)); err != nil {
			t.Fatal(err)
		}
		buf := make([]byte, 32768)
		n, _, err := syscall.Recvfrom(fd, buf, 0)
		if err != nil {
			t.Fatal(err)
		}
		msgs, err := syscall.ParseNetlinkMessage(buf[:n])
		if err != nil || len(msgs) != 1 {
			t.Fatal(err, len(msgs))
		}
		ok, err := consume(&s, name, msgs[0], 200)
		if err != nil || !ok || s.Present != (seq == 0) {
			t.Fatalf("%v %v state=%+v", ok, err, s)
		}
		if seq == 0 {
			del := msgs[0]
			del.Header.Type = syscall.RTM_DELLINK
			ok, err = consume(&s, name, del, 201)
			if !ok || err != nil || s.Present || s.Gap {
				t.Fatal(s, err)
			}
		}
	}
}
