package service

import (
	"bytes"
	"encoding/binary"
	"image"
	"image/jpeg"
	"image/png"
)

// Strata's count endpoint charges a fixed placeholder regardless of image
// resolution. Reserve an additional token per 16x16 tile (rounded up on
// each axis), with a floor for small images. This is a planning estimate,
// not the model's tokenizer. Only upstream usage settles the charge.
func imageTokenEstimate(mime string, data []byte) int {
	var cfg image.Config
	var err error
	switch mime {
	case "image/png":
		cfg, err = png.DecodeConfig(bytes.NewReader(data))
	case "image/jpeg":
		cfg, err = jpeg.DecodeConfig(bytes.NewReader(data))
	case "image/webp":
		cfg.Width, cfg.Height = webpSize(data)
	default:
		return 0
	}
	w, h := cfg.Width, cfg.Height
	// Bound each dimension before multiplication. Even 8 full-size images
	// together stay well below the ledger's signed 32-bit token limit.
	if err != nil || w < 1 || h < 1 || w > 16384 || h > 16384 || w*h > 64<<20 {
		return 0
	}
	return max(256, ((w+15)/16)*((h+15)/16))
}

// Read only static WebP frame headers. An extended canvas must agree with
// the coded frame. Chunk lengths include no padding, but RIFF offsets do.
func webpSize(b []byte) (int, int) {
	le := binary.LittleEndian
	if len(b) < 12 || string(b[:4]) != "RIFF" || string(b[8:12]) != "WEBP" || le.Uint32(b[4:8]) != uint32(len(b)-8) {
		return 0, 0
	}
	var canvasW, canvasH, w, h int
	for b = b[12:]; len(b) > 0; {
		if len(b) < 8 {
			return 0, 0
		}
		size := le.Uint32(b[4:8])
		if size > uint32(len(b)-8) || size+size%2 > uint32(len(b)-8) {
			return 0, 0
		}
		chunk := b[8 : 8+size]
		switch string(b[:4]) {
		case "VP8X":
			if size != 10 || chunk[0]&2 != 0 || canvasW != 0 || w != 0 {
				return 0, 0
			}
			canvasW = int(le.Uint32(chunk[3:7])>>8) + 1
			canvasH = int(le.Uint32(chunk[6:10])>>8) + 1
		case "VP8 ":
			if w != 0 || size < 10 || chunk[0]&1 != 0 || string(chunk[3:6]) != "\x9d\x01\x2a" {
				return 0, 0
			}
			w, h = int(le.Uint16(chunk[6:8])&0x3fff), int(le.Uint16(chunk[8:10])&0x3fff)
			if w == 0 || h == 0 {
				return 0, 0
			}
		case "VP8L":
			if w != 0 || size < 5 || chunk[0] != 0x2f || chunk[4]&0xe0 != 0 {
				return 0, 0
			}
			dims := le.Uint32(chunk[1:5])
			w, h = int(dims&0x3fff)+1, int((dims>>14)&0x3fff)+1
		case "ANIM", "ANMF":
			return 0, 0
		}
		b = b[8+size+size%2:]
	}
	if canvasW != 0 && (canvasW != w || canvasH != h) {
		return 0, 0
	}
	return w, h
}
