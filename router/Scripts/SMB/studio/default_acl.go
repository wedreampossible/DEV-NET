// Install the shared directory's default POSIX ACL. KSMBD's own default ACL
// gives the owning group read/execute even when the mode mask permits writes.
package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"os"
	"syscall"
)

func setDefault() error {
	const dir = "/mnt/nas/STUDIO"
	fd, err := syscall.Open(dir, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer syscall.Close(fd)
	var st syscall.Stat_t
	if err = syscall.Fstat(fd, &st); err != nil {
		return err
	}
	if st.Dev != 179<<8|3 || st.Mode&07777 != 02770 || st.Gid < 32768 {
		return fmt.Errorf("unexpected STUDIO volume or permissions")
	}
	// POSIX ACL xattr version 2, in kernel tag order. Named group rights must
	// be writable as well as the ACL mask for cross-account modifications.
	var acl bytes.Buffer
	binary.Write(&acl, binary.LittleEndian, uint32(2))
	for _, e := range []struct {
		Tag, Perm uint16
		ID        uint32
	}{
		{1, 7, 0xffffffff}, {4, 7, 0xffffffff}, {8, 7, st.Gid}, {16, 7, 0xffffffff}, {32, 0, 0xffffffff},
	} {
		binary.Write(&acl, binary.LittleEndian, e)
	}
	path := fmt.Sprintf("/proc/self/fd/%d", fd)
	old := make([]byte, 4096)
	n, err := syscall.Getxattr(path, "system.posix_acl_default", old)
	if err == nil {
		if bytes.Equal(old[:n], acl.Bytes()) {
			return nil
		}
		return fmt.Errorf("existing default ACL needs review")
	}
	if err != syscall.ENODATA {
		return err
	}
	return syscall.Setxattr(path, "system.posix_acl_default", acl.Bytes(), 1)
}
func main() {
	if err := setDefault(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
