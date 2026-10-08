import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import health


class WorkerReadiness(unittest.TestCase):
    def test_authentication_failures_never_make_worker_ready(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(health, 'MARKER', Path(directory) / 'ready'):
            health.contacted(401)
            self.assertFalse(health.ready())
            health.contacted(204)
            self.assertTrue(health.ready())
            os.utime(health.MARKER, (0, 0))
            health.contacted(503)
            self.assertFalse(health.ready())
            health.contacted(409)
            self.assertTrue(health.ready())


if __name__ == '__main__':
    unittest.main()
