//go:build !windows

package service

import (
	"context"
	"errors"
	"io"
)

func speechEnabled() bool { return false }
func speechRun(context.Context, io.Reader) ([]byte, error) {
	return nil, errors.New("requires Windows")
}
