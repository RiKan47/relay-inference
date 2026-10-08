import http from 'k6/http';
import encoding from 'k6/encoding';
import {check, sleep} from 'k6';
import {Counter, Rate, Trend} from 'k6/metrics';

const accepted = new Counter('accepted_documents');
const ready = new Trend('invoice_ready_ms', true);
const valid = new Rate('valid_documents');
const replay = new Rate('idempotency_correct');
const base = __ENV.RELAY_URL || 'http://localhost:8088';
const token = __ENV.RELAY_TENANT_TOKEN || 'relay-demo-local-token';
const run = __ENV.RUN_ID || String(Date.now());
const content = encoding.b64encode('Vendor: Load Fixture\nInvoice: LF-1\nDate: 2026-10-08\nCurrency: USD\nSubtotal: 10.00\nTax: 1.00\nTotal: 11.00');
export const options = {
  scenarios: {invoices: {executor:'constant-arrival-rate',rate:Number(__ENV.RATE||5),timeUnit:'1s',duration:__ENV.DURATION||'30s',preAllocatedVUs:20,maxVUs:60}},
  thresholds: {checks:['rate==1'],http_req_failed:['rate==0'],valid_documents:['rate==1'],idempotency_correct:['rate==1'],invoice_ready_ms:['p(95)<10000'],dropped_iterations:['count==0']},
};
export default function(){
  const started=Date.now();
  const params={headers:{Authorization:'Bearer '+token,'Content-Type':'application/json','Idempotency-Key':run+'-'+__VU+'-'+__ITER},timeout:'5s'};
  const body=JSON.stringify({filename:'load-fixture.txt',media_type:'text/plain',content_base64:content});
  const submitted=http.post(base+'/v1/documents',body,params);
  if(!check(submitted,{'accepted':r=>r.status===202})){valid.add(false);return;}
  accepted.add(1);const id=submitted.json('id');
  const repeated=http.post(base+'/v1/documents',body,params);
  replay.add(repeated.status===200 && repeated.json('id')===id);
  for(let i=0;i<100;i++){
    const response=http.get(base+'/v1/documents/'+id,{headers:{Authorization:'Bearer '+token},timeout:'5s'});
    if(response.status!==200){valid.add(false);return;}
    const doc=response.json();
    if(doc.status==='needs_review'){
      valid.add(doc.validation_issues.length===0 && doc.extraction.record.total_minor===1100);
      ready.add(Date.now()-started);return;
    }
    if(doc.job_state==='failed'||doc.job_state==='cancelled'){valid.add(false);return;}
    sleep(.1);
  }
  valid.add(false);
}
