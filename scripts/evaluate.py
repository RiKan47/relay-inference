#!/usr/bin/env python3
"""Evaluate quality and operational outcomes through the durable API."""
import argparse
import json
import statistics
import subprocess
import time
from pathlib import Path
from client import Client

parser=argparse.ArgumentParser()
parser.add_argument('--url',default='http://localhost:8088')
parser.add_argument('--model',choices=['minilm','deterministic'],default='minilm')
parser.add_argument('--output',default='artifacts/evaluation.json')
args=parser.parse_args(); fixture=json.loads(Path('datasets/support-fixture.json').read_text());client=Client(args.url)
started=time.monotonic(); run=str(time.time_ns());pending=[]
for case in fixture['cases']:
 job=client.submit({'text':case['text'],'labels':fixture['labels'],'model':args.model},run+'-'+case['id']);pending.append((case,job))
rows=[]
for case,job in pending:
 final=client.wait(job['id']);result=final.get('result',{});rows.append({'case_id':case['id'],'job_id':job['id'],'state':final['state'],'attempts':final['attempt'],'expected':case['expected'],'predicted':result.get('label'),'correct':final['state']=='succeeded' and result.get('label')==case['expected'],'result':result})
latencies=sorted(x['result']['latency_ms'] for x in rows if x['state']=='succeeded');success=sum(x['state']=='succeeded' for x in rows)
report={'model':args.model,'dataset':fixture['description'],'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'dirty_worktree':bool(subprocess.check_output(['git','status','--porcelain'],text=True).strip()),'cases':len(rows),'successful_jobs':success,'accuracy':sum(x['correct'] for x in rows)/len(rows),'abstentions':sum(x['result'].get('abstained',False) for x in rows),'wall_seconds':round(time.monotonic()-started,3),'model_latency_ms_median':statistics.median(latencies) if latencies else None,'rows':rows}
path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({k:v for k,v in report.items() if k!='rows'},indent=2));raise SystemExit(0 if success==len(rows) else 1)
