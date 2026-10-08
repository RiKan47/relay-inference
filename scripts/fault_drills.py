#!/usr/bin/env python3
"""Destructive drills against this project's local Compose stack only."""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from client import Client, example

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'worker'))
from models import Deterministic

parser=argparse.ArgumentParser()
parser.add_argument('--sudo',action='store_true',help='Use sudo -n for Docker on this VM')
parser.add_argument('--url',default='http://localhost:8088')
parser.add_argument('--output',default='artifacts/fault-drills.json')
args=parser.parse_args()
docker=(['sudo','-n'] if args.sudo else [])+['docker'];client=Client(args.url);worker=Client(args.url,'relay-worker-local-token');prefix='drill-'+str(time.time_ns());results=[]

def compose(*arguments):
    return subprocess.check_output(docker+['compose',*arguments],text=True).strip()

def ready():
    for _ in range(60):
        try:
            status,_=client.call('GET','/readyz',retries=1)
            if status==200:return
        except OSError:pass
        time.sleep(.25)
    raise RuntimeError('API did not recover readiness')

def terminal(job):
    final=client.wait(job['id'],60)
    assert final['state']=='succeeded',final
    return final

def running(job,timeout=20):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        _,current=client.call('GET','/v1/jobs/'+job['id'])
        if current['state']=='running':return current
        time.sleep(.1)
    raise RuntimeError('worker never claimed job')

status,jobs=client.call('GET','/v1/jobs')
assert status==200
assert not any(x['state'] in ('queued','running') for x in jobs),'Drain the demo tenant before running destructive drills.'
compose('stop','worker');temporary=None
try:
    # Hold a real lease without heartbeats, then exercise the HTTP fence.
    body=example();job=client.submit(body,prefix+'-lease')
    status,old=worker.call('POST','/internal/claim',{'worker_id':prefix+'-old','model':'deterministic'})
    assert status==200 and old['id']==job['id']
    expiry=datetime.fromisoformat(old['lease_until'].replace('Z','+00:00'))
    remaining=(expiry-datetime.now(timezone.utc)).total_seconds()
    time.sleep(max(0,remaining)+1.2)
    prediction=Deterministic().predict(body)
    status,_=worker.call('POST','/internal/jobs/'+job['id']+'/finish',{'lease_token':old['lease_token'],'result':prediction})
    assert status==409,('expired result accepted',status)
    status,_=worker.call('POST','/internal/jobs/'+job['id']+'/heartbeat',{'lease_token':old['lease_token']})
    assert status==409,('expired lease renewed',status)
    status,fresh=worker.call('POST','/internal/claim',{'worker_id':prefix+'-new','model':'deterministic'})
    assert status==200 and fresh['id']==job['id'] and fresh['attempt']==2
    status,_=worker.call('POST','/internal/jobs/'+job['id']+'/finish',{'lease_token':old['lease_token'],'result':prediction})
    assert status==409
    status,_=worker.call('POST','/internal/jobs/'+job['id']+'/finish',{'lease_token':fresh['lease_token'],'result':prediction})
    assert status==200
    results.append({'drill':'lease_expiry_and_stale_publication','passed':True,'job_id':job['id'],'recovered_attempt':terminal(job)['attempt']})

    # Kill an actual worker process during a delayed fixture inference.
    temporary=prefix+'-worker'
    compose('run','-d','--no-deps','--name',temporary,'-e','TEST_DELAY_SECONDS=20','worker')
    job=client.submit(body,prefix+'-kill');before=running(job)
    subprocess.check_call(docker+['kill','--signal=KILL',temporary],stdout=subprocess.DEVNULL)
    compose('start','worker');after=terminal(job)
    assert after['attempt']>=2 and after['worker_id']!=before['worker_id']
    results.append({'drill':'worker_sigkill','passed':True,'job_id':job['id'],'recovered_attempt':after['attempt']})
    subprocess.check_call(docker+['rm',temporary],stdout=subprocess.DEVNULL);temporary=None

    # Partition a live worker while its inference keeps running.
    compose('stop','worker');temporary=prefix+'-partition'
    compose('run','-d','--no-deps','--name',temporary,'-e','TEST_DELAY_SECONDS=20','worker')
    job=client.submit(body,prefix+'-partition-job');before=running(job)
    networks=json.loads(subprocess.check_output(docker+['inspect','--format','{{json .NetworkSettings.Networks}}',temporary],text=True))
    network=next(iter(networks))
    subprocess.check_call(docker+['network','disconnect',network,temporary])
    compose('start','worker');after=terminal(job)
    assert after['attempt']>=2 and after['worker_id']!=before['worker_id']
    assert subprocess.check_output(docker+['inspect','--format','{{.State.Running}}',temporary],text=True).strip()=='true'
    subprocess.check_call(docker+['network','connect',network,temporary])
    time.sleep(10)
    _,preserved=client.call('GET','/v1/jobs/'+job['id']);assert preserved['attempt']==after['attempt'] and preserved['result']==after['result']
    results.append({'drill':'live_worker_network_partition','passed':True,'job_id':job['id'],'recovered_attempt':after['attempt'],'old_worker_remained_alive':True,'result_preserved_after_reconnect':True})
    subprocess.check_call(docker+['rm','-f',temporary],stdout=subprocess.DEVNULL);temporary=None

    # Stop execution, accept a job, restart admission, then replay its request.
    compose('stop','worker');key=prefix+'-api';job=client.submit(body,key)
    compose('restart','api');ready();replay=client.submit(body,key)
    assert replay['id']==job['id']
    compose('start','worker');terminal(job)
    results.append({'drill':'api_restart_with_queued_job','passed':True,'job_id':job['id'],'idempotency_preserved':True})

    # Crash the dedicated local database. PostgreSQL performs WAL recovery.
    subprocess.check_call(docker+['compose','kill','-s','SIGKILL','postgres'],stdout=subprocess.DEVNULL)
    status,_=client.call('GET','/readyz',retries=1);assert status==503
    compose('start','postgres');ready();replay=client.submit(body,key)
    assert replay['id']==job['id'] and replay['state']=='succeeded'
    results.append({'drill':'postgres_sigkill_and_recovery','passed':True,'job_id':job['id'],'committed_result_preserved':True})
finally:
    if temporary:subprocess.run(docker+['rm','-f',temporary],stdout=subprocess.DEVNULL)
    compose('start','postgres','api','worker')
path=Path(args.output);path.parent.mkdir(parents=True,exist_ok=True)
report={'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'dirty_worktree':bool(subprocess.check_output(['git','status','--porcelain'],text=True).strip()),'scope':'Local Docker Compose on one host; deterministic engine, not model throughput.','results':results}
path.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
