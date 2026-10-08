package api

import (
	"encoding/json"
	"github.com/RiKan47/relay-inference/internal/store"
	"testing"
)

func TestDecisionContract(t *testing.T) {
	in := store.Input{Model: "decision-fixture", Decision: &store.DecisionInput{ModelRevision: "fixture-v1", PolicyVersion: decisionPolicy, SourceHash: "source", ExtractionHash: "extraction"}}
	good := map[string]any{"model_name": in.Model, "model_revision": "fixture-v1", "policy_version": decisionPolicy, "source_sha256": "source", "extraction_sha256": "extraction", "review_queue": "routine_review", "queue_probabilities": map[string]float64{"routine_review": .7, "missing_information": .2, "specialist_review": .1}, "evidence_support_probability": .8, "input_truncated": false, "latency_ms": 1, "mode": "shadow"}
	raw, _ := json.Marshal(good)
	if e := validateJobResult(raw, in); e != nil {
		t.Fatal(e)
	}
	cases := map[string]any{"model_revision": "other", "policy_version": "other", "source_sha256": "other", "extraction_sha256": "other", "mode": "approved", "review_queue": "missing_information", "evidence_support_probability": 1.1, "latency_ms": -1, "input_truncated": nil, "queue_probabilities": map[string]float64{"routine_review": .7, "missing_information": .2, "specialist_review": .2}}
	for key, value := range cases {
		t.Run(key, func(t *testing.T) {
			bad := map[string]any{}
			for k, v := range good {
				bad[k] = v
			}
			bad[key] = value
			raw, _ := json.Marshal(bad)
			if e := validateJobResult(raw, in); e == nil {
				t.Fatal("invalid decision accepted")
			}
		})
	}
	for _, scores := range []map[string]any{
		{"routine_review": 1.0, "missing_information": nil, "specialist_review": 0.0},
		{"routine_review": 1.0, "unexpected": 0.0, "specialist_review": 0.0},
	} {
		good["queue_probabilities"] = scores
		raw, _ := json.Marshal(good)
		if e := validateJobResult(raw, in); e == nil {
			t.Fatal("null or unknown probability accepted")
		}
	}
}
