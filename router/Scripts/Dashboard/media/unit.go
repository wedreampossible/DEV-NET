package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

// Unit mode serves only the new spare's enrolled STUDIO directory. Existing
// installations keep using the original guest and nearby socket handlers.
func unitAccount(folder, file string) error {
	raw, err := os.ReadFile(file)
	if err != nil {
		return err
	}
	var a mediaAccount
	if err = json.Unmarshal(raw, &a); err != nil {
		return err
	}
	salt, e1 := hex.DecodeString(a.Salt)
	digest, e2 := hex.DecodeString(a.Hash)
	if e1 != nil || e2 != nil || len(salt) != 16 || len(digest) != 32 || a.Mode != "write" {
		return errors.New("invalid Studio verifier")
	}
	fi, err := os.Lstat(folder)
	if err != nil || !fi.IsDir() {
		return errors.New("studio folder is unavailable")
	}
	_, a.Inode = statID(fi)
	raw, err = json.Marshal(a)
	if err != nil {
		return err
	}
	return os.WriteFile(file, raw, 0600)
}
func unitFingerprint(dir string) error {
	raw, err := os.ReadFile(filepath.Join(dir, "studio.pem"))
	if err != nil {
		return err
	}
	block, _ := pem.Decode(raw)
	if block == nil || block.Type != "CERTIFICATE" {
		return errors.New("missing Studio certificate")
	}
	fmt.Printf("%x\n", sha256.Sum256(block.Bytes))
	return nil
}
func unitCert(dir string) error {
	cert := filepath.Join(dir, "studio.pem")
	if _, err := os.Stat(cert); err == nil {
		return nil
	} else if !os.IsNotExist(err) {
		return err
	}
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return err
	}
	serial, err := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 128))
	if err != nil {
		return err
	}
	host, err := os.Hostname()
	if err != nil {
		return err
	}
	tmpl := x509.Certificate{SerialNumber: serial, Subject: pkix.Name{CommonName: host}, DNSNames: []string{host, host + ".lan"}, NotBefore: time.Now().Add(-24 * time.Hour), NotAfter: time.Now().AddDate(5, 0, 0), KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
	if addrs, err := net.InterfaceAddrs(); err == nil {
		for _, addr := range addrs {
			if ip, _, err := net.ParseCIDR(addr.String()); err == nil && !ip.IsLoopback() {
				tmpl.IPAddresses = append(tmpl.IPAddresses, ip)
			}
		}
	}
	der, err := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, &key.PublicKey, key)
	if err != nil {
		return err
	}
	priv, err := x509.MarshalECPrivateKey(key)
	if err != nil {
		return err
	}
	// Publish the pair as one file so a retry cannot leave a mismatched certificate and key.
	data := append(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: priv})...)
	tmp, err := os.CreateTemp(dir, ".cert-")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	_, err = tmp.Write(data)
	ce := tmp.Close()
	if err != nil {
		return err
	}
	if ce != nil {
		return ce
	}
	return os.Rename(tmp.Name(), cert)
}
func unitWeb(folder, config, address string) error {
	ip := net.ParseIP(address)
	if ip == nil || ip.To4() == nil || ip.IsUnspecified() {
		return errors.New("interface address required")
	}
	base, err := os.OpenRoot(folder)
	if err != nil {
		return err
	}
	defer base.Close()
	fi, err := base.Stat(".")
	if err != nil {
		return err
	}
	device, inode := statID(fi)
	g := guest{device: device, uploads: &uploadPool{}, folder: func(p Pass) (*os.Root, error) {
		if p.Library != "STUDIO" || p.FolderInode != inode {
			return nil, os.ErrPermission
		}
		return base.OpenRoot(".")
	}}
	login := newMediaLogins(g, config)
	login.unit = true
	mux := http.NewServeMux()
	mux.Handle("/media/studio/", login)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		http.Redirect(w, r, "/media/studio/", http.StatusTemporaryRedirect)
	})
	srv := http.Server{Addr: net.JoinHostPort(address, "9443"), Handler: mux, ReadHeaderTimeout: 8 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16 << 10}
	crt := filepath.Join(config, "studio.pem")
	return srv.ListenAndServeTLS(crt, crt)
}
