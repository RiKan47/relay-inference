package store

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

func testStore(t *testing.T) *Store {
	t.Helper()
	dsn := os.Getenv("TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("set TEST_DATABASE_URL for PostgreSQL integration checks")
	}
	ctx := context.Background()
	admin, e := pgxpool.New(ctx, dsn)
	if e != nil {
		t.Fatal(e)
	}
	schemaName := "test_" + ID()
	if _, e = admin.Exec(ctx, "CREATE SCHEMA "+schemaName); e != nil {
		t.Fatal(e)
	}
	u, e := url.Parse(dsn)
	if e != nil {
		t.Fatal(e)
	}
	q := u.Query()
	q.Set("search_path", schemaName)
	u.RawQuery = q.Encode()
	s, e := New(ctx, u.String())
	if e != nil {
		t.Fatal(e)
	}
	if e = s.Migrate(ctx); e != nil {
		t.Fatal(e)
	}
	if e = s.Tenant(ctx, "a", 200); e != nil {
		t.Fatal(e)
	}
	if e = s.Tenant(ctx, "b", 200); e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { s.Close(); _, _ = admin.Exec(ctx, "DROP SCHEMA "+schemaName+" CASCADE"); admin.Close() })
	return s
}
func input() Input {
	return Input{Text: "refund my invoice", Labels: []Label{{Name: "billing", Description: "payment invoice refund"}, {Name: "technical", Description: "device failure"}}, Model: "deterministic", DeadlineSeconds: 300, MaxAttempts: 3}
}
func submit(t *testing.T, s *Store, key string) Job {
	t.Helper()
	j, _, e := s.Submit(context.Background(), "a", key, input())
	if e != nil {
		t.Fatal(e)
	}
	return j
}
func claim(t *testing.T, s *Store, worker string) Job {
	t.Helper()
	j, e := s.Claim(context.Background(), worker, "deterministic")
	if e != nil {
		t.Fatal(e)
	}
	return j
}
func TestIdempotencyRaceAndConflict(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	ids := make(chan string, 32)
	errs := make(chan error, 32)
	var wg sync.WaitGroup
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			j, _, e := s.Submit(ctx, "a", "same-key", input())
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
		t.Error(e)
	}
	first := ""
	for id := range ids {
		if first == "" {
			first = id
		}
		if id != first {
			t.Fatal("duplicate durable jobs")
		}
	}
	in := input()
	in.Text = "different"
	if _, _, e := s.Submit(ctx, "a", "same-key", in); !errors.Is(e, ErrConflict) {
		t.Fatalf("got %v", e)
	}
	if _, _, e := s.Submit(ctx, "b", "same-key", in); e != nil {
		t.Fatal(e)
	}
	var n int
	_ = s.Pool.QueryRow(ctx, "SELECT count(*) FROM events").Scan(&n)
	if n != 2 {
		t.Fatalf("expected two submission events; got %d", n)
	}
}
func TestConcurrentClaimsAreDisjoint(t *testing.T) {
	s := testStore(t)
	for i := 0; i < 32; i++ {
		submit(t, s, fmt.Sprint(i))
	}
	seen := sync.Map{}
	var wg sync.WaitGroup
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			j, e := s.Claim(context.Background(), fmt.Sprintf("worker-%d", i), "deterministic")
			if e != nil {
				t.Error(e)
				return
			}
			if _, dup := seen.LoadOrStore(j.ID, true); dup {
				t.Error("job claimed twice")
			}
		}(i)
	}
	wg.Wait()
	var n int
	_ = s.Pool.QueryRow(context.Background(), "SELECT count(*) FROM attempts").Scan(&n)
	if n != 32 {
		t.Fatalf("attempts=%d", n)
	}
}
func TestExpiredLeaseCannotPublishAndTakeoverFencesOldWorker(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	submit(t, s, "one")
	old := claim(t, s, "old")
	_, e := s.Pool.Exec(ctx, "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=$1", old.ID)
	if e != nil {
		t.Fatal(e)
	}
	if e = s.Finish(ctx, old.ID, *old.Token, json.RawMessage(`{"label":"billing"}`), ""); !errors.Is(e, ErrStale) {
		t.Fatalf("expired publication: %v", e)
	}
	if e = s.Heartbeat(ctx, old.ID, *old.Token); !errors.Is(e, ErrStale) {
		t.Fatalf("expired renewal: %v", e)
	}
	if e = s.Sweep(ctx); e != nil {
		t.Fatal(e)
	}
	fresh := claim(t, s, "new")
	if fresh.Attempt != 2 || *fresh.Token == *old.Token {
		t.Fatal("generation not advanced")
	}
	if e = s.Finish(ctx, old.ID, *old.Token, json.RawMessage(`{"label":"old"}`), ""); !errors.Is(e, ErrStale) {
		t.Fatal(e)
	}
	if e = s.Finish(ctx, fresh.ID, *fresh.Token, json.RawMessage(`{"label":"billing"}`), ""); e != nil {
		t.Fatal(e)
	}
	got, e := s.Get(ctx, "a", old.ID)
	if e != nil || got.State != "succeeded" {
		t.Fatalf("%+v %v", got, e)
	}
	events, e := s.Events(ctx, "a", 0)
	if e != nil {
		t.Fatal(e)
	}
	states := []string{}
	for _, ev := range events {
		states = append(states, ev.State)
	}
	if fmt.Sprint(states) != "[queued running queued running succeeded]" {
		t.Fatalf("events=%v", states)
	}
}
func TestTenantAdmissionIsBoundedUnderContention(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	if e := s.Tenant(ctx, "a", 3); e != nil {
		t.Fatal(e)
	}
	var admitted int
	var mu sync.Mutex
	var wg sync.WaitGroup
	for i := 0; i < 24; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			_, _, e := s.Submit(ctx, "a", fmt.Sprint(i), input())
			if e == nil {
				mu.Lock()
				admitted++
				mu.Unlock()
			} else if !errors.Is(e, ErrCapacity) {
				t.Error(e)
			}
		}(i)
	}
	wg.Wait()
	if admitted != 3 {
		t.Fatalf("admitted=%d", admitted)
	}
}
func TestWorkerCapacityAndTenantIsolation(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	j := submit(t, s, "one")
	if _, e := s.Get(ctx, "b", j.ID); !errors.Is(e, ErrNotFound) {
		t.Fatal(e)
	}
	s.WorkerCapacity = 1
	claim(t, s, "same")
	submit(t, s, "two")
	if _, e := s.Claim(ctx, "same", "deterministic"); !errors.Is(e, ErrCapacity) {
		t.Fatal(e)
	}
	if _, e := s.Claim(ctx, "other", "deterministic"); e != nil {
		t.Fatal(e)
	}
}
func TestCancelFencesPublicationAndReleasesAdmission(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	_ = s.Tenant(ctx, "a", 1)
	submit(t, s, "one")
	j := claim(t, s, "worker")
	if e := s.Cancel(ctx, "a", j.ID); e != nil {
		t.Fatal(e)
	}
	if e := s.Finish(ctx, j.ID, *j.Token, json.RawMessage(`{"ok":true}`), ""); !errors.Is(e, ErrStale) {
		t.Fatal(e)
	}
	submit(t, s, "two")
}
func TestRetryExhaustionAndDeadline(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	in := input()
	in.MaxAttempts = 1
	j, _, e := s.Submit(ctx, "a", "one", in)
	if e != nil {
		t.Fatal(e)
	}
	j = claim(t, s, "w")
	if e = s.Finish(ctx, j.ID, *j.Token, nil, "model failure"); e != nil {
		t.Fatal(e)
	}
	got, _ := s.Get(ctx, "a", j.ID)
	if got.State != "failed" {
		t.Fatal(got.State)
	}
	expired := submit(t, s, "deadline")
	_, e = s.Pool.Exec(ctx, "UPDATE jobs SET deadline=clock_timestamp()-interval '1 second' WHERE id=$1", expired.ID)
	if e != nil {
		t.Fatal(e)
	}
	if e = s.Sweep(ctx); e != nil {
		t.Fatal(e)
	}
	got, _ = s.Get(ctx, "a", expired.ID)
	if got.State != "failed" {
		t.Fatal(got.State)
	}
}
func TestRetryWaitAndHeartbeat(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	submit(t, s, "one")
	j := claim(t, s, "w")
	if e := s.Heartbeat(ctx, j.ID, *j.Token); e != nil {
		t.Fatal(e)
	}
	if e := s.Finish(ctx, j.ID, *j.Token, nil, "temporary"); e != nil {
		t.Fatal(e)
	}
	if _, e := s.Claim(ctx, "w", "deterministic"); !errors.Is(e, ErrNotFound) {
		t.Fatal(e)
	}
	_, e := s.Pool.Exec(ctx, "UPDATE jobs SET available_at=clock_timestamp()-interval '1 second' WHERE id=$1", j.ID)
	if e != nil {
		t.Fatal(e)
	}
	j = claim(t, s, "w")
	if j.Attempt != 2 {
		t.Fatal(j.Attempt)
	}
}
func TestClaimRespectsCapabilities(t *testing.T) {
	s := testStore(t)
	submit(t, s, "one")
	if _, e := s.Claim(context.Background(), "w", "minilm"); !errors.Is(e, ErrNotFound) {
		t.Fatal(e)
	}
}
func TestLeaseUsesDatabaseClockAndDeadline(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	s.Lease = time.Minute
	in := input()
	in.DeadlineSeconds = 5
	_, _, e := s.Submit(ctx, "a", "one", in)
	if e != nil {
		t.Fatal(e)
	}
	j := claim(t, s, "w")
	if j.LeaseUntil.After(j.Deadline) {
		t.Fatal("lease exceeds deadline")
	}
}

