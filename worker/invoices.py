"""Bounded PDF/text parsing and an explicit, versioned invoice baseline."""
import base64
import hashlib
import io
import re
import time
import subprocess
import sys
from decimal import Decimal, InvalidOperation

FIELDS = ('vendor', 'invoice_number', 'date', 'currency', 'subtotal_minor', 'tax_minor', 'total_minor')

class InvoiceEngine:
    name = 'invoice-rules-v1'
    revision = 'rules-v1'

    def predict(self, job):
        start = time.perf_counter()
        source = job['document']
        raw = base64.b64decode(source['content'], validate=True)
        if hashlib.sha256(raw).hexdigest() != source['sha256']:
            raise ValueError('source digest mismatch')
        if source['media_type'] == 'application/pdf':
            # Isolate PDF parsing so deadlines can stop a pathological parser call.
            parsed = subprocess.run([sys.executable, __file__, '--parse-pdf'], input=raw,
                                    capture_output=True, timeout=30, check=False)
            if parsed.returncode:
                raise ValueError('PDF parser rejected document')
            text = parsed.stdout.decode('utf-8')
        else:
            text = raw.decode('utf-8')
        if len(text.encode()) > 32000:
            raise ValueError('extracted text exceeds limit')
        record = {k: None for k in FIELDS}
        evidence = {}
        issues = []
        aliases = {'vendor': 'vendor', 'invoice': 'invoice_number', 'invoice number': 'invoice_number',
                   'date': 'date', 'currency': 'currency', 'subtotal': 'subtotal_minor',
                   'tax': 'tax_minor', 'total': 'total_minor'}
        seen = set()
        for line in text.splitlines():
            match = re.fullmatch(r'\s*([A-Za-z ]+):\s*(.*?)\s*', line)
            if not match or match[1].strip().lower() not in aliases:
                continue
            field = aliases[match[1].strip().lower()]
            if field in seen:
                record[field] = None
                evidence.pop(field, None)
                issues.append('ambiguous_' + field)
                continue
            seen.add(field)
            value = match[2]
            if field.endswith('_minor'):
                try:
                    amount = Decimal(value)
                    cents = amount * 100
                    if not cents.is_finite() or cents != cents.to_integral_value() or not 0 <= cents <= 10**12:
                        raise ValueError('unsupported amount')
                    value = int(cents)
                except (InvalidOperation, ValueError):
                    issues.append('invalid_' + field)
                    continue
            record[field] = value
            evidence[field] = line
        return {'record': record, 'evidence': evidence, 'text': text,
                'parser_issues': sorted(set(issues)), 'source_sha256': source['sha256'],
                'model_name': self.name, 'model_revision': self.revision,
                'latency_ms': round((time.perf_counter() - start) * 1000, 3)}


def parse_pdf(raw):
    from pypdf import PdfReader
    pdf = PdfReader(io.BytesIO(raw), strict=True)
    if pdf.is_encrypted or len(pdf.pages) > 16:
        raise ValueError('encrypted PDF or page limit exceeded')
    pages=[]
    size=0
    for page in pdf.pages:
        text=page.extract_text() or ''
        size+=len(text.encode())+1
        if size>32000:raise ValueError('extracted text exceeds limit')
        pages.append(text)
    return '\n'.join(pages)


if __name__=='__main__':
    # Unix limit supplements the whole-worker Compose memory bound.
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(384*1024*1024,384*1024*1024))
    except ImportError:
        pass
    try:
        print(parse_pdf(sys.stdin.buffer.read()),end='')
    except Exception as error:
        print(type(error).__name__,file=sys.stderr)
        raise SystemExit(1)
