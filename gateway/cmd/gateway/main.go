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
	config := flag.String("config", "", "trusted gateway configuration (default config.example.json without -profiles)")
	listen := flag.String("listen", "", "override the gateway loopback address and port")
	db := flag.String("db", "gateway.db", "private SQLite file for this instance")
	profiles := flag.String("profiles", "", "load saved model connections from this file or 'default'")
	configure := flag.Bool("setup", false, "manage model connections using one JSON request from stdin")
	flag.Parse()
	if *configure || *profiles != "" {
		path, err := profileFile(*profiles)
		if err != nil {
			log.Fatal(err)
		}
		*profiles = path
	}
	if *configure {
		_ = json.NewEncoder(os.Stdout).Encode(setup(*profiles, os.Stdin))
		return
	}
	var cfg service.Config
	if *profiles != "" && *config == "" {
		cfg = service.Config{Listen: "127.0.0.1:8721", MaxInflight: 32, MaxQueue: 6, Deadline: 120,
			Clients: map[string]service.Client{"agent": {TokenEnv: "MIAO_GATEWAY_TOKEN", Project: "gateway"}}}
	} else {
		if *config == "" {
			*config = "config.example.json"
		}
		b, err := os.ReadFile(*config)
		if err != nil {
			log.Fatal(err)
		}
		dec := json.NewDecoder(bytes.NewReader(b))
		dec.DisallowUnknownFields()
		if err = dec.Decode(&cfg); err != nil {
			log.Fatal(err)
		}
	}
	if *listen != "" {
		cfg.Listen = *listen
	}
	if *profiles != "" {
		v, err := readVault(*profiles)
		if err != nil {
			log.Fatal(err)
		}
		if v.Active == "" {
			log.Fatal("no active model connection")
		}
		if err := service.ApplyProfiles(&cfg, v.Profiles, v.Active); err != nil {
			log.Fatal(err)
		}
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
