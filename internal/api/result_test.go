package api

import (
	"encoding/json"
	"github.com/RiKan47/relay-inference/internal/store"
	"testing"
)

func TestRejectInvalidModelOutput(t *testing.T) {
	in := store.Input{Model: "deterministic", Labels: []store.Label{{Name: "billing"}, {Name: "technical"}}}
	good := `{"label":"billing","abstained":false,"scores":[{"label":"billing","score":0.8},{"label":"technical","score":0.2}],"model_name":"deterministic","model_revision":"builtin-v1","input_truncated":false,"latency_ms":10}`
	if e := validateResult(json.RawMessage(good), in); e != nil {
		t.Fatal(e)
	}
	cases := []string{
		`{"label":"invented","scores":[{"label":"billing","score":0.8},{"label":"technical","score":0.2}],"model_name":"deterministic","model_revision":"builtin-v1"}`,
		`{"label":"technical","scores":[{"label":"billing","score":0.8},{"label":"technical","score":0.2}],"model_name":"deterministic","model_revision":"builtin-v1"}`,
		`{"label":"billing","scores":[{"label":"billing","score":0.8},{"label":"billing","score":0.2}],"model_name":"deterministic","model_revision":"builtin-v1"}`,
		`{"label":"billing","scores":[{"label":"billing","score":1.1},{"label":"technical","score":0.2}],"model_name":"deterministic","model_revision":"builtin-v1"}`,
		`{"label":"billing","scores":[{"label":"billing","score":0.8},{"label":"technical","score":0.2}],"model_name":"minilm","model_revision":"builtin-v1"}`,
		`{"label":"billing","abstained":true,"scores":[{"label":"billing","score":0.8},{"label":"technical","score":0.2}],"model_name":"deterministic","model_revision":"builtin-v1"}`,
	}
	for i, c := range cases {
		if e := validateResult(json.RawMessage(c), in); e == nil {
			t.Errorf("case %d accepted", i)
		}
	}
}
func TestInputLimits(t *testing.T) {
	in := store.Input{Text: "invoice", Labels: []store.Label{{Name: "billing"}, {Name: "technical"}}}
	if e := validate(&in); e != nil {
		t.Fatal(e)
	}
	if in.Model != "minilm" || in.MaxAttempts != 3 {
		t.Fatal(in)
	}
	in.Labels[1].Name = "billing"
	if e := validate(&in); e == nil {
		t.Fatal("duplicate label accepted")
	}
}
