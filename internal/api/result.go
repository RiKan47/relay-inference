package api

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math"

	"github.com/RiKan47/relay-inference/internal/store"
)

const miniLMRevision = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"

type prediction struct {
	Label     string `json:"label"`
	Abstained bool   `json:"abstained"`
	Scores    []struct {
		Label string  `json:"label"`
		Score float64 `json:"score"`
	} `json:"scores"`
	ModelName     string  `json:"model_name"`
	ModelRevision string  `json:"model_revision"`
	Truncated     bool    `json:"input_truncated"`
	LatencyMS     float64 `json:"latency_ms"`
}

func validateResult(raw json.RawMessage, in store.Input) error {
	var fields map[string]json.RawMessage
	if e := json.Unmarshal(raw, &fields); e != nil {
		return e
	}
	for _, key := range []string{"label", "abstained", "scores", "model_name", "model_revision", "input_truncated", "latency_ms"} {
		if len(fields[key]) == 0 || string(fields[key]) == "null" {
			return fmt.Errorf("missing prediction field: %s", key)
		}
	}
	var p prediction
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	if e := d.Decode(&p); e != nil {
		return fmt.Errorf("invalid prediction schema: %w", e)
	}
	revision := "builtin-v1"
	if in.Model == "minilm" {
		revision = miniLMRevision
	}
	if p.ModelName != in.Model || p.ModelRevision != revision {
		return errors.New("prediction model identity does not match the job")
	}
	if len(p.Scores) != len(in.Labels) {
		return errors.New("prediction must score every requested label")
	}
	names := map[string]bool{}
	for _, l := range in.Labels {
		names[l.Name] = true
	}
	seen := map[string]bool{}
	best := -2.0
	chosen := -2.0
	for _, s := range p.Scores {
		if !names[s.Label] || seen[s.Label] || math.IsNaN(s.Score) || math.IsInf(s.Score, 0) || s.Score < -1 || s.Score > 1 {
			return errors.New("invalid label or similarity score")
		}
		seen[s.Label] = true
		best = math.Max(best, s.Score)
		if s.Label == p.Label {
			chosen = s.Score
		}
	}
	if p.Abstained {
		if p.Label != "" {
			return errors.New("abstained prediction must not select a label")
		}
	} else if !names[p.Label] || chosen < best-1e-6 {
		return errors.New("selected label must have the highest similarity")
	}
	if p.LatencyMS < 0 || math.IsNaN(p.LatencyMS) || math.IsInf(p.LatencyMS, 0) {
		return errors.New("invalid inference duration")
	}
	return nil
}
