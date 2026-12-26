// Decode the pinned Go test image once. This executable is outside the timed path.
package main

import (
	"image/png"
	"os"
)

func main() {
	img, err := png.Decode(os.Stdin)
	if err != nil || img.Bounds().Dx() != 150 || img.Bounds().Dy() != 103 {
		os.Exit(2)
	}
	rgb := make([]byte, 0, 150*103*3)
	for y := 0; y < 103; y++ {
		for x := 0; x < 150; x++ {
			r, g, b, _ := img.At(x, y).RGBA()
			rgb = append(rgb, byte(r>>8), byte(g>>8), byte(b>>8))
		}
	}
	if _, err := os.Stdout.Write(rgb); err != nil {
		os.Exit(1)
	}
}
