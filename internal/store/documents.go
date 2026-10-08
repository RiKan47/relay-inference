package store

import (
	"context"
	"encoding/json"
	"errors"
	"github.com/jackc/pgx/v5"
	"time"
)

// Source bytes live in the same transaction as the job: there is no orphan blob window.
type DocumentSource struct {
	Filename  string `json:"filename"`
	MediaType string `json:"media_type"`
	Content   string `json:"content"`
	SHA256    string `json:"sha256"`
}
type InvoiceRecord struct {
	Vendor        string `json:"vendor"`
	InvoiceNumber string `json:"invoice_number"`
	Date          string `json:"date"`
	Currency      string `json:"currency"`
	SubtotalMinor *int64 `json:"subtotal_minor"`
	TaxMinor      *int64 `json:"tax_minor"`
	TotalMinor    *int64 `json:"total_minor"`
}
type Document struct {
	ID             string          `json:"id"`
	Filename       string          `json:"filename"`
	SourceHash     string          `json:"source_sha256"`
	Status         string          `json:"status"`
	JobState       string          `json:"job_state"`
	Extraction     json.RawMessage `json:"extraction,omitempty"`
	ApprovedRecord json.RawMessage `json:"approved_record,omitempty"`
	Revision       int             `json:"revision"`
	CreatedAt      time.Time       `json:"created_at"`
	ReviewedAt     *time.Time      `json:"reviewed_at,omitempty"`
}

const docColumns = "d.job_id,d.filename,d.source_hash,d.status,j.state,d.extraction,d.approved_record,d.revision,d.created_at,d.reviewed_at"

func scanDocument(row pgx.Row) (Document, error) {
	var d Document
	e := row.Scan(&d.ID, &d.Filename, &d.SourceHash, &d.Status, &d.JobState, &d.Extraction, &d.ApprovedRecord, &d.Revision, &d.CreatedAt, &d.ReviewedAt)
	if errors.Is(e, pgx.ErrNoRows) {
		e = ErrNotFound
	}
	return d, e
}
func (s *Store) Document(ctx context.Context, tenant, id string) (Document, error) {
	return scanDocument(s.Pool.QueryRow(ctx, "SELECT "+docColumns+" FROM documents d JOIN jobs j ON j.id=d.job_id WHERE d.tenant_id=$1 AND d.job_id=$2", tenant, id))
}
func (s *Store) Documents(ctx context.Context, tenant string) ([]Document, error) {
	rows, e := s.Pool.Query(ctx, "SELECT "+docColumns+" FROM documents d JOIN jobs j ON j.id=d.job_id WHERE d.tenant_id=$1 ORDER BY d.created_at DESC LIMIT 100", tenant)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	out := []Document{}
	for rows.Next() {
		d, e := scanDocument(rows)
		if e != nil {
			return nil, e
		}
		out = append(out, d)
	}
	return out, rows.Err()
}
func (s *Store) Review(ctx context.Context, tenant, id string, expected int, decision string, record json.RawMessage, note string) (Document, error) {
	tx, e := s.Pool.Begin(ctx)
	if e != nil {
		return Document{}, e
	}
	defer tx.Rollback(ctx)
	var revision int
	var status string
	e = tx.QueryRow(ctx, "SELECT revision,status FROM documents WHERE tenant_id=$1 AND job_id=$2 FOR UPDATE", tenant, id).Scan(&revision, &status)
	if errors.Is(e, pgx.ErrNoRows) {
		return Document{}, ErrNotFound
	}
	if e != nil {
		return Document{}, e
	}
	if revision != expected || status != "needs_review" {
		return Document{}, ErrReviewConflict
	}
	_, e = tx.Exec(ctx, "UPDATE documents SET status=$2,approved_record=$3,revision=revision+1,reviewed_at=clock_timestamp() WHERE job_id=$1", id, decision, record)
	if e != nil {
		return Document{}, e
	}
	_, e = tx.Exec(ctx, "INSERT INTO document_reviews(job_id,revision,decision,record,note) VALUES($1,$2,$3,$4,$5)", id, revision+1, decision, record, note)
	if e != nil {
		return Document{}, e
	}
	if e = tx.Commit(ctx); e != nil {
		return Document{}, e
	}
	return s.Document(ctx, tenant, id)
}

var ErrReviewConflict = errors.New("document changed or is not awaiting review")

type ReviewRecord struct {
	Revision  int             `json:"revision"`
	Decision  string          `json:"decision"`
	Record    json.RawMessage `json:"record,omitempty"`
	Note      string          `json:"note"`
	CreatedAt time.Time       `json:"created_at"`
}

func (s *Store) Reviews(ctx context.Context, tenant, id string) ([]ReviewRecord, error) {
	if _, e := s.Document(ctx, tenant, id); e != nil {
		return nil, e
	}
	rows, e := s.Pool.Query(ctx, "SELECT revision,decision,record,note,created_at FROM document_reviews WHERE job_id=$1 ORDER BY revision", id)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	out := []ReviewRecord{}
	for rows.Next() {
		var item ReviewRecord
		if e = rows.Scan(&item.Revision, &item.Decision, &item.Record, &item.Note, &item.CreatedAt); e != nil {
			return nil, e
		}
		out = append(out, item)
	}
	return out, rows.Err()
}
