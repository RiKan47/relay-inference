"""Verify shadow processing, replay and workspace isolation against a running stack."""
import argparse
import time
import uuid
from client import Client
from invoice_demo import body, wait_document


def run(url, token, model, other_token):
    client = Client(url, token)
    status, document = client.call('POST', '/v1/documents', body('valid.txt'), uuid.uuid4().hex)
    assert status == 202, document
    document = wait_document(client, document['id'])
    path = '/v1/documents/' + document['id'] + '/decisions'
    key = uuid.uuid4().hex
    status, job = client.call('POST', path, {'model': model}, key)
    assert status == 202, job
    status, replay = client.call('POST', path, {'model': model}, key)
    assert status == 200 and replay['id'] == job['id'], replay
    if other_token:
        other = Client(url, other_token)
        assert other.call('GET', path)[0] == 404
        assert other.call('POST', path, {'model': model}, key)[0] == 404
    # Human review can proceed while the independent model job is pending.
    status, reviewed = client.call('POST', '/v1/documents/' + document['id'] + '/review',
                                  {'revision': 0, 'decision': 'approved', 'record': document['extraction']['record'], 'note': 'Synthetic decision demo'})
    assert status == 200, reviewed
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        status, jobs = client.call('GET', path)
        assert status == 200 and len(jobs) == 1, jobs
        job = jobs[0]
        assert not job.get('input') and not job.get('lease_token'), job
        if job['state'] == 'succeeded':
            break
        assert job['state'] not in ('failed', 'cancelled'), job
        time.sleep(.3)
    assert job['state'] == 'succeeded', job
    result = job['result']
    assert result['mode'] == 'shadow' and result['source_sha256'] == document['source_sha256'], result
    final = client.call('GET', '/v1/documents/' + document['id'])[1]
    assert final['status'] == 'approved' and final['revision'] == 1 and final['extraction'] == document['extraction'], final
    checks = 'durable snapshot, idempotent replay, independent approval'
    if other_token:
        checks += ', tenant isolation'
    print('Shadow decision: ' + checks + ' passed')
    print(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://localhost:8088')
    parser.add_argument('--token', default='relay-demo-local-token')
    parser.add_argument('--other-token', default='relay-other-local-token')
    parser.add_argument('--model', default='decision-fixture')
    args = parser.parse_args()
    run(args.url, args.token, args.model, args.other_token)
