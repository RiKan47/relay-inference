CREATE TABLE IF NOT EXISTS tenants (
 id text PRIMARY KEY, capacity integer NOT NULL DEFAULT 100 CHECK (capacity > 0)
);
CREATE TABLE IF NOT EXISTS jobs (
 id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES tenants(id),
 idempotency_key text NOT NULL, request_hash text NOT NULL, input jsonb NOT NULL,
 model text NOT NULL, state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','succeeded','failed','cancelled')),
 attempt integer NOT NULL DEFAULT 0, max_attempts integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 5),
 lease_token text, worker_id text, lease_until timestamptz,
 available_at timestamptz NOT NULL DEFAULT now(), deadline timestamptz NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 result jsonb, last_error text,
 UNIQUE (tenant_id,idempotency_key),
 CHECK ((state = 'running') = (lease_token IS NOT NULL AND lease_until IS NOT NULL)),
 CHECK ((state = 'succeeded') = (result IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS jobs_claim_idx ON jobs (model,available_at,created_at) WHERE state='queued';
CREATE INDEX IF NOT EXISTS jobs_expiry_idx ON jobs (lease_until) WHERE state='running';
CREATE INDEX IF NOT EXISTS jobs_tenant_idx ON jobs (tenant_id,created_at DESC);
CREATE INDEX IF NOT EXISTS jobs_tenant_pending_idx ON jobs(tenant_id) WHERE state IN ('queued','running');
CREATE TABLE IF NOT EXISTS documents (
 job_id text PRIMARY KEY REFERENCES jobs(id), tenant_id text NOT NULL REFERENCES tenants(id),
 filename text NOT NULL, source_hash text NOT NULL,
 status text NOT NULL DEFAULT 'processing' CHECK(status IN ('processing','needs_review','approved','rejected')),
 extraction jsonb, approved_record jsonb, revision integer NOT NULL DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT now(), reviewed_at timestamptz
);
CREATE INDEX IF NOT EXISTS documents_tenant_idx ON documents(tenant_id,created_at DESC);
CREATE TABLE IF NOT EXISTS document_reviews (
 job_id text NOT NULL REFERENCES documents(job_id), revision integer NOT NULL,
 decision text NOT NULL CHECK(decision IN ('approved','rejected')),
 record jsonb, note text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(job_id,revision)
);
CREATE TABLE IF NOT EXISTS document_decisions (
 document_id text NOT NULL REFERENCES documents(job_id),
 job_id text PRIMARY KEY REFERENCES jobs(id), tenant_id text NOT NULL REFERENCES tenants(id),
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS document_decisions_document_idx ON document_decisions(document_id,created_at DESC);
CREATE TABLE IF NOT EXISTS attempts (
 job_id text NOT NULL REFERENCES jobs(id), generation integer NOT NULL,
 worker_id text NOT NULL, token text NOT NULL, started_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz, outcome text, PRIMARY KEY(job_id,generation)
);
CREATE TABLE IF NOT EXISTS events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, job_id text NOT NULL REFERENCES jobs(id),
 tenant_id text NOT NULL, state text NOT NULL, generation integer NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_tenant_idx ON events (tenant_id,id);
CREATE OR REPLACE FUNCTION record_job_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='INSERT' OR OLD.state IS DISTINCT FROM NEW.state OR OLD.attempt IS DISTINCT FROM NEW.attempt THEN
  -- Serialize event sequence allocation through commit so cursors cannot skip a late commit.
  PERFORM pg_advisory_xact_lock(917421);
  INSERT INTO events(job_id,tenant_id,state,generation) VALUES(NEW.id,NEW.tenant_id,NEW.state,NEW.attempt);
 END IF;
 RETURN NEW;
END $$;
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname='job_transition' AND tgrelid='jobs'::regclass) THEN
  CREATE TRIGGER job_transition AFTER INSERT OR UPDATE ON jobs FOR EACH ROW EXECUTE FUNCTION record_job_transition();
 END IF;
END $$;
