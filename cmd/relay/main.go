package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"github.com/RiKan47/relay-inference/internal/api"
	"github.com/RiKan47/relay-inference/internal/store"
)

func env(k, v string) string {
	if x := os.Getenv(k); x != "" {
		return x
	}
	return v
}
func run() error {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	tokens := map[string]string{}
	if e := json.Unmarshal([]byte(os.Getenv("TENANT_TOKENS")), &tokens); e != nil {
		return fmt.Errorf("TENANT_TOKENS must be a JSON object: %w", e)
	}
	if len(tokens) == 0 {
		return fmt.Errorf("at least one tenant token is required")
	}
	seen := map[string]bool{}
	for id, t := range tokens {
		if id == "" || len(t) < 16 || seen[t] {
			return fmt.Errorf("tenant IDs must be nonempty and tokens distinct with at least 16 bytes")
		}
		seen[t] = true
	}
	worker := os.Getenv("WORKER_TOKEN")
	if len(worker) < 16 || seen[worker] {
		return fmt.Errorf("WORKER_TOKEN must contain at least 16 bytes and differ from tenant tokens")
	}
	s, e := store.New(ctx, os.Getenv("DATABASE_URL"))
	if e != nil {
		return e
	}
	defer s.Close()
	if e = s.Migrate(ctx); e != nil {
		return e
	}
	capacity, e := strconv.Atoi(env("TENANT_CAPACITY", "100"))
	if e != nil || capacity < 1 {
		return fmt.Errorf("invalid TENANT_CAPACITY")
	}
	lease, e := strconv.Atoi(env("LEASE_SECONDS", "30"))
	if e != nil || lease < 1 || lease > 300 {
		return fmt.Errorf("invalid LEASE_SECONDS")
	}
	s.Lease = time.Duration(lease) * time.Second
	for id := range tokens {
		if e = s.Tenant(ctx, id, capacity); e != nil {
			return e
		}
	}
	a := &api.API{Store: s, Tokens: tokens, WorkerToken: worker}
	srv := &http.Server{Addr: env("LISTEN_ADDR", ":8080"), Handler: a.Handler(), ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 8192}
	errs := make(chan error, 1)
	go func() { slog.Info("relay listening", "address", srv.Addr); errs <- srv.ListenAndServe() }()
	tick := time.NewTicker(time.Second)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			c, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()
			return srv.Shutdown(c)
		case e := <-errs:
			if e != http.ErrServerClosed {
				return e
			}
			return nil
		case <-tick.C:
			c, cancel := context.WithTimeout(ctx, 5*time.Second)
			e = s.Sweep(c)
			cancel()
			if e != nil {
				slog.Error("lease sweep failed", "error", e)
			}
		}
	}
}
func main() {
	if e := run(); e != nil {
		slog.Error("relay stopped", "error", e)
		os.Exit(1)
	}
}
