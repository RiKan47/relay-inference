import base64
import hashlib
import unittest
from invoices import InvoiceEngine

TEXT='Vendor: Northwind Labs\nInvoice: NW-1042\nDate: 2026-10-08\nCurrency: USD\nSubtotal: 120.00\nTax: 12.00\nTotal: 132.00'

def request(text=TEXT):
    raw=text.encode()
    return {'document':{'media_type':'text/plain','content':base64.b64encode(raw).decode(),'sha256':hashlib.sha256(raw).hexdigest()}}

class Invoices(unittest.TestCase):
    def test_exact_decimal_and_evidence(self):
        result=InvoiceEngine().predict(request(TEXT.replace('120.00','0.10').replace('12.00','0.20').replace('132.00','0.30')))
        self.assertEqual(result['record']['total_minor'],30)
        self.assertEqual(result['record']['subtotal_minor'],10)
        self.assertEqual(result['evidence']['total_minor'],'Total: 0.30')

    def test_ambiguity_missing_and_bad_money_abstain(self):
        result=InvoiceEngine().predict(request('Vendor: A\nVendor: B\nTotal: NaN\nTax: 1.001'))
        self.assertIsNone(result['record']['vendor'])
        self.assertIsNone(result['record']['total_minor'])
        self.assertIn('ambiguous_vendor',result['parser_issues'])
        self.assertIn('invalid_tax_minor',result['parser_issues'])

    def test_pdf_limits_and_blank_scan(self):
        from pypdf import PdfWriter
        import io
        def pdf_request(pages,encrypt=False):
            writer=PdfWriter()
            for _ in range(pages):writer.add_blank_page(width=100,height=100)
            if encrypt:writer.encrypt('secret')
            output=io.BytesIO();writer.write(output);raw=output.getvalue()
            return {'document':{'media_type':'application/pdf','content':base64.b64encode(raw).decode(),'sha256':hashlib.sha256(raw).hexdigest()}}
        result=InvoiceEngine().predict(pdf_request(1))
        self.assertIsNone(result['record']['vendor'])
        for body in (pdf_request(17),pdf_request(1,True)):
            with self.assertRaises(ValueError):InvoiceEngine().predict(body)

    def test_source_tampering(self):
        body=request();body['document']['sha256']='0'*64
        with self.assertRaises(ValueError):InvoiceEngine().predict(body)

if __name__=='__main__':unittest.main()
