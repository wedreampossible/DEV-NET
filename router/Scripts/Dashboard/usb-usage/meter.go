// Passive accounting for the USB netdevice selected by SmartWAN (usb0).
package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

const (
	device     = "usb0"
	runtimeDir = "/var/run/wilko-usb-usage"
	statePath  = "/overlay/wilko-usb-usage.json"
)

type counts struct {
	RX uint64 `json:"rx"`
	TX uint64 `json:"tx"`
}

type ledger struct {
	Version int    `json:"version"`
	Boot    string `json:"boot"`
	Since   int64  `json:"since"`
	Index   uint32 `json:"ifindex"`
	Present bool   `json:"present"`
	Retired bool   `json:"retired"`
	Raw     counts `json:"raw"`
	Usage   counts `json:"usage"`
	Gap     bool   `json:"gap"`
}

func increment(previous, current uint64) uint64 {
	if current < previous {
		return current
	}
	return current - previous
}

// A final DELLINK carries the departing interface's counters even after its
// sysfs directory is gone. Commit that last delta before retiring its index.
func (s *ledger) observe(index uint32, raw counts, deleted bool, now int64) {
	if s.Since == 0 {
		s.Since = now
		s.Index, s.Raw, s.Present, s.Retired = index, raw, index != 0 && !deleted, deleted
		return
	}
	if index == 0 { // The named GETLINK returned ENODEV.
		if s.Present {
			s.Gap = true
		}
		s.Present = false
		return
	}
	if s.Index == index && s.Retired && deleted {
		return
	}
	if deleted && s.Present && s.Index != index {
		s.Gap = true
		return
	}
	if s.Retired || index != s.Index {
		if s.Present {
			s.Gap = true
		}
		s.Raw = counts{} // New instance starts at zero, even if its first RX exceeds the old RX.
	}
	if raw.RX < s.Raw.RX || raw.TX < s.Raw.TX {
		s.Gap = true
	}
	s.Usage.RX += increment(s.Raw.RX, raw.RX)
	s.Usage.TX += increment(s.Raw.TX, raw.TX)
	s.Index, s.Raw, s.Present, s.Retired = index, raw, !deleted, deleted
}

func restore(path, boot string) (ledger, error) {
	var s ledger
	b, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return ledger{Version: 1, Boot: boot}, nil
	}
	if err != nil {
		return s, err
	}
	if err = json.Unmarshal(b, &s); err != nil {
		return s, err
	}
	if s.Version != 1 || s.Since <= 0 || s.Boot == "" || (s.Present && s.Index == 0) {
		return s, errors.New("invalid USB ledger")
	}
	if s.Boot != boot {
		s.Gap = s.Gap || s.Present
		s.Boot, s.Index, s.Raw, s.Present, s.Retired = boot, 0, counts{}, false, false
	}
	return s, nil
}

