package api

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/csv"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"path"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/RiKan47/relay-inference/internal/store"
)

const documentLimit = 1 << 20

func (a *API) submitDocument(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	key := r.Header.Get("Idempotency-Key")
	if len(key) < 1 || len(key) > 128 {
		write(w, 400, map[string]string{"error": "provide an Idempotency-Key of 1 to 128 bytes"})
		return
	}
	var source struct {
		Filename  string `json:"filename"`
		MediaType string `json:"media_type"`
		Content   string `json:"content_base64"`
	}
	r.Body = http.MaxBytesReader(w, r.Body, 1500000)
	decoder := json.NewDecoder(r.Body)
	decoder.DisallowUnknownFields()
	if decoder.Decode(&source) != nil {
		write(w, 400, map[string]string{"error": "invalid or oversized document JSON"})
		return
	}
	var extra any
	if decoder.Decode(&extra) != io.EOF {
		write(w, 400, map[string]string{"error": "expected one JSON value"})
		return
	}
	raw, e := base64.StdEncoding.Strict().DecodeString(source.Content)
	if e != nil || len(raw) == 0 || len(raw) > documentLimit {
		write(w, 400, map[string]string{"error": "document must contain 1 byte to 1 MiB of base64-encoded content"})
		return
	}
	if source.Filename == "" || len(source.Filename) > 128 || path.Base(source.Filename) != source.Filename || strings.ContainsAny(source.Filename, "\\\r\n\x00") {
		write(w, 400, map[string]string{"error": "provide a filename without paths"})
		return
	}
	switch source.MediaType {
	case "text/plain":
		if !utf8.Valid(raw) || len(raw) > 32000 || bytes.ContainsRune(raw, 0) {
			write(w, 400, map[string]string{"error": "text must be UTF-8 and at most 32000 bytes"})
			return
		}
	case "application/pdf":
		if !bytes.HasPrefix(raw, []byte("%PDF-")) {
			write(w, 400, map[string]string{"error": "missing PDF signature"})
			return
		}
	default:
		write(w, 400, map[string]string{"error": "supported media types: text/plain, application/pdf"})
		return
	}
	hash := sha256.Sum256(raw)
	in := store.Input{Model: "invoice-rules-v1", DeadlineSeconds: 300, MaxAttempts: 3, Document: &store.DocumentSource{Filename: source.Filename, MediaType: source.MediaType, Content: base64.StdEncoding.EncodeToString(raw), SHA256: hex.EncodeToString(hash[:])}}
	j, reused, e := a.Store.Submit(r.Context(), tenant, "document:"+key, in)
	if e != nil {
		a.err(w, e)
		return
	}
	d, e := a.Store.Document(r.Context(), tenant, j.ID)
	if e != nil {
		a.err(w, e)
		return
	}
	status := 202
	if reused {
		status = 200
	}
	w.Header().Set("Location", "/v1/documents/"+j.ID)
	write(w, status, documentView(d))
}
func (a *API) listDocuments(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	d, e := a.Store.Documents(r.Context(), tenant)
	if e != nil {
		a.err(w, e)
		return
	}
	views := []documentResponse{}
	for _, item := range d {
		views = append(views, documentView(item))
	}
	write(w, 200, views)
}
func (a *API) getDocument(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	d, e := a.Store.Document(r.Context(), tenant, r.PathValue("id"))
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, documentView(d))
}
func (a *API) reviewDocument(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	var in struct {
		Revision int                  `json:"revision"`
		Decision string               `json:"decision"`
		Record   *store.InvoiceRecord `json:"record"`
		Note     string               `json:"note"`
	}
	if !decode(w, r, &in) {
		return
	}
	if in.Revision < 0 || len(in.Note) > 1000 || (in.Decision != "approved" && in.Decision != "rejected") {
		write(w, 400, map[string]string{"error": "invalid review decision, revision, or note"})
		return
	}
	var raw json.RawMessage
	if in.Decision == "approved" {
		if in.Record == nil {
			write(w, 400, map[string]string{"error": "approval requires a complete record"})
			return
		}
		issues := invoiceIssues(*in.Record)
		if len(issues) > 0 {
			write(w, 400, map[string]any{"error": "record failed validation", "issues": issues})
			return
		}
		raw, _ = json.Marshal(in.Record)
	} else if in.Record != nil {
		write(w, 400, map[string]string{"error": "rejection must not include a record"})
		return
	}
	d, e := a.Store.Review(r.Context(), tenant, r.PathValue("id"), in.Revision, in.Decision, raw, in.Note)
	if errors.Is(e, store.ErrReviewConflict) {
		write(w, 409, map[string]string{"error": e.Error()})
		return
	}
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, documentView(d))
}

