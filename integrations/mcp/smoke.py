"""Exercise real stdio framing, discovery, submission and tenant isolation."""
import os
from pathlib import Path
import sys
import uuid
import anyio
from mcp import Client, StdioServerParameters

ROOT=Path(__file__).resolve().parents[2]

async def run(token):
    params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'integrations/mcp/server.py')],env={**os.environ,'RELAY_TENANT_TOKEN':token,'RELAY_URL':os.getenv('RELAY_URL','http://localhost:8088')})
    async with Client(params) as client:
        tools=await client.list_tools()
        assert {t.name for t in tools.tools}=={'submit_invoice_text','submit_invoice_pdf','list_documents','get_document','request_invoice_decision','list_invoice_decisions'}
        payload={'filename':'mcp-demo.txt','text':(ROOT/'examples/invoices/valid.txt').read_text(),'idempotency_key':'mcp-demo-'+uuid.uuid4().hex}
        submitted=await client.call_tool('submit_invoice_text',payload)
        assert not submitted.is_error,submitted
        doc=submitted.structured_content
        replay=await client.call_tool('submit_invoice_text',payload)
        assert replay.structured_content['id']==doc['id']
        for _ in range(100):
            fetched=await client.call_tool('get_document',{'document_id':doc['id']})
            assert not fetched.is_error,fetched
            doc=fetched.structured_content
            if doc['status']=='needs_review':break
            await anyio.sleep(.2)
        assert doc['status']=='needs_review' and doc['validation_issues']==[],doc
        decision=await client.call_tool('request_invoice_decision',{'document_id':doc['id'],'idempotency_key':uuid.uuid4().hex,'model':'decision-fixture'})
        assert not decision.is_error,decision
        for _ in range(100):
            decisions=await client.call_tool('list_invoice_decisions',{'document_id':doc['id']})
            assert not decisions.is_error,decisions
            # List results are wrapped by the SDK's structured-output adapter.
            jobs=decisions.structured_content['result']
            if jobs[0]['state']=='succeeded':break
            await anyio.sleep(.2)
        assert jobs[0]['state']=='succeeded' and jobs[0]['result']['mode']=='shadow',jobs
        print('MCP stdio: discovery, idempotent submission, processing, evidence read passed')
        return doc['id']

async def main():
    doc_id=await run(os.getenv('RELAY_TENANT_TOKEN','relay-demo-local-token'))
    params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'integrations/mcp/server.py')],env={**os.environ,'RELAY_TENANT_TOKEN':'relay-other-local-token','RELAY_URL':os.getenv('RELAY_URL','http://localhost:8088')})
    async with Client(params) as client:
        result=await client.call_tool('get_document',{'document_id':doc_id})
        assert result.is_error,result
    print('MCP stdio: cross-tenant access denied; no approval tool exposed')

if __name__=='__main__':anyio.run(main)
