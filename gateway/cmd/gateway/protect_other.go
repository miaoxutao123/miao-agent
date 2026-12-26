//go:build !windows

package main

// Unix uses an owner-only file (0600) in the user's configuration directory.
// Do not claim OS-backed encryption where it isn't available.
func protect(b []byte) ([]byte, error)   { return b, nil }
func unprotect(b []byte) ([]byte, error) { return b, nil }
