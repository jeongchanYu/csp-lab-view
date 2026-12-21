"""Exercise real HTTP loss, partial delivery and cross-process recovery."""
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from csp_lab_view import Run, outbox, server


class OfflineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        server.DB = self.root / "runs.db"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.addr = sock.getsockname()
        self.url = "http://127.0.0.1:" + str(self.addr[1])
        env = patch.dict(os.environ, CSP_LAB_VIEW_URL=self.url,
                         CSP_LAB_VIEW_PASSWORD="example-123",
                         CSP_LAB_VIEW_QUEUE_DIR=str(self.root / "pending"))
        env.start()
        self.addCleanup(env.stop)
        server.setup()
        retry = patch.object(outbox, "RETRY_SECONDS", .2)
        retry.start()
        self.addCleanup(retry.stop)

    def online(self):
        http = server.Server(self.addr, server.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)

    def events(self):
        with closing(sqlite3.connect(server.DB)) as db:
            return [json.loads(p) for p, in db.execute("SELECT payload FROM events ORDER BY id")]

    def test_reconnect(self):
        path = self.root / "train.py"
        path.write_text("pass")
        r = Run("exp", "one", upload_code=True, entry_file=path, timeout=1)
        r.log(1, {"a": 2})
        r.log(1, {"b": 3})
        r.log(2, {"a": 4})
        r.finish()
        self.assertFalse(r.flush(.1))
        for _ in range(50):
            if r._box.offline:
                break
            threading.Event().wait(.05)
        self.assertTrue(r._box.offline)
        self.assertNotIn(b"example-123", r._box.path.read_bytes())
        self.online()
        self.assertTrue(r.flush(6))
        events = self.events()
        self.assertEqual([e["metrics"] for e in events], [{"a": 2, "b": 3}, {"a": 4}, {}])
        self.assertEqual(events[-1]["status"], "finished")
        with closing(sqlite3.connect(server.DB)) as db:
            self.assertEqual(json.loads(db.execute("SELECT files FROM code_files").fetchone()[0]),
                             {"train.py": "pass"})

    def test_slow_server_and_lost_ack(self):
        self.online()
        r = Run("exp", "slow", auto_start=False)
        send = r._transport.deliver
        waiting, release = threading.Event(), threading.Event()
        requests = []
        def delayed(body):
            requests.append(json.loads(body)["delivery"]["seq"])
            if len(requests) == 1:
                waiting.set()
                if not release.wait(5):
                    raise TimeoutError
                send(body)
                raise TimeoutError("response lost after commit")
            return send(body)
        r._transport.deliver = delayed
        r.start()
        self.assertTrue(waiting.wait(2))
        r.log(3, {"a": 1})
        r.finish("failed")
        self.assertEqual(len(requests), 1)
        release.set()
        self.assertTrue(r.flush(6))
        self.assertEqual(requests, [1, 1, 2, 3])
        self.assertEqual(self.events()[-1]["status"], "failed")
        with closing(sqlite3.connect(server.DB)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM executions").fetchone()[0], 1)

    def test_process_recovery(self):
        snippet = "from csp_lab_view import Run;r=Run('exp','child');r.log(8,{'loss':1});r.finish()"
        subprocess.run([sys.executable, "-c", snippet], timeout=12, check=True)
        self.online()
        subprocess.run([sys.executable, "-m", "csp_lab_view.sync"], timeout=12, check=True)
        self.assertEqual(self.events()[0]["step"], 8)
        self.assertEqual(self.events()[-1]["status"], "finished")

    def test_mid_training_outage(self):
        self.online()
        r = Run("exp", "continued")
        r.log(1, {"loss": 3})
        self.assertTrue(r.flush(5))
        failed = threading.Event()
        def interrupt(body):
            failed.set()
            raise ConnectionRefusedError
        with patch.object(r._transport, "deliver", interrupt):
            r.log(2, {"loss": 2})
            self.assertTrue(failed.wait(3))
            r.log(3, {"loss": 1})
            r.finish()
        self.assertTrue(r.flush(6))
        self.assertEqual([e["step"] for e in self.events() if e["metrics"]], [1, 2, 3])
        self.assertEqual(self.events()[-1]["status"], "finished")

    def test_stale_start(self):
        # Different local queues may reconnect to the same server in reverse order.
        r = Run("exp", "same", auto_start=False)
        send = r._transport.deliver
        release = threading.Event()
        def delayed(body):
            release.wait(6)
            return send(body)
        r._transport.deliver = delayed
        r.log(1, {"a": 1})
        r.finish()
        self.assertFalse(r.flush(.1))
        self.online()
        with patch.dict(os.environ, CSP_LAB_VIEW_QUEUE_DIR=str(self.root / "other")):
            newer = Run("exp", "same", auto_start=False)
            newer._box = outbox.Outbox(newer._transport)
            newer.log(1, {"a": 2})
            newer.finish()
            self.assertTrue(newer.flush(6))
        release.set()
        self.assertFalse(r.flush(2))
        self.assertEqual(self.events()[0]["metrics"], {"a": 2})


if __name__ == "__main__":
    unittest.main()
