import os
import socket
import tempfile
import unittest
from pathlib import Path

from bridge.health import tcp_ready, worker_ready
from bridge.admin import adapter_reachability


class HealthTests(unittest.TestCase):
    def test_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "heartbeat"
            self.assertFalse(worker_ready(path, now=1000))
            path.touch()
            os.utime(path, (1000, 1000))
            self.assertTrue(worker_ready(path, now=1100))
            self.assertFalse(worker_ready(path, now=1601))

    def test_tcp_and_admin_reachability(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.listen(4)
            self.assertTrue(tcp_ready(port))
            self.assertEqual(adapter_reachability("127.0.0.1", port), "TCP reachable")
        self.assertFalse(tcp_ready(port))
        self.assertEqual(adapter_reachability("127.0.0.1", port), "TCP unavailable")
        self.assertEqual(adapter_reachability(None, port), "Not configured")
