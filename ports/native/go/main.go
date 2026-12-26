// Reference executable. Fixed-size frames with validated dates, see docs/NATIVE_BETA.md.
package main

import (
	"io"
	"os"
)

const stride = 8 + 128*96*3

func main() {
	src, err := io.ReadAll(os.Stdin)
	if err != nil || len(src)%stride != 0 {
		os.Exit(2)
	}
	out := make([]byte, 0, len(src))
	for len(src) > 0 {
		out = render(src[:stride], out)
		src = src[stride:]
	}
	if _, err = os.Stdout.Write(out); err != nil {
		os.Exit(1)
	}
}
