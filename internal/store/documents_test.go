package store

import (
	"context"
	"encoding/json"
	"errors"
	"sync"
	"testing"
)

func TestDocumentAtomicPublicationAndReviewRace(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	in := Input{Model: "invoice-rules-v1", MaxAttempts: 3, DeadlineSeconds: 300, Document: &DocumentSource{Filename: "invoice.txt", SHA256: "test"}}
	j, reused, e := s.Submit(ctx, "a", "document:one", in)
	if e != nil || reused {
		t.Fatal(e)
	}
	replay, reused, e := s.Submit(ctx, "a", "document:one", in)
	if e != nil || !reused || replay.ID != j.ID {
		t.Fatal("replay", e)
	}
	if _, e = s.Document(ctx, "b", j.ID); !errors.Is(e, ErrNotFound) {
		t.Fatal("tenant leak", e)
	}
	d, e := s.Document(ctx, "a", j.ID)
	if e != nil || d.Status != "processing" {
		t.Fatal("document missing", e)
	}
	if _, e = s.Review(ctx, "a", j.ID, 0, "rejected", nil, "early"); !errors.Is(e, ErrReviewConflict) {
		t.Fatal("early review", e)
	}
	lease, e := s.Claim(ctx, "invoice-worker", in.Model)
	if e != nil {
		t.Fatal(e)
	}
	if e = s.Finish(ctx, j.ID, *lease.Token, json.RawMessage(`{"record":{}}`), ""); e != nil {
		t.Fatal(e)
	}
	d, e = s.Document(ctx, "a", j.ID)
	if e != nil || d.Status != "needs_review" || d.JobState != "succeeded" || len(d.Extraction) == 0 {
		t.Fatal("publication not atomic", e)
	}
	var wg sync.WaitGroup
	out := make(chan error, 12)
	for i := 0; i < 12; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); _, e := s.Review(ctx, "a", j.ID, 0, "rejected", nil, "reviewed"); out <- e }()
	}
	wg.Wait()
	close(out)
	winners := 0
	for e := range out {
		if e == nil {
			winners++
		} else if !errors.Is(e, ErrReviewConflict) {
			t.Fatal(e)
		}
	}
	if winners != 1 {
		t.Fatalf("%d winners", winners)
	}
	var n int
	if e = s.Pool.QueryRow(ctx, "SELECT count(*) FROM document_reviews WHERE job_id=$1", j.ID).Scan(&n); e != nil || n != 1 {
		t.Fatal("review audit", e, n)
	}
	if e = s.Finish(ctx, j.ID, *lease.Token, json.RawMessage(`{}`), ""); !errors.Is(e, ErrStale) {
		t.Fatal("late overwrite", e)
	}
	d, _ = s.Document(ctx, "a", j.ID)
	if d.Status != "rejected" || d.Revision != 1 {
		t.Fatal("review overwritten")
	}
}
