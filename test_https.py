"""Local TLS integration tests. Run with python -m unittest test_https."""
import json
import os
import shutil
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import urlopen, Request

from csp_lab_view import Run, server, tls, Transport


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI required")
class HTTPS(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.ca = self.data / "certificates" / "ca.crt"
        self.cert = self.ca.with_name("server.crt")

    def test_persistence_and_renewal(self):
        tls.prepare(self.data, "192.0.2.1")
        root, leaf = self.ca.read_bytes(), self.cert.read_bytes()
        tls.prepare(self.data, "192.0.2.1")
        self.assertEqual(leaf, self.cert.read_bytes())
        tls.prepare(self.data, "192.0.2.2")
        self.assertNotEqual(leaf, self.cert.read_bytes())
        self.assertEqual(root, self.ca.read_bytes())
        # A running server also checks for renewal without dropping its CA.
        with tls.SecureServer(("127.0.0.1",0),server.Handler,self.data,"192.0.2.2") as http:
            old = http.context
            self.cert.unlink()
            http.next_check = 0
            http.service_actions()
            self.assertIsNot(old,http.context)
            self.assertTrue(self.cert.exists())
            self.assertEqual(root,self.ca.read_bytes())
        self.ca.with_name("ca.key").unlink()
        with self.assertRaises(ValueError):
            tls.prepare(self.data, "192.0.2.2")
        self.assertEqual(root, self.ca.read_bytes())

    def test_client_and_login(self):
        password = "https-test-only"
        env = patch.dict(os.environ, CSP_LAB_VIEW_PASSWORD=password,
                         CSP_LAB_VIEW_QUEUE_DIR=str(self.data / "queue"))
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CSP_LAB_VIEW_CA", None)
        with patch.object(server, "DB", self.data / "runs.db", create=True):
            server.setup()
            with tls.SecureServer(("127.0.0.1", 0), server.Handler, self.data, "127.0.0.1") as http:
                threading.Thread(target=http.serve_forever, daemon=True).start()
                try:
                    self.exercise(f"https://127.0.0.1:{http.server_port}", password)
                finally:
                    http.shutdown()

    def exercise(self, url, password):
        os.environ["CSP_LAB_VIEW_URL"] = url
        with self.assertRaises(URLError) as error:
            Run("test", async_upload=False)
        self.assertIsInstance(error.exception.reason, ssl.SSLCertVerificationError)
        other = self.data / "other"
        other.mkdir()
        tls.prepare(other, "127.0.0.1")
        os.environ["CSP_LAB_VIEW_CA"] = str(other / "certificates" / "ca.crt")
        with self.assertRaises(URLError) as error:
            Run("test", async_upload=False)
        self.assertIsInstance(error.exception.reason, ssl.SSLCertVerificationError)
        with self.assertRaises(ValueError):
            Transport("http://127.0.0.1", password, 30)
        with self.assertRaises(FileNotFoundError):
            Run("test", ca_file=self.data / "missing.crt")
        run = Run("test", "explicit", ca_file=self.ca, async_upload=False)
        run.log(0, {"loss": 0.5})
        run.finish()
        os.environ["CSP_LAB_VIEW_CA"] = str(self.ca)
        run = Run("test", "from-env")
        run.log(1, {"loss": 0.3})
        run.finish()
        self.assertTrue(run.flush(10))
        context = ssl.create_default_context(cafile=self.ca)
        import socket
        with socket.create_connection(("127.0.0.1",int(url.rsplit(":",1)[1])),timeout=5) as sock:
            with self.assertRaises(ssl.SSLCertVerificationError):
                context.wrap_socket(sock,server_hostname="192.0.2.99")
        req = Request(url+"/api/login", json.dumps({"password":password}).encode(),
                      {"Content-Type":"application/json"})
        with urlopen(req, context=context) as response:
            cookie = response.headers["Set-Cookie"]
            self.assertIn("Secure", cookie)
            self.assertIn("HttpOnly", cookie)
        req = Request(url+"/api/events?project=test&after=0",
                      headers={"Cookie":cookie.split(";")[0]})
        with urlopen(req, context=context) as response:
            rows = json.load(response)["rows"]
            self.assertEqual([e["metrics"]["loss"] for _,e in rows if e["metrics"]], [0.5, 0.3])
