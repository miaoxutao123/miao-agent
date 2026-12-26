package main

import (
	"bytes"
	"encoding/json"
	"flag"
	"log"
	"miao.local/gateway/internal/service"
	"net/http"
	"os"
	"time"
)

func main() {
	config := flag.String("config", "config.example.json", "trusted gateway configuration")
	db := flag.String("db", "gateway.db", "private SQLite file for this instance")
	flag.Parse()
	b, err := os.ReadFile(*config)
	if err != nil {
		log.Fatal(err)
	}
	var cfg service.Config
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.DisallowUnknownFields()
	if err = dec.Decode(&cfg); err != nil {
		log.Fatal(err)
	}
	h, err := service.New(cfg, *db)
	if err != nil {
		log.Fatal(err)
	}
	defer h.Close()
	server := &http.Server{Addr: cfg.Listen, Handler: h, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16384}
	log.Printf("gateway listening on %s", cfg.Listen)
	if err := server.ListenAndServe(); err != nil && err != http.ErrServerClosed {
		log.Fatal(err)
	}
}