func TestCancelVersusFinishHasOneTerminalWinner(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	submit(t, s, "race")
	j := claim(t, s, "w")
	start := make(chan struct{})
	done := make(chan error, 2)
	go func() { <-start; done <- s.Cancel(ctx, "a", j.ID) }()
	go func() { <-start; done <- s.Finish(ctx, j.ID, *j.Token, json.RawMessage(`{"label":"billing"}`), "") }()
	close(start)
	for i := 0; i < 2; i++ {
		if e := <-done; e != nil && !errors.Is(e, ErrStale) {
			t.Fatal(e)
		}
	}
	final, e := s.Get(ctx, "a", j.ID)
	if e != nil {
		t.Fatal(e)
	}
	if final.State != "cancelled" && final.State != "succeeded" {
		t.Fatal(final.State)
	}
	events, e := s.Events(ctx, "a", 0)
	if e != nil {
		t.Fatal(e)
	}
	terminal := 0
	for _, x := range events {
		if x.State == "cancelled" || x.State == "succeeded" {
			terminal++
		}
	}
	if terminal != 1 {
		t.Fatalf("terminal events=%d", terminal)
	}
	var unfinished int
	_ = s.Pool.QueryRow(ctx, "SELECT count(*) FROM attempts WHERE finished_at IS NULL").Scan(&unfinished)
	if unfinished != 0 {
		t.Fatal("attempt left unfinished")
	}
}

