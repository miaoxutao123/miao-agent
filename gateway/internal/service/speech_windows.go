package service

import (
	"context"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
)

func speechExe() string {
	return filepath.Join(os.Getenv("SYSTEMROOT"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
}
func speechEnabled() bool {
	_, err := os.Stat(speechExe())
	return err == nil
}
func speechRun(ctx context.Context, input io.Reader) ([]byte, error) {
	// Fixed framework adapter. Only typed JSON travels on stdin. Do not inherit gateway keys.
	cmd := exec.CommandContext(ctx, speechExe(), "-NoProfile", "-NonInteractive", "-Command", windowsVoice)
	cmd.Stdin = input
	cmd.Dir = filepath.Dir(speechExe())
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	for _, k := range []string{"SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "ProgramFiles", "ProgramData", "COMSPEC"} {
		if v := os.Getenv(k); v != "" {
			cmd.Env = append(cmd.Env, k+"="+v)
		}
	}
	return cmd.Output()
}
