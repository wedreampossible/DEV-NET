package main

import (
	"archive/zip"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

func TestPublishOrder(t *testing.T) {
	dir := t.TempDir()
	apk := func(filename string, code int) string {
		t.Helper()
		name := filepath.Join(dir, filename)
		f, err := os.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		z := zip.NewWriter(f)
		if code > 0 {
			w, err := z.Create("assets/devnet-release.json")
			if err != nil {
				t.Fatal(err)
			}
			fmt.Fprintf(w, `{"package":"com.wilko.devnet.mobile","version":%q,"code":%d}`, filename, code)
		}
		if err := z.Close(); err != nil {
			t.Fatal(err)
		}
		if err := f.Close(); err != nil {
			t.Fatal(err)
		}
		return name
	}
	legacy := apk("legacy", 0)
	a, b, c := apk("a", 15), apk("b", 16), apk("c", 16)
	for _, tc := range []struct {
		next, was string
		ok        bool
	}{
		{a, filepath.Join(dir, "missing"), true}, {a, legacy, true}, {b, a, true}, {b, b, true},
		{a, b, false}, {c, b, false}, {legacy, b, false},
	} {
		if err := checkPublish(tc.next, tc.was); (err == nil) != tc.ok {
			t.Fatalf("%s to %s: %v", tc.was, tc.next, err)
		}
	}
}
