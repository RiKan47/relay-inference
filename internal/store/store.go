package store

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

//go:embed schema.sql
var schema string
var ErrConflict = errors.New("idempotency key has different input")
var ErrCapacity = errors.New("tenant unfinished-job capacity reached")
var ErrStale = errors.New("lease is expired, invalid, or superseded")
var ErrNotFound = errors.New("job not found")

type Label struct {
	Name        string `json:"name"`
	Description string `json:"description"`
}
type Input struct {
	Decision        *DecisionInput  `json:"decision,omitempty"`
	Document        *DocumentSource `json:"document,omitempty"`
	Text            string          `json:"text"`
	Labels          []Label         `json:"labels"`
	Model           string          `json:"model"`
	DeadlineSeconds int             `json:"deadline_seconds"`
	MaxAttempts     int             `json:"max_attempts"`
}
type Job struct {
	ID         string          `json:"id"`
	TenantID   string          `json:"tenant_id"`
	State      string          `json:"state"`
	Model      string          `json:"model"`
	Input      json.RawMessage `json:"input"`
	Attempt    int             `json:"attempt"`
	WorkerID   *string         `json:"worker_id,omitempty"`
	Token      *string         `json:"lease_token,omitempty"`
	LeaseUntil *time.Time      `json:"lease_until,omitempty"`
	Deadline   time.Time       `json:"deadline"`
	CreatedAt  time.Time       `json:"created_at"`
	Result     json.RawMessage `json:"result,omitempty"`
	LastError  *string         `json:"last_error,omitempty"`
}
type Event struct {
	ID         int64     `json:"id"`
	JobID      string    `json:"job_id"`
	State      string    `json:"state"`
	Generation int       `json:"generation"`
	CreatedAt  time.Time `json:"created_at"`
}
type Store struct {
	Pool           *pgxpool.Pool
	Lease          time.Duration
	WorkerCapacity int
}

func New(ctx context.Context, url string) (*Store, error) {
	cfg, err := pgxpool.ParseConfig(url)
	if err != nil {
		return nil, err
	}
	cfg.MaxConns = 16
	p, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, err
	}
	if err = p.Ping(ctx); err != nil {
		p.Close()
		return nil, err
	}
	return &Store{Pool: p, Lease: 30 * time.Second, WorkerCapacity: 4}, nil
}
func (s *Store) Migrate(ctx context.Context) error {
	tx, err := s.Pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	// Serialize concurrent API startup migrations.
	if _, err = tx.Exec(ctx, "SELECT pg_advisory_xact_lock(917420)"); err != nil {
		return err
	}
	if _, err = tx.Exec(ctx, schema); err != nil {
		return err
	}
	return tx.Commit(ctx)
}
func (s *Store) Tenant(ctx context.Context, id string, capacity int) error {
	_, e := s.Pool.Exec(ctx, "INSERT INTO tenants(id,capacity) VALUES($1,$2) ON CONFLICT(id) DO UPDATE SET capacity=excluded.capacity", id, capacity)
	return e
}
func ID() string {
	b := make([]byte, 16)
	if _, e := rand.Read(b); e != nil {
		panic(e)
	}
	return hex.EncodeToString(b)
}

const columns = "id,tenant_id,state,model,input,attempt,worker_id,lease_token,lease_until,deadline,created_at,result,last_error"

