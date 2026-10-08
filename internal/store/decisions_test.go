package store

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"testing"
)

func TestDecisionRaceAndReviewIsolation(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	parent, _, e := s.Submit(ctx, "a", "invoice", Input{Model: "invoice-rules-v1", MaxAttempts: 3, DeadlineSeconds: 300, Document: &DocumentSource{Filename: "test.txt", SHA256: "source"}})
	if e != nil {
		t.Fatal(e)
	}
	lease, e := s.Claim(ctx, "extractor", "invoice-rules-v1")
	if e != nil {
		t.Fatal(e)
	}
	original := json.RawMessage(`{"record":{"vendor":"original"}}`)
	if e = s.Finish(ctx, parent.ID, *lease.Token, original, ""); e != nil {
		t.Fatal(e)
	}
	before, _ := s.Document(ctx, "a", parent.ID)
	in := Input{Model: "decision-fixture", MaxAttempts: 1, DeadlineSeconds: 300, Decision: &DecisionInput{DocumentID: parent.ID, SourceHash: "source", State: json.RawMessage(`{"proposed_record":{}}`)}}
	if _, _, e = s.Submit(ctx, "b", "foreign-parent", in); !errors.Is(e, ErrNotFound) {
		t.Fatal("foreign parent association accepted", e)
	}
	var wg sync.WaitGroup
	ids := make(chan string, 16)
	errs := make(chan error, 16)
	for i := 0; i < 16; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			j, _, e := s.Submit(ctx, "a", "decision-key", in)
			if e != nil {
				errs <- e
				return
			}
			ids <- j.ID
		}()
	}
	wg.Wait()
	close(ids)
	close(errs)
	for e := range errs {
		t.Fatal(e)
	}
	id := ""
	for next := range ids {
		if id != "" && next != id {
			t.Fatal("duplicate child")
		}
		id = next
	}
	children, e := s.Decisions(ctx, "a", parent.ID)
	if e != nil || len(children) != 1 || children[0].Input != nil {
		t.Fatal("child association", e, children)
	}
	if _, e = s.Decisions(ctx, "b", parent.ID); !errors.Is(e, ErrNotFound) {
		t.Fatal("tenant leak", e)
	}
	child, e := s.Claim(ctx, "decision-worker", in.Model)
	if e != nil {
		t.Fatal(e)
	}
	review := make(chan error, 1)
	wg.Add(2)
	go func() {
		defer wg.Done()
		_, e := s.Review(ctx, "a", parent.ID, 0, "rejected", nil, "human review")
		review <- e
	}()
	// Collect concurrent failures without sharing mutable error variables.
	publish := make(chan error, 1)
	go func() {
		defer wg.Done()
		publish <- s.Finish(ctx, id, *child.Token, json.RawMessage(`{"mode":"shadow"}`), "")
	}()
	wg.Wait()
	if e = <-publish; e != nil {
		t.Fatal(e)
	}
	if e = <-review; e != nil {
		t.Fatal(e)
	}
	after, e := s.Document(ctx, "a", parent.ID)
	if e != nil || after.Status != "rejected" || after.Revision != 1 || string(after.Extraction) != string(before.Extraction) {
		t.Fatal("decision changed human review/extraction", e, after)
	}
	if e = s.Finish(ctx, id, *child.Token, json.RawMessage(`{}`), ""); !errors.Is(e, ErrStale) {
		t.Fatal("duplicate publication", e)
	}
	// Failed shadow work is independent of the document's completed review.
	failed, _, e := s.Submit(ctx, "a", "failed-decision", in)
	if e != nil {
		t.Fatal(e)
	}
	child, e = s.Claim(ctx, "decision-worker", in.Model)
	if e != nil {
		t.Fatal(e)
	}
	if e = s.Finish(ctx, failed.ID, *child.Token, nil, "model unavailable"); e != nil {
		t.Fatal(e)
	}
	after, _ = s.Document(ctx, "a", parent.ID)
	if after.Status != "rejected" || after.JobState != "succeeded" {
		t.Fatal("shadow failure changed document")
	}
}
