#!/usr/bin/env python3
"""Black-box isolation, input bounds and idempotency checks against a live API."""
import json
import time
from client import Client, example
client=Client();body=example();key='http-check-'+str(time.time_ns());job=client.submit(body,key);replay=client.submit(body,key);assert replay['id']==job['id'];changed=example();changed['text']='different input';status,_=client.call('POST','/v1/jobs',changed,key);assert status==409
other=Client(token='relay-other-local-token');status,_=other.call('GET','/v1/jobs/'+job['id']);assert status==404
wrong=Client(token='invalid');status,_=wrong.call('GET','/v1/jobs');assert status==401
_,current=client.call('GET','/v1/jobs/'+job['id']);assert 'lease_token' not in current
invalid=[{**body,'labels':[body['labels'][0]]},{**body,'model':'invented'},{**body,'text':'x'*32001},{**body,'max_attempts':6},{**body,'unexpected':True}]
for i,b in enumerate(invalid):
 status,_=client.call('POST','/v1/jobs',b,key+'-bad-'+str(i));assert status==400,(i,status)
terminal=client.wait(job['id']);assert terminal['state']=='succeeded'
print(json.dumps({'idempotency':True,'conflict_rejected':True,'tenant_isolation':True,'invalid_token_rejected':True,'lease_token_redacted':True,'invalid_inputs_rejected':len(invalid),'job_succeeded':True},indent=2))