func scan(row pgx.Row) (Job, error) {
	var j Job
	e := row.Scan(&j.ID, &j.TenantID, &j.State, &j.Model, &j.Input, &j.Attempt, &j.WorkerID, &j.Token, &j.LeaseUntil, &j.Deadline, &j.CreatedAt, &j.Result, &j.LastError)
	if errors.Is(e, pgx.ErrNoRows) {
		e = ErrNotFound
	}
	return j, e
}
func (s *Store) Submit(ctx context.Context, tenant, key string, in Input) (Job, bool, error) {
	raw, e := json.Marshal(in)
	if e != nil {
		return Job{}, false, e
	}
	h := sha256.Sum256(raw)
	hash := hex.EncodeToString(h[:])
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		return Job{}, false, e
	}
	defer tx.Rollback(ctx)
	var capacity int
	if e = tx.QueryRow(ctx, "SELECT capacity FROM tenants WHERE id=$1 FOR UPDATE", tenant).Scan(&capacity); e != nil {
		return Job{}, false, e
	}
	var oldHash, id string
	e = tx.QueryRow(ctx, "SELECT id,request_hash FROM jobs WHERE tenant_id=$1 AND idempotency_key=$2", tenant, key).Scan(&id, &oldHash)
	if e == nil {
		if hash != oldHash {
			return Job{}, false, ErrConflict
		}
		j, e := scan(tx.QueryRow(ctx, "SELECT "+columns+" FROM jobs WHERE id=$1", id))
		return j, true, e
	}
	if !errors.Is(e, pgx.ErrNoRows) {
		return Job{}, false, e
	}
	var n int
	if e = tx.QueryRow(ctx, "SELECT count(*) FROM jobs WHERE tenant_id=$1 AND state IN ('queued','running')", tenant).Scan(&n); e != nil {
		return Job{}, false, e
	}
	if n >= capacity {
		return Job{}, false, ErrCapacity
	}
	j, e := scan(tx.QueryRow(ctx, "INSERT INTO jobs(id,tenant_id,idempotency_key,request_hash,input,model,max_attempts,deadline) VALUES($1,$2,$3,$4,$5,$6,$7,clock_timestamp()+$8*interval '1 second') RETURNING "+columns, ID(), tenant, key, hash, raw, in.Model, in.MaxAttempts, in.DeadlineSeconds))
	if e != nil {
		return Job{}, false, e
	}
	if in.Document != nil {
		_, e = tx.Exec(ctx, "INSERT INTO documents(job_id,tenant_id,filename,source_hash) VALUES($1,$2,$3,$4)", j.ID, tenant, in.Document.Filename, in.Document.SHA256)
		if e != nil {
			return Job{}, false, e
		}
	}
	if in.Decision != nil {
		tag, err := tx.Exec(ctx, "INSERT INTO document_decisions(document_id,job_id,tenant_id) SELECT job_id,$2,tenant_id FROM documents WHERE job_id=$1 AND tenant_id=$3", in.Decision.DocumentID, j.ID, tenant)
		e = err
		if e != nil {
			return Job{}, false, e
		}
		if tag.RowsAffected() != 1 {
			return Job{}, false, ErrNotFound
		}
	}
	e = tx.Commit(ctx)
	return j, false, e
}
func (s *Store) Get(ctx context.Context, tenant, id string) (Job, error) {
	return scan(s.Pool.QueryRow(ctx, "SELECT "+columns+" FROM jobs WHERE tenant_id=$1 AND id=$2", tenant, id))
}
func (s *Store) List(ctx context.Context, tenant string) ([]Job, error) {
	rows, e := s.Pool.Query(ctx, "SELECT "+columns+" FROM jobs WHERE tenant_id=$1 ORDER BY created_at DESC LIMIT 100", tenant)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	out := []Job{}
	for rows.Next() {
		j, e := scan(rows)
		if e != nil {
			return nil, e
		}
		j.Token = nil
		out = append(out, j)
	}
	return out, rows.Err()
}
func (s *Store) Claim(ctx context.Context, worker, model string) (Job, error) {
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		return Job{}, e
	}
	defer tx.Rollback(ctx)
	if _, e = tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,42))", worker); e != nil {
		return Job{}, e
	}
	var n int
	if e = tx.QueryRow(ctx, "SELECT count(*) FROM jobs WHERE worker_id=$1 AND state='running' AND lease_until>clock_timestamp()", worker).Scan(&n); e != nil {
		return Job{}, e
	}
	if n >= s.WorkerCapacity {
		return Job{}, ErrCapacity
	}
	var id string
	e = tx.QueryRow(ctx, "SELECT id FROM jobs WHERE state='queued' AND model=$1 AND available_at<=clock_timestamp() AND deadline>clock_timestamp() AND attempt<max_attempts ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED", model).Scan(&id)
	if errors.Is(e, pgx.ErrNoRows) {
		return Job{}, ErrNotFound
	}
	if e != nil {
		return Job{}, e
	}
	j, e := scan(tx.QueryRow(ctx, "UPDATE jobs SET state='running',attempt=attempt+1,worker_id=$2,lease_token=$3,lease_until=LEAST(deadline,clock_timestamp()+$4*interval '1 second'),updated_at=clock_timestamp() WHERE id=$1 RETURNING "+columns, id, worker, ID(), s.Lease.Seconds()))
	if e != nil {
		return Job{}, e
	}
	if _, e = tx.Exec(ctx, "INSERT INTO attempts(job_id,generation,worker_id,token) VALUES($1,$2,$3,$4)", j.ID, j.Attempt, worker, *j.Token); e != nil {
		return Job{}, e
	}
	e = tx.Commit(ctx)
	return j, e
}
func (s *Store) Heartbeat(ctx context.Context, id, token string) error {
	tag, e := s.Pool.Exec(ctx, "UPDATE jobs SET lease_until=LEAST(deadline,clock_timestamp()+$3*interval '1 second'),updated_at=clock_timestamp() WHERE id=$1 AND lease_token=$2 AND state='running' AND lease_until>clock_timestamp() AND deadline>clock_timestamp()", id, token, s.Lease.Seconds())
	if e != nil {
		return e
	}
	if tag.RowsAffected() != 1 {
		return ErrStale
	}
	return nil
}
func (s *Store) Finish(ctx context.Context, id, token string, result json.RawMessage, failure string) error {
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		return e
	}
	defer tx.Rollback(ctx)
	var attempt, max int
	e = tx.QueryRow(ctx, "SELECT attempt,max_attempts FROM jobs WHERE id=$1 AND lease_token=$2 AND state='running' AND lease_until>clock_timestamp() AND deadline>clock_timestamp() FOR UPDATE", id, token).Scan(&attempt, &max)
	if errors.Is(e, pgx.ErrNoRows) {
		return ErrStale
	}
	if e != nil {
		return e
	}
	state := "succeeded"
	var stored any = result
	var message any = nil
	delay := 0
	if failure != "" {
		state = "queued"
		if attempt >= max {
			state = "failed"
		}
		stored = nil
		message = failure
		delay = 1 << min(attempt, 6)
	}
	tag, e := tx.Exec(ctx, "UPDATE jobs SET state=$2,result=$3,last_error=$4,lease_token=NULL,lease_until=NULL,available_at=clock_timestamp()+$5*interval '1 second',updated_at=clock_timestamp() WHERE id=$1 AND lease_until>clock_timestamp() AND deadline>clock_timestamp()", id, state, stored, message, delay)
	if e != nil {
		return e
	}
	if tag.RowsAffected() != 1 {
		return ErrStale
	}
	if failure == "" {
		if _, e = tx.Exec(ctx, "UPDATE documents SET extraction=$2,status='needs_review' WHERE job_id=$1", id, result); e != nil {
			return e
		}
	}
	if _, e = tx.Exec(ctx, "UPDATE attempts SET finished_at=clock_timestamp(),outcome=$3 WHERE job_id=$1 AND generation=$2", id, attempt, state); e != nil {
		return e
	}
	return tx.Commit(ctx)
}
func (s *Store) Cancel(ctx context.Context, tenant, id string) error {
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		return e
	}
	defer tx.Rollback(ctx)
	var generation int
	e = tx.QueryRow(ctx, "UPDATE jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,updated_at=clock_timestamp() WHERE tenant_id=$1 AND id=$2 AND state IN ('queued','running') RETURNING attempt", tenant, id).Scan(&generation)
	if errors.Is(e, pgx.ErrNoRows) {
		_, e = s.Get(ctx, tenant, id)
		return e
	}
	if e != nil {
		return e
	}
	if _, e = tx.Exec(ctx, "UPDATE attempts SET finished_at=clock_timestamp(),outcome='cancelled' WHERE job_id=$1 AND generation=$2 AND finished_at IS NULL", id, generation); e != nil {
		return e
	}
	return tx.Commit(ctx)
}
func (s *Store) Sweep(ctx context.Context) error {
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		return e
	}
	defer tx.Rollback(ctx)
	rows, e := tx.Query(ctx, "SELECT id,attempt,max_attempts,deadline<=clock_timestamp() FROM jobs WHERE (state='running' AND lease_until<=clock_timestamp()) OR (state IN ('running','queued') AND deadline<=clock_timestamp()) ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED")
	if e != nil {
		return e
	}
	type expired struct {
		id           string
		attempt, max int
		deadline     bool
	}
	items := []expired{}
	for rows.Next() {
		var x expired
		if e = rows.Scan(&x.id, &x.attempt, &x.max, &x.deadline); e != nil {
			rows.Close()
			return e
		}
		items = append(items, x)
	}
	rows.Close()
	if e = rows.Err(); e != nil {
		return e
	}
	for _, x := range items {
		state := "queued"
		reason := "worker lease expired"
		if x.deadline {
			state = "failed"
			reason = "job deadline exceeded"
		} else if x.attempt >= x.max {
			state = "failed"
			reason = "attempt limit exhausted"
		}
		if _, e = tx.Exec(ctx, "UPDATE jobs SET state=$2,lease_token=NULL,lease_until=NULL,last_error=$3,available_at=clock_timestamp(),updated_at=clock_timestamp() WHERE id=$1", x.id, state, reason); e != nil {
			return e
		}
		if _, e = tx.Exec(ctx, "UPDATE attempts SET finished_at=clock_timestamp(),outcome=$3 WHERE job_id=$1 AND generation=$2 AND finished_at IS NULL", x.id, x.attempt, reason); e != nil {
			return e
		}
	}
	return tx.Commit(ctx)
}
func (s *Store) Events(ctx context.Context, tenant string, after int64) ([]Event, error) {
	rows, e := s.Pool.Query(ctx, "SELECT id,job_id,state,generation,created_at FROM events WHERE tenant_id=$1 AND id>$2 ORDER BY id LIMIT 100", tenant, after)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	out := []Event{}
	for rows.Next() {
		var x Event
		if e = rows.Scan(&x.ID, &x.JobID, &x.State, &x.Generation, &x.CreatedAt); e != nil {
			return nil, e
		}
		out = append(out, x)
	}
	return out, rows.Err()
}
func (s *Store) Counts(ctx context.Context) (map[string]int, error) {
	rows, e := s.Pool.Query(ctx, "SELECT state,count(*) FROM jobs GROUP BY state")
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	out := map[string]int{}
	for rows.Next() {
		var k string
		var n int
		if e = rows.Scan(&k, &n); e != nil {
			return nil, e
		}
		out[k] = n
	}
	return out, rows.Err()
}
func (s *Store) Close()      { s.Pool.Close() }
func (j Job) String() string { return fmt.Sprintf("%s/%s attempt=%d", j.ID, j.State, j.Attempt) }

// LeaseInput is worker-only. A second fence check still occurs at publication.
func (s *Store) LeaseInput(ctx context.Context, id, token string) (Input, error) {
	var raw []byte
	e := s.Pool.QueryRow(ctx, "SELECT input FROM jobs WHERE id=$1 AND lease_token=$2 AND state='running' AND lease_until>clock_timestamp() AND deadline>clock_timestamp()", id, token).Scan(&raw)
	if errors.Is(e, pgx.ErrNoRows) {
		return Input{}, ErrStale
	}
	if e != nil {
		return Input{}, e
	}
	var in Input
	e = json.Unmarshal(raw, &in)
	return in, e
}
