package api

import (
	"github.com/RiKan47/relay-inference/internal/store"
	"testing"
)

func minor(v int64) *int64 { return &v }
func TestApprovalValidation(t *testing.T) {
	r := store.InvoiceRecord{Vendor: "Northwind", InvoiceNumber: "NW-1", Date: "2026-10-08", Currency: "USD", SubtotalMinor: minor(10), TaxMinor: minor(20), TotalMinor: minor(30)}
	if len(invoiceIssues(r)) != 0 {
		t.Fatal(invoiceIssues(r))
	}
	cases := []store.InvoiceRecord{r, r, r, r, r}
	cases[0].TotalMinor = minor(31)
	cases[1].Date = "2026-02-30"
	cases[2].TaxMinor = nil
	cases[3].Currency = "JPY"
	cases[4].SubtotalMinor = minor(-1)
	for _, c := range cases {
		if len(invoiceIssues(c)) == 0 {
			t.Fatal("invalid approval accepted")
		}
	}
}
func TestCSVFormulaProtection(t *testing.T) {
	for _, s := range []string{"=SUM(A1)", " +1", "-5", "@CMD"} {
		if csvSafe(s) != "'"+s {
			t.Fatal(s)
		}
	}
	if csvSafe("Northwind") != "Northwind" {
		t.Fatal("plain vendor changed")
	}
}