// Currency amounts use integer minor units. This release supports only 2-decimal currencies.
func invoiceIssues(r store.InvoiceRecord) []string {
	issues := []string{}
	for _, f := range []struct {
		name, value string
		max         int
	}{{"vendor", r.Vendor, 200}, {"invoice_number", r.InvoiceNumber, 100}} {
		if strings.TrimSpace(f.value) == "" || len(f.value) > f.max || strings.IndexFunc(f.value, unicode.IsControl) >= 0 {
			issues = append(issues, "invalid_"+f.name)
		}
	}
	if _, e := time.Parse("2006-01-02", r.Date); e != nil {
		issues = append(issues, "invalid_date")
	}
	if r.Currency != "USD" && r.Currency != "EUR" && r.Currency != "GBP" {
		issues = append(issues, "unsupported_currency")
	}
	amounts := []*int64{r.SubtotalMinor, r.TaxMinor, r.TotalMinor}
	valid := true
	for i, v := range amounts {
		if v == nil || *v < 0 || *v > 1000000000000 {
			valid = false
			issues = append(issues, "invalid_"+[]string{"subtotal", "tax", "total"}[i])
		}
	}
	if valid && *r.SubtotalMinor+*r.TaxMinor != *r.TotalMinor {
		issues = append(issues, "total_mismatch")
	}
	return issues
}

type invoiceExtraction struct {
	Record        store.InvoiceRecord `json:"record"`
	Evidence      map[string]string   `json:"evidence"`
	Text          string              `json:"text"`
	ParserIssues  []string            `json:"parser_issues"`
	SourceHash    string              `json:"source_sha256"`
	ModelName     string              `json:"model_name"`
	ModelRevision string              `json:"model_revision"`
	LatencyMS     float64             `json:"latency_ms"`
}

func validateJobResult(raw json.RawMessage, in store.Input) error {
	if in.Decision != nil {
		return validateDecisionResult(raw, in)
	}
	if in.Document == nil {
		return validateResult(raw, in)
	}
	var p invoiceExtraction
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields()
	if e := decoder.Decode(&p); e != nil {
		return fmt.Errorf("invalid invoice result: %w", e)
	}
	if p.ModelName != in.Model || p.ModelRevision != "rules-v1" || p.SourceHash != in.Document.SHA256 || len(p.Text) > 32000 || !utf8.ValidString(p.Text) || p.LatencyMS < 0 || math.IsNaN(p.LatencyMS) || math.IsInf(p.LatencyMS, 0) {
		return errors.New("invalid invoice provenance or duration")
	}
	if in.Document.MediaType == "text/plain" {
		source, e := base64.StdEncoding.DecodeString(in.Document.Content)
		if e != nil || string(source) != p.Text {
			return errors.New("extracted text does not match text source")
		}
	}
	for _, issue := range p.ParserIssues {
		if len(issue) > 100 {
			return errors.New("oversized parser issue")
		}
	}
	if len(p.ParserIssues) > 20 || len(p.Evidence) > 7 {
		return errors.New("oversized invoice evidence")
	}
	for field, line := range p.Evidence {
		if field != "vendor" && field != "invoice_number" && field != "date" && field != "currency" && field != "subtotal_minor" && field != "tax_minor" && field != "total_minor" {
			return errors.New("unknown evidence field")
		}
		if line == "" || len(line) > 1000 || strings.ContainsAny(line, "\r\n") || !strings.Contains("\n"+p.Text+"\n", "\n"+line+"\n") {
			return errors.New("evidence must reference a complete source line")
		}
	}
	return nil
}
func (a *API) exportDocument(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	d, e := a.Store.Document(r.Context(), tenant, r.PathValue("id"))
	if e != nil {
		a.err(w, e)
		return
	}
	if d.Status != "approved" {
		write(w, 409, map[string]string{"error": "export requires approval"})
		return
	}
	var record store.InvoiceRecord
	if e = json.Unmarshal(d.ApprovedRecord, &record); e != nil {
		a.err(w, e)
		return
	}
	w.Header().Set("Content-Type", "text/csv; charset=utf-8")
	w.Header().Set("Content-Disposition", `attachment; filename="invoice.csv"`)
	out := csv.NewWriter(w)
	_ = out.Write([]string{"vendor", "invoice_number", "date", "currency", "subtotal_minor", "tax_minor", "total_minor", "source_sha256", "revision"})
	_ = out.Write([]string{csvSafe(record.Vendor), csvSafe(record.InvoiceNumber), record.Date, record.Currency, strconv.FormatInt(*record.SubtotalMinor, 10), strconv.FormatInt(*record.TaxMinor, 10), strconv.FormatInt(*record.TotalMinor, 10), d.SourceHash, strconv.Itoa(d.Revision)})
	out.Flush()
}
func csvSafe(s string) string {
	if strings.ContainsAny(strings.TrimLeft(s, " \t")[:min(1, len(strings.TrimLeft(s, " \t")))], "=+-@") {
		return "'" + s
	}
	return s
}

type documentResponse struct {
	store.Document
	ValidationIssues []string `json:"validation_issues"`
}

func documentView(d store.Document) documentResponse {
	out := documentResponse{Document: d, ValidationIssues: []string{}}
	if len(d.Extraction) > 0 {
		var p invoiceExtraction
		if json.Unmarshal(d.Extraction, &p) == nil {
			out.ValidationIssues = append(invoiceIssues(p.Record), p.ParserIssues...)
		}
	}
	return out
}

func (a *API) documentReviews(w http.ResponseWriter, r *http.Request) {
	tenant, ok := a.tenant(w, r)
	if !ok {
		return
	}
	items, e := a.Store.Reviews(r.Context(), tenant, r.PathValue("id"))
	if e != nil {
		a.err(w, e)
		return
	}
	write(w, 200, items)
}
