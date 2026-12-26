package main

import (
	"encoding/binary"
	"image"
	"image/color"
	"time"
)

func render(src, out []byte) []byte {
	year := int(binary.BigEndian.Uint16(src))
	day := time.Date(year, time.Month(src[2]), int(src[3]), 0, 0, 0, 0, time.UTC).YearDay()
	roi := image.Rect(int(src[4])-64, int(src[5])-64, int(src[6])-64, int(src[7])-64)
	rect := roi.Intersect(image.Rect(0, 0, 128, 96))
	out = binary.BigEndian.AppendUint16(out, uint16(day))
	out = binary.BigEndian.AppendUint16(out, uint16(rect.Dx()*rect.Dy()))
	bias := day%63 - 31
	for y := rect.Min.Y; y < rect.Max.Y; y++ {
		for x := rect.Min.X; x < rect.Max.X; x++ {
			i := 8 + 3*(y*128+x)
			luma, cb, cr := color.RGBToYCbCr(src[i], src[i+1], src[i+2])
			luma = uint8(min(255, max(0, int(luma)+bias)))
			r, g, b := color.YCbCrToRGB(luma, cb, cr)
			out = append(out, r, g, b)
		}
	}
	return out
}
