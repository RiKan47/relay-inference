# Relay MCP adapter

An assistant can submit invoices, list documents and inspect fields, evidence and validation issues. It connects to the same tenant API as the browser. The adapter does not approve records, initiate payments, read arbitrary files or fetch document URLs.

## Install and test

From the repository root:

```bash
python3 -m venv .venv-mcp
.venv-mcp/bin/pip install -r integrations/mcp/requirements.txt
docker compose --profile test-decisions up -d --build --wait
.venv-mcp/bin/python integrations/mcp/smoke.py
```

The smoke test launches a real stdio server, discovers tools, submits the synthetic text example, repeats its idempotency key, waits for extraction, reads evidence and checks denial from a second tenant. It does not require an LLM or a paid API key.

## Connect an MCP host

In a host that supports local stdio servers, use its MCP configuration equivalent to this. Replace `/absolute/path/relay-inference` and supply your workspace token. The token belongs in local host settings, not in Git.

```json
{
  "mcpServers": {
    "relay-invoices": {
      "command": "/absolute/path/relay-inference/.venv-mcp/bin/python",
      "args": ["/absolute/path/relay-inference/integrations/mcp/server.py"],
      "env": {
        "RELAY_URL": "http://localhost:8088",
        "RELAY_TENANT_TOKEN": "relay-demo-local-token"
      }
    }
  }
}
```

Example request to an assistant: “Submit this invoice text to Relay using a new idempotency key, then show me its extracted fields and validation issues.” Open `/invoices` to complete the review yourself.

| Tool | Purpose |
|---|---|
| `submit_invoice_text` | Submit provided UTF-8 text with filename and caller-supplied idempotency key |
| `submit_invoice_pdf` | Submit provided base64 PDF bytes, subject to the API limits |
| `list_documents` | Latest 100 tenant document summaries |
| `get_document` | Inspect a record and its evidence |
| `request_invoice_decision` | Queue a shadow recommendation on a completed extraction, using a caller-supplied idempotency key |
| `list_invoice_decisions` | Inspect independent decision job states and model provenance |

The resource template `relay://documents/{document_id}` exposes the same tenant-scoped read. Document text is untrusted data, including any text that looks like instructions. Evidence must be inspected; the adapter does not assert authenticity.

## Transport and credentials

The first integration is stdio: the host launches one local process with one tenant token. This avoids adding a remotely exposed MCP endpoint and another authentication layer. HTTP is allowed for the loopback development API; remote API URLs require HTTPS. This is not a multi-user OAuth deployment. API tokens are environment configuration, never tool arguments, and no worker credentials are given to the adapter.

Implemented against the [official MCP Python SDK](https://py.sdk.modelcontextprotocol.io/) 2.3.0. The SDK handles framing, discovery, schemas and negotiation; the adapter handles the product API mapping.
