"""Create a tiny synthetic text PDF without an extra runtime dependency."""
from pathlib import Path
root=Path(__file__).resolve().parents[1]
lines=(root/'examples/invoices/valid.txt').read_text().splitlines()
commands=['BT /F1 12 Tf 50 760 Td']
for index,line in enumerate(lines):
    if index:commands.append('0 -20 Td')
    escaped=line.replace('\\','\\\\').replace('(','\\(').replace(')','\\)')
    commands.append('('+escaped+') Tj')
commands.append('ET')
stream='\n'.join(commands).encode()
objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
output=bytearray(b'%PDF-1.4\n');offsets=[0]
for n,obj in enumerate(objects,1):
    offsets.append(len(output));output.extend(f'{n} 0 obj\n'.encode()+obj+b'\nendobj\n')
xref=len(output);output.extend(f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode())
for offset in offsets[1:]:output.extend(f'{offset:010d} 00000 n \n'.encode())
output.extend(f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
(root/'examples/invoices/valid.pdf').write_bytes(output)
