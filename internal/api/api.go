package api

import (
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"sync/atomic"

	"github.com/RiKan47/relay-inference/internal/store"
)

type API struct {
	Store       *store.Store
	Tokens      map[string]string
	WorkerToken string
	Requests    atomic.Int64
	Stale       atomic.Int64
	Rejected    atomic.Int64
}

func (a *API) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /{$}", consoleHandler)
	mux.HandleFunc("GET /invoices", invoiceConsoleHandler)
	mux.HandleFunc("POST /v1/documents", a.submitDocument)
	mux.HandleFunc("GET /v1/documents", a.listDocuments)
	mux.HandleFunc("GET /v1/documents/{id}", a.getDocument)
	mux.HandleFunc("GET /v1/documents/{id}/reviews", a.documentReviews)
	mux.HandleFunc("POST /v1/documents/{id}/decisions", a.submitDecision)
	mux.HandleFunc("GET /v1/documents/{id}/decisions", a.listDecisions)
	mux.HandleFunc("POST /v1/documents/{id}/review", a.reviewDocument)
	mux.HandleFunc("GET /v1/documents/{id}/export", a.exportDocument)
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) { write(w, 200, map[string]string{"status": "alive"}) })
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, r *http.Request) {
		if e := a.Store.Pool.Ping(r.Context()); e != nil {
			write(w, 503, map[string]string{"error": "database unavailable"})
			return
		}
		write(w, 200, map[string]string{"status": "ready"})
	})
	mux.HandleFunc("GET /metrics", a.metrics)
	mux.HandleFunc("POST /v1/jobs", a.submit)
	mux.HandleFunc("GET /v1/jobs", a.list)
	mux.HandleFunc("GET /v1/jobs/{id}", a.get)
	mux.HandleFunc("POST /v1/jobs/{id}/cancel", a.cancel)
	mux.HandleFunc("GET /v1/events", a.events)
	mux.HandleFunc("POST /internal/claim", a.claim)
	mux.HandleFunc("POST /internal/jobs/{id}/heartbeat", a.heartbeat)
	mux.HandleFunc("POST /internal/jobs/{id}/finish", a.finish)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		a.Requests.Add(1)
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-store")
		mux.ServeHTTP(w, r)
	})
}
func write(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if v != nil {
		_ = json.NewEncoder(w).Encode(v)
	}
}
func decode(w http.ResponseWriter, r *http.Request, v any) bool {
	r.Body = http.MaxBytesReader(w, r.Body, 128<<10)
	d := json.NewDecoder(r.Body)
	d.DisallowUnknownFields()
	if e := d.Decode(v); e != nil {
		write(w, 400, map[string]string{"error": "invalid or oversized JSON"})
		return false
	}
	var extra any
	if e := d.Decode(&extra); e != io.EOF {
		write(w, 400, map[string]string{"error": "expected one JSON value"})
		return false
	}
	return true
}
func equal(x, y string) bool { return x != "" && subtle.ConstantTimeCompare([]byte(x), []byte(y)) == 1 }
func (a *API) tenant(w http.ResponseWriter, r *http.Request) (string, bool) {
	token := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
	for id, secret := range a.Tokens {
		if equal(token, secret) {
			return id, true
		}
	}
	write(w, 401, map[string]string{"error": "invalid tenant token"})
	return "", false
}
func (a *API) worker(w http.ResponseWriter, r *http.Request) bool {
	if equal(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "), a.WorkerToken) {
		return true
	}
	write(w, 401, map[string]string{"error": "invalid worker token"})
	return false
}
func (a *API) err(w http.ResponseWriter, e error) {
	status := 500
	msg := "internal failure"
	switch {
	case errors.Is(e, store.ErrConflict):
		status = 409
		msg = e.Error()
	case errors.Is(e, store.ErrStale):
		status = 409
		msg = e.Error()
		a.Stale.Add(1)
	case errors.Is(e, store.ErrCapacity):
		status = 429
		msg = e.Error()
		a.Rejected.Add(1)
		w.Header().Set("Retry-After", "2")
	case errors.Is(e, store.ErrNotFound):
		status = 404
		msg = e.Error()
	default:
		slog.Error("request failed", "error", e)
	}
	write(w, status, map[string]string{"error": msg})
}
func validate(in *store.Input) error {
	if in.Document != nil || in.Decision != nil {
		return errors.New("submit documents through /v1/documents")
	}
	if len(strings.TrimSpace(in.Text)) == 0 || len(in.Text) > 32000 {
		return errors.New("text must contain 1 to 32000 bytes")
	}
	if len(in.Labels) < 2 || len(in.Labels) > 12 {
		return errors.New("provide 2 to 12 labels")
	}
	seen := map[string]bool{}
	for i := range in.Labels {
		l := &in.Labels[i]
		l.Name = strings.TrimSpace(l.Name)
		if len(l.Name) == 0 || len(l.Name) > 80 || seen[l.Name] {
			return errors.New("label names must be distinct and contain 1 to 80 bytes")
		}
		seen[l.Name] = true
		if len(l.Description) > 512 {
			return errors.New("label description exceeds 512 bytes")
		}
		if l.Description == "" {
			l.Description = l.Name
		}
	}
	if in.Model == "" {
		in.Model = "minilm"
	}
	if in.Model != "minilm" && in.Model != "deterministic" {
		return errors.New("model must be minilm or deterministic")
	}
	if in.DeadlineSeconds == 0 {
		in.DeadlineSeconds = 300
	}
	if in.DeadlineSeconds < 1 || in.DeadlineSeconds > 3600 {
		return errors.New("deadline_seconds must be 1 to 3600")
	}
	if in.MaxAttempts == 0 {
		in.MaxAttempts = 3
	}
	if in.MaxAttempts < 1 || in.MaxAttempts > 5 {
		return errors.New("max_attempts must be 1 to 5")
	}
	return nil
}
func (a *API) submit(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	key := r.Header.Get("Idempotency-Key")
	if len(key) < 1 || len(key) > 128 {
		write(w, 400, map[string]string{"error": "Idempotency-Key must contain 1 to 128 bytes"})
		return
	}
	var in store.Input
	if !decode(w, r, &in) {
		return
	}
	if e := validate(&in); e != nil {
		write(w, 400, map[string]string{"error": e.Error()})
		return
	}
	j, reused, e := a.Store.Submit(r.Context(), tenant, key, in)
	if e != nil {
		a.err(w, e)
		return
	}
	status := 202
	if reused {
		status = 200
	}
	w.Header().Set("Location", "/v1/jobs/"+j.ID)
	j.Token = nil
	write(w, status, j)
}
func (a *API) get(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	j, e := a.Store.Get(r.Context(), tenant, r.PathValue("id"))
	if e != nil {
		a.err(w, e)
		return
	}
	j.Token = nil
	write(w, 200, j)
}
func (a *API) list(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	jobs, e := a.Store.List(r.Context(), tenant)
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, jobs)
}
func (a *API) cancel(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	if e := a.Store.Cancel(r.Context(), tenant, r.PathValue("id")); e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, map[string]string{"status": "cancelled or already terminal"})
}
func (a *API) events(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	after := int64(0)
	if raw := r.URL.Query().Get("after"); raw != "" {
		n, e := strconv.ParseInt(raw, 10, 64)
		if e != nil || n < 0 {
			write(w, 400, map[string]string{"error": "after must be a nonnegative integer"})
			return
		}
		after = n
	}
	events, e := a.Store.Events(r.Context(), tenant, after)
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, events)
}
func (a *API) claim(w http.ResponseWriter, r *http.Request) {
	if !a.worker(w, r) {
		return
	}
	var in struct {
		WorkerID string `json:"worker_id"`
		Model    string `json:"model"`
	}
	if !decode(w, r, &in) {
		return
	}
	if len(in.WorkerID) < 1 || len(in.WorkerID) > 128 || (in.Model != "minilm" && in.Model != "deterministic" && in.Model != "invoice-rules-v1" && in.Model != "laya-typed-v1" && in.Model != "decision-fixture") {
		write(w, 400, map[string]string{"error": "invalid worker_id or model"})
		return
	}
	j, e := a.Store.Claim(r.Context(), in.WorkerID, in.Model)
	if errors.Is(e, store.ErrNotFound) {
		w.WriteHeader(204)
		return
	}
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, j)
}
func (a *API) heartbeat(w http.ResponseWriter, r *http.Request) {
	if !a.worker(w, r) {
		return
	}
	var in struct {
		Token string `json:"lease_token"`
	}
	if !decode(w, r, &in) {
		return
	}
	if e := a.Store.Heartbeat(r.Context(), r.PathValue("id"), in.Token); e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, map[string]string{"status": "renewed"})
}
func (a *API) finish(w http.ResponseWriter, r *http.Request) {
	if !a.worker(w, r) {
		return
	}
	var in struct {
		Token  string          `json:"lease_token"`
		Result json.RawMessage `json:"result"`
		Error  string          `json:"error"`
	}
	if !decode(w, r, &in) {
		return
	}
	if len(in.Error) > 1000 || (in.Error == "" && (len(in.Result) == 0 || string(in.Result) == "null")) {
		write(w, 400, map[string]string{"error": "provide a result or an error of at most 1000 bytes"})
		return
	}
	if in.Error != "" && len(in.Result) > 0 {
		write(w, 400, map[string]string{"error": "result and error are mutually exclusive"})
		return
	}
	if in.Error == "" {
		request, e := a.Store.LeaseInput(r.Context(), r.PathValue("id"), in.Token)
		if e != nil {
			a.err(w, e)
			return
		}
		if e := validateJobResult(in.Result, request); e != nil {
			write(w, 400, map[string]string{"error": e.Error()})
			return
		}
	}
	if e := a.Store.Finish(r.Context(), r.PathValue("id"), in.Token, in.Result, in.Error); e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, map[string]string{"status": "recorded"})
}
func (a *API) metrics(w http.ResponseWriter, r *http.Request) {
	if !a.worker(w, r) {
		return
	}
	counts, e := a.Store.Counts(r.Context())
	if e != nil {
		a.err(w, e)
		return
	}
	w.Header().Set("Content-Type", "text/plain; version=0.0.4")
	_, _ = io.WriteString(w, "# TYPE relay_requests_total counter\nrelay_requests_total "+strconv.FormatInt(a.Requests.Load(), 10)+"\n# TYPE relay_stale_commits_total counter\nrelay_stale_commits_total "+strconv.FormatInt(a.Stale.Load(), 10)+"\n# TYPE relay_admission_rejections_total counter\nrelay_admission_rejections_total "+strconv.FormatInt(a.Rejected.Load(), 10)+"\n# TYPE relay_jobs gauge\n")
	for _, state := range []string{"queued", "running", "succeeded", "failed", "cancelled"} {
		_, _ = io.WriteString(w, "relay_jobs{state=\""+state+"\"} "+strconv.Itoa(counts[state])+"\n")
	}
}
