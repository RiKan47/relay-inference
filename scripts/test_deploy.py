"""Credential and rollback guardrails; no running Docker daemon required."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from deploy import initialize, read_config, validate


class DeploymentCredentials(unittest.TestCase):
    def test_init_is_private_and_does_not_rotate_existing_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                initialize(path, 18088)
            values = read_config(path)
            validate(values)
            for token in [values['POSTGRES_PASSWORD'], values['WORKER_TOKEN'], *json.loads(values['TENANT_TOKENS']).values()]:
                self.assertNotIn(token, captured.getvalue())
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                initialize(path, 18089)
            self.assertEqual(path.read_bytes(), before)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                read_config(path)

    def test_rejects_shared_credentials_and_invalid_tls_domain(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.env'
            with contextlib.redirect_stdout(io.StringIO()):
                initialize(path, 18088)
            values = read_config(path)
            values['WORKER_TOKEN'] = next(iter(json.loads(values['TENANT_TOKENS']).values()))
            with self.assertRaises(ValueError):
                validate(values)
            values['WORKER_TOKEN'] = 'a' * 48
            with self.assertRaises(ValueError):
                validate(values, tls=True)
            values['RELAY_DOMAIN'] = 'relay.example.com'
            validate(values, tls=True)


if __name__ == '__main__':
    unittest.main()
