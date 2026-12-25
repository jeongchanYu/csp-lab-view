"""Offline updates using an isolated DB and a local package fixture."""
from contextlib import closing
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
import zipfile

from csp_lab_view import server, updates


SHA = "a"*40
RELEASE = dict(sha=SHA, latest="99.0.0", notes="fixture")


def archive(fail=False):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for f in server.ROOT.rglob("*"):
            if not f.is_file() or "__pycache__" in f.parts:
                continue
            data = f.read_bytes()
            if f.name=="server.py":
                data=data.replace(b"\r\n",b"\n").replace(server.VERSION.encode(),b"99.0.0")
                if fail:
                    data=data.replace(b"    setup()\n", b"    setup()\n    with sqlite3.connect(DB) as db: db.execute('DROP TABLE settings')\n    raise RuntimeError('Test startup failure')\n")
            z.writestr("csp-lab-view-"+SHA+"/csp_lab_view/"+f.relative_to(server.ROOT).as_posix(),data)
    return stream.getvalue()


class UpdateTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data=Path(tmp.name)
        self.root=self.data/"server-updates"
        self.db=self.data/"runs.db"
        with patch.object(server,"DB",self.db,create=True), patch.dict(os.environ,CSP_LAB_VIEW_PASSWORD="test-only"):
            server.setup()

    def test_release(self):
        with patch.object(updates,"fetch",side_effect=[
            json.dumps(dict(sha=SHA,commit={"message":"fixture"})).encode(),
            b'version = "99.0.0"\n']):
            self.assertEqual(updates.latest(),RELEASE)
        self.assertGreater(updates.version("0.16.0"),updates.version("0.9.9"))
        m=updates.Manager(Mock(),self.db,server.VERSION)
        m.info=dict(RELEASE,available=True)
        with self.assertRaises(ValueError):
            m.request("installUpdate","other")
        with patch.object(updates,"fetch",return_value=b"not a release"):
            with self.assertRaises(zipfile.BadZipFile):
                updates.stage(self.root, RELEASE,False)

    def transition(self,fail):
        with patch.object(updates,"fetch",return_value=archive(fail)):
            target=updates.stage(self.root,RELEASE,False)
        # Stop at the serving loop. Use a fresh interpreter just like a restart.
        script = """
import sys, socketserver
from pathlib import Path
import runpy
u=runpy.run_path(sys.argv[1])
def serve(http):
    assert http.updates.current=='99.0.0'
    assert http.server_address[0]=='127.0.0.1'
    print('ready')
def rollback(path,args):
    assert args[-1]==sys.argv[-1]
    print('rollback')
socketserver.BaseServer.serve_forever=serve
u['transition'].__globals__['launch']=rollback
u['transition'](Path(sys.argv[2]),Path(sys.argv[3]),'99.0.0',['--data',sys.argv[4],'--host','127.0.0.1','--port',sys.argv[5]])
"""
        import socket
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        result=subprocess.run([sys.executable,"-c",script,updates.__file__,self.db,target,self.data,str(port)],
            timeout=25,capture_output=True,env={**os.environ,"CSP_LAB_VIEW_PASSWORD":"test-only"})
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn(b"rollback" if fail else b"ready",result.stdout)
        for path in (self.db,next(self.root.glob("runs-*.db"))):
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM settings").fetchone(),(1,))
        with patch.object(updates,"launch") as launch:
            updates.redirect(self.root,server.VERSION)
            if fail:
                launch.assert_not_called()
            else:
                launch.assert_called_once_with(target,sys.argv[1:])

    def test_history_and_notification(self):
        release=dict(RELEASE,available=True)
        remote={"99.0.0":"latest","98.0.0":"intermediate"}
        with patch.object(updates,"fetch",return_value=json.dumps(remote).encode()):
            history=updates.change_history(server.VERSION,release)
        self.assertEqual([r["version"] for r in history if r["pending"]],list(remote))
        m=updates.Manager(Mock(),self.db,server.VERSION)
        m.next_auto=float("inf")
        self.assertIsNone(m.notice())
        m.info=release
        self.assertEqual(m.notice()["update"],"99.0.0")

    def test_success(self):
        self.transition(False)

    def test_rollback(self):
        self.transition(True)