func publish(path string, value any, durable bool) error {
	dir := filepath.Dir(path)
	f, err := os.CreateTemp(dir, ".usb-usage-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	err = json.NewEncoder(f).Encode(value)
	if err == nil && durable {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if err = os.Rename(f.Name(), path); err != nil || !durable {
		return err
	}
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}

var order = binary.NativeEndian

// Request only the configured interface. Replies and link notifications share
// one ordered socket, avoiding races between sysfs polls and unplug messages.
func query(fd int, name string, seq uint32) error {
	attrLen := 4 + len(name) + 1
	msg := make([]byte, syscall.NLMSG_HDRLEN+syscall.SizeofIfInfomsg+((attrLen+3)&^3))
	order.PutUint32(msg, uint32(len(msg)))
	order.PutUint16(msg[4:], syscall.RTM_GETLINK)
	order.PutUint16(msg[6:], syscall.NLM_F_REQUEST)
	order.PutUint32(msg[8:], seq)
	attr := msg[syscall.NLMSG_HDRLEN+syscall.SizeofIfInfomsg:]
	order.PutUint16(attr, uint16(attrLen))
	order.PutUint16(attr[2:], syscall.IFLA_IFNAME)
	copy(attr[4:], name)
	return syscall.Sendto(fd, msg, 0, &syscall.SockaddrNetlink{Family: syscall.AF_NETLINK})
}

func consume(s *ledger, name string, m syscall.NetlinkMessage, now int64) (bool, error) {
	switch m.Header.Type {
	case syscall.NLMSG_OVERRUN:
		return false, syscall.ENOBUFS
	case syscall.NLMSG_ERROR:
		if len(m.Data) < 4 {
			return false, syscall.EPROTO
		}
		code := syscall.Errno(-int32(order.Uint32(m.Data)))
		if code == syscall.ENODEV {
			s.observe(0, counts{}, false, now)
			return true, nil
		}
		if code != 0 {
			return false, code
		}
		return false, nil
	case syscall.RTM_NEWLINK, syscall.RTM_DELLINK:
	default:
		return false, nil
	}
	if len(m.Data) < syscall.SizeofIfInfomsg {
		return false, syscall.EPROTO
	}
	if m.Data[0] != syscall.AF_UNSPEC {
		return false, nil
	}
	attrs, err := syscall.ParseNetlinkRouteAttr(&m)
	if err != nil {
		return false, err
	}
	var label string
	var stats []byte
	for _, a := range attrs {
		switch a.Attr.Type {
		case syscall.IFLA_IFNAME:
			label = string(bytes.TrimRight(a.Value, "\x00"))
		case 23:
			stats = a.Value // IFLA_STATS64 in linux/if_link.h
		}
	}
	if label != name {
		return false, nil
	}
	if len(stats) < 32 {
		return false, errors.New("link message lacks 64-bit byte counters")
	}
	index := order.Uint32(m.Data[4:])
	if index == 0 {
		return false, syscall.EPROTO
	}
	s.observe(index, counts{order.Uint64(stats[16:]), order.Uint64(stats[24:])}, m.Header.Type == syscall.RTM_DELLINK, now)
	return true, nil
}

func monitor() error {
	lock, err := os.OpenFile(runtimeDir+"/lock", os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return err
	}
	defer lock.Close()
	if err = syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		return err
	}
	fd, err := syscall.Socket(syscall.AF_NETLINK, syscall.SOCK_RAW|syscall.SOCK_CLOEXEC, syscall.NETLINK_ROUTE)
	if err != nil {
		return err
	}
	defer syscall.Close(fd)
	if err = syscall.Bind(fd, &syscall.SockaddrNetlink{Family: syscall.AF_NETLINK, Groups: 1}); err != nil {
		return err
	}
	if err = syscall.SetsockoptTimeval(fd, syscall.SOL_SOCKET, syscall.SO_RCVTIMEO, &syscall.Timeval{Sec: 1}); err != nil {
		return err
	}
	boot, err := os.ReadFile("/proc/sys/kernel/random/boot_id")
	if err != nil {
		return err
	}
	s, err := restore(statePath, strings.TrimSpace(string(boot)))
	if err != nil {
		return err
	}
	saved := s
	var lastSave, nextQuery time.Time
	var seq uint32
	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGTERM, os.Interrupt)
	defer signal.Stop(stop)
	buf := make([]byte, 128*1024)
	for {
		select {
		case <-stop:
			if s.Since > 0 {
				return publish(statePath, s, true)
			}
			return nil
		default:
		}
		now := time.Now()
		if !now.Before(nextQuery) {
			seq++
			if err = query(fd, device, seq); err != nil {
				return err
			}
			nextQuery = now.Add(5 * time.Second)
		}
		n, _, flags, from, err := syscall.Recvmsg(fd, buf, nil, 0)
		if err == syscall.EAGAIN || err == syscall.EINTR {
			continue
		}
		if err == syscall.ENOBUFS || flags&syscall.MSG_TRUNC != 0 {
			s.Gap = true
			if s.Since > 0 {
				if err = publish(statePath, s, true); err != nil {
					return err
				}
			}
			return errors.New("link events lost; restarting with saved totals")
		}
		if err != nil {
			return err
		}
		if peer, ok := from.(*syscall.SockaddrNetlink); !ok || peer.Pid != 0 {
			continue
		}
		msgs, err := syscall.ParseNetlinkMessage(buf[:n])
		if err != nil {
			return err
		}
		for _, m := range msgs {
			now = time.Now()
			previous := s
			changed, err := consume(&s, device, m, now.Unix())
			if err != nil {
				s.Gap = true
				if s.Since > 0 {
					if e := publish(statePath, s, true); e != nil {
						return e
					}
				}
				return err
			}
			if !changed {
				continue
			}
			reset := s.Index == previous.Index && (s.Raw.RX < previous.Raw.RX || s.Raw.TX < previous.Raw.TX)
			transition := reset || s.Index != saved.Index || s.Present != saved.Present || s.Gap != saved.Gap
			if s != saved && (transition || now.Sub(lastSave) >= 5*time.Minute) {
				if err = publish(statePath, s, true); err != nil {
					return err
				}
				saved, lastSave = s, now
			}
			status := struct {
				ledger
				Updated int64 `json:"updated"`
			}{s, now.Unix()}
			if err = publish(runtimeDir+"/status", status, false); err != nil {
				return err
			}
		}
	}
}

func main() {
	if err := monitor(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
