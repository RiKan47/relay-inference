"""Run the complete invoice lifecycle against the local Compose stack."""
import argparse
import base64
import csv
import io
import json
from pathlib import Path
import time
import urllib.request
import uuid
from client import Client

ROOT=Path(__file__).resolve().parents[1]

def wait_document(client,doc_id,timeout=60):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        status,doc=client.call('GET','/v1/documents/'+doc_id)
        assert status==200,doc
        if doc['job_state'] in ('failed','cancelled'):
            raise RuntimeError('Processing failed: '+json.dumps(doc))
        if doc['status']!='processing':return doc
        time.sleep(.2)
    raise TimeoutError('Document processing timeout')

def body(filename):
    p=ROOT/'examples/invoices'/filename
    return {'filename':p.name,'media_type':'application/pdf' if p.suffix=='.pdf' else 'text/plain','content_base64':base64.b64encode(p.read_bytes()).decode()}

def run(url,token):
    client=Client(url,token);checks=[]
    for filename in ('valid.txt','mismatched-total.txt','valid.pdf'):
        key='invoice-demo-'+uuid.uuid4().hex
        payload=body(filename)
        status,accepted=client.call('POST','/v1/documents',payload,key)
        assert status==202,accepted
        status,replay=client.call('POST','/v1/documents',payload,key)
        assert status==200 and accepted['id']==replay['id']
        other=Client(url,'relay-other-local-token')
        assert other.call('GET','/v1/documents/'+accepted['id'])[0]==404
        doc=wait_document(client,accepted['id'])
        assert client.call('GET','/v1/documents/'+doc['id']+'/export')[0]==409
        record=doc['extraction']['record']
        if filename=='mismatched-total.txt':
            assert 'total_mismatch' in doc['validation_issues'],doc
            denied,_=client.call('POST','/v1/documents/'+doc['id']+'/review',{'revision':0,'decision':'approved','record':record,'note':'uncorrected'})
            assert denied==400
            record['total_minor']=8800
        else:assert doc['validation_issues']==[],doc
        status,reviewed=client.call('POST','/v1/documents/'+doc['id']+'/review',{'revision':0,'decision':'approved','record':record,'note':'Synthetic demo; checked source and arithmetic.'})
        assert status==200 and reviewed['revision']==1,reviewed
        audit_status,audit=client.call('GET','/v1/documents/'+doc['id']+'/reviews')
        assert audit_status==200 and len(audit)==1 and audit[0]['decision']=='approved'
        assert client.call('POST','/v1/documents/'+doc['id']+'/review',{'revision':0,'decision':'rejected','note':'stale browser'})[0]==409
        request=urllib.request.Request(url+'/v1/documents/'+doc['id']+'/export',headers={'Authorization':'Bearer '+token})
        with urllib.request.urlopen(request,timeout=5) as response:
            rows=list(csv.DictReader(io.StringIO(response.read().decode())))
        assert len(rows)==1 and int(rows[0]['total_minor'])==record['total_minor']
        checks.append({'filename':filename,'id':doc['id'],'initial_issues':doc['validation_issues'],'export_total_minor':record['total_minor'],'passed':True})
        print(filename+': durable upload → extraction → validation → review → CSV passed')
    artifact={'source_commit':__import__('subprocess').check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'dirty_worktree':bool(__import__('subprocess').check_output(['git','status','--porcelain'],cwd=ROOT,text=True).strip()),'checks':checks}
    (ROOT/'artifacts').mkdir(exist_ok=True)
    (ROOT/'artifacts/invoice-demo.json').write_text(json.dumps(artifact,indent=2)+'\n')
    return artifact

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--url',default='http://localhost:8088');parser.add_argument('--token',default='relay-demo-local-token');args=parser.parse_args();run(args.url,args.token)
