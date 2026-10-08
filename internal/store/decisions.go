package store

import (
	"context"
	"encoding/json"
)

type DecisionInput struct {
	DocumentID     string          `json:"document_id"`
	SourceHash     string          `json:"source_sha256"`
	ExtractionHash string          `json:"extraction_sha256"`
	PolicyVersion  string          `json:"policy_version"`
	ModelRevision  string          `json:"model_revision"`
	State          json.RawMessage `json:"state"`
}

func (s *Store) Decisions(ctx context.Context, tenant, id string) ([]Job, error) {
	if _, e := s.Document(ctx, tenant, id); e != nil {
		return nil, e
	}
	rows, e := s.Pool.Query(ctx, "SELECT "+columns+" FROM jobs WHERE tenant_id=$1 AND id IN (SELECT job_id FROM document_decisions WHERE document_id=$2 AND tenant_id=$1) ORDER BY created_at DESC LIMIT 100", tenant, id)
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
		j.Input = nil
		out = append(out, j)
	}
	return out, rows.Err()
}
