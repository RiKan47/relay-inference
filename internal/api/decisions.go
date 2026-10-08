package api

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"github.com/RiKan47/relay-inference/internal/store"
	"math"
	"net/http"
)

const layaRevision = "7b928d828b7b0e022f929d9bd2e44165aa270148"
const decisionPolicy = "invoice-review-v1"

func (a *API) submitDecision(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	key := r.Header.Get("Idempotency-Key")
	if len(key) < 1 || len(key) > 128 {
		write(w, 400, map[string]string{"error": "provide an Idempotency-Key"})
		return
	}
	var request struct {
		Model string `json:"model"`
	}
	if !decode(w, r, &request) {
		return
	}
	if request.Model == "" {
		request.Model = "laya-typed-v1"
	}
	if request.Model != "laya-typed-v1" && request.Model != "decision-fixture" {
		write(w, 400, map[string]string{"error": "unsupported decision model"})
		return
	}
	d, e := a.Store.Document(r.Context(), tenant, r.PathValue("id"))
	if e != nil {
		a.err(w, e)
		return
	}
	if d.JobState != "succeeded" || len(d.Extraction) == 0 {
		write(w, 409, map[string]string{"error": "decision requires a completed extraction"})
		return
	}
	var extraction invoiceExtraction
	if e = json.Unmarshal(d.Extraction, &extraction); e != nil {
		a.err(w, e)
		return
	}
	// Snapshot the immutable extraction, never a mutable review form or its approval state.
	state, _ := json.Marshal(map[string]any{"source_text": extraction.Text, "proposed_record": extraction.Record, "evidence": extraction.Evidence})
	hash := sha256.Sum256(d.Extraction)
	revision := layaRevision
	if request.Model == "decision-fixture" {
		revision = "fixture-v1"
	}
	in := store.Input{Model: request.Model, MaxAttempts: 3, DeadlineSeconds: 300, Decision: &store.DecisionInput{DocumentID: d.ID, SourceHash: d.SourceHash, ExtractionHash: hex.EncodeToString(hash[:]), PolicyVersion: decisionPolicy, ModelRevision: revision, State: state}}
	j, reused, e := a.Store.Submit(r.Context(), tenant, "decision:"+d.ID+":"+key, in)
	if e != nil {
		a.err(w, e)
		return
	}
	status := 202
	if reused {
		status = 200
	}
	j.Token = nil
	j.Input = nil
	write(w, status, j)
}
func (a *API) listDecisions(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	jobs, e := a.Store.Decisions(r.Context(), tenant, r.PathValue("id"))
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, jobs)
}

type decisionResult struct {
	ModelName       string             `json:"model_name"`
	ModelRevision   string             `json:"model_revision"`
	PolicyVersion   string             `json:"policy_version"`
	SourceHash      string             `json:"source_sha256"`
	ExtractionHash  string             `json:"extraction_sha256"`
	Queue           string             `json:"review_queue"`
	Probabilities   map[string]float64 `json:"queue_probabilities"`
	EvidenceSupport float64            `json:"evidence_support_probability"`
	Truncated       bool               `json:"input_truncated"`
	LatencyMS       float64            `json:"latency_ms"`
	Mode            string             `json:"mode"`
}

func validateDecisionResult(raw json.RawMessage, in store.Input) error {
	var fields map[string]json.RawMessage
	if e := json.Unmarshal(raw, &fields); e != nil {
		return e
	}
	for _, key := range []string{"model_name", "model_revision", "policy_version", "source_sha256", "extraction_sha256", "review_queue", "queue_probabilities", "evidence_support_probability", "input_truncated", "latency_ms", "mode"} {
		if len(fields[key]) == 0 || string(fields[key]) == "null" {
			return errors.New("missing decision result field: " + key)
		}
	}
	var p decisionResult
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if e := decoder.Decode(&p); e != nil {
		return e
	}
	d := in.Decision
	if p.ModelName != in.Model || p.ModelRevision != d.ModelRevision || p.PolicyVersion != d.PolicyVersion || p.SourceHash != d.SourceHash || p.ExtractionHash != d.ExtractionHash || p.Mode != "shadow" {
		return errors.New("decision provenance does not match snapshot")
	}
	if len(p.Probabilities) != 3 {
		return errors.New("decision must score all review queues")
	}
	var rawScores map[string]json.RawMessage
	if e := json.Unmarshal(fields["queue_probabilities"], &rawScores); e != nil {
		return e
	}
	sum, best := 0.0, -1.0
	chosen := -1.0
	for _, queue := range []string{"routine_review", "missing_information", "specialist_review"} {
		v, ok := p.Probabilities[queue]
		if !ok || string(rawScores[queue]) == "null" || !probability(v) {
			return errors.New("invalid review queue probability")
		}
		sum += v
		best = math.Max(best, v)
		if p.Queue == queue {
			chosen = v
		}
	}
	if math.Abs(sum-1) > 1e-5 || chosen < best-1e-6 {
		return errors.New("invalid decision distribution or chosen queue")
	}
	if !probability(p.EvidenceSupport) || p.LatencyMS < 0 || math.IsNaN(p.LatencyMS) || math.IsInf(p.LatencyMS, 0) {
		return errors.New("invalid support probability or latency")
	}
	return nil
}
func probability(v float64) bool { return !math.IsNaN(v) && !math.IsInf(v, 0) && v >= 0 && v <= 1 }