func TestConcurrentEventCommitOrderDoesNotSkipCursor(t *testing.T) {
	s := testStore(t)
	ctx := context.Background()
	one := submit(t, s, "one")
	two := submit(t, s, "two")
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		t.Fatal(e)
	}
	defer tx.Rollback(ctx)
	if _, e = tx.Exec(ctx, "UPDATE jobs SET state='cancelled' WHERE id=$1", one.ID); e != nil {
		t.Fatal(e)
	}
	done := make(chan error, 1)
	go func() { done <- s.Cancel(ctx, "a", two.ID) }()
	select {
	case e := <-done:
		t.Fatalf("later event committed before earlier writer: %v", e)
	case <-time.After(50 * time.Millisecond):
	}
	visible, e := s.Events(ctx, "a", 0)
	if e != nil {
		t.Fatal(e)
	}
	if len(visible) != 2 {
		t.Fatalf("uncommitted event visible: %v", visible)
	}
	cursor := visible[len(visible)-1].ID
	if e = tx.Commit(ctx); e != nil {
		t.Fatal(e)
	}
	if e = <-done; e != nil {
		t.Fatal(e)
	}
	after, e := s.Events(ctx, "a", cursor)
	if e != nil {
		t.Fatal(e)
	}
	if len(after) != 2 || after[0].JobID != one.ID || after[1].JobID != two.ID {
		t.Fatalf("cursor lost/ reordered transition: %+v", after)
	}
}
