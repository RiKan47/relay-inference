"""Restore a logical backup into a disposable database and compare manifests."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import uuid

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--sudo',action='store_true');args=parser.parse_args()
prefix=(['sudo','-n'] if args.sudo else [])+['docker','compose','exec','-T','postgres']

def command(arguments,**kwargs):
    return subprocess.run(prefix+arguments,cwd=ROOT,check=True,capture_output=True,**kwargs).stdout

def manifest(database):
    query="SELECT json_build_object('id',d.job_id,'source',d.source_hash,'status',d.status,'revision',d.revision,'extraction',d.extraction,'approved',d.approved_record,'job_state',j.state)::text FROM documents d JOIN jobs j ON j.id=d.job_id ORDER BY d.job_id"
    return command(['psql','-U','relay','-d',database,'-At','-c',query])

pending=command(['psql','-U','relay','-d','relay','-At','-c',"SELECT count(*) FROM jobs WHERE state IN ('queued','running')"]).strip()
if pending!=b'0':raise RuntimeError('Run the backup drill on an idle demo stack')
before=manifest('relay')
backup=command(['pg_dump','-U','relay','-d','relay','-Fc'])
(ROOT/'artifacts').mkdir(exist_ok=True)
(ROOT/'artifacts/postgres-backup.dump').write_bytes(backup)
database='relay_restore_'+uuid.uuid4().hex[:12]
created=False
try:
    command(['createdb','-U','relay',database]);created=True
    command(['pg_restore','-U','relay','-d',database],input=backup)
    restored=manifest(database)
    assert before==restored,'Manifest changed: concurrent writes or restore mismatch'
    counts=command(['psql','-U','relay','-d',database,'-At','-c','SELECT count(*) FROM documents']).decode().strip()
    report={'passed':True,'restored_documents':int(counts),'manifest_sha256':hashlib.sha256(restored).hexdigest(),'backup_bytes':len(backup),'scope':'Idle local Compose database; logical backup into disposable database; not host-loss HA.'}
    (ROOT/'artifacts/backup-check.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
finally:
    if created:command(['dropdb','-U','relay',database])
