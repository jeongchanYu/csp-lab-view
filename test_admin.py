"""Isolated integration tests for administration and persistent execution history."""
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from csp_lab_view import server, history


class AdminTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"runs.db"
        env = patch.dict(os.environ, CSP_LAB_VIEW_PASSWORD="local-test")
        env.start()
        self.addCleanup(env.stop)
        server.DB = self.path
        server.setup()
        self.http = server.Server(("127.0.0.1",0),server.Handler)
        self.addCleanup(self.http.server_close)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        self.addCleanup(self.http.shutdown)
        self.cookie = self.token = ""
        self.post("login",password="local-test")
        self.assertDenied(403,lambda:self.admin("storage"))
        self.token = self.post("admin/login",password="local-test")["token"]

    def post(self,path,**data):
        url = f"http://127.0.0.1:{self.http.server_port}/api/{path}"
        req = Request(url,json.dumps(data).encode(),{"Content-Type":"application/json",
                      "Cookie":self.cookie,"X-Admin":self.token})
        with urlopen(req,timeout=10) as res:
            if path=="login":
                self.cookie = res.headers["Set-Cookie"].split(";")[0]
            return res.read() if data.get("action")=="backup" else json.load(res)

    def admin(self,action,**extra):
        return self.post("admin",action=action,**extra)

    def snapshot(self):
        return self.admin("snapshot",start=0,end=int(time.time()*1000)+5000)

    def assertDenied(self,code,fn):
        with self.assertRaises(HTTPError) as exc:
            fn()
        self.assertEqual(exc.exception.code,code)

    def test_history(self):
        ident = dict(project="p",run="r",user="u",host="h")
        self.post("demo")
        self.assertEqual(self.snapshot()["history"],[])
        for i in range(2):
            self.post("log",**ident,source=str(i),start=True,begin=True)
            self.post("log",**ident,source=str(i),step=4,metrics={"a":1})
            self.post("log",**ident,source=str(i),step=4,metrics={"b":2})
            time.sleep(.02)
            self.post("log",**ident,source=str(i),status="finished")
        self.post("manage",**ident,action="renameRun",newName="next",newUser="u2",newHost="h2")
        self.post("delete",project="p",run="next",user="u2",host="h2")
        self.post("log",**ident,source="third",start=True,begin=True)
        self.post("remove-projects",projects=["p"])
        rows = self.snapshot()["history"]
        self.assertEqual(len(rows),3)
        self.assertEqual([row[6] for row in rows],["finished","finished","stopped"])
        self.assertEqual([row[2:4] for row in rows],[["u","h"],["u2","h2"],["u","h"]])
        self.assertGreaterEqual(sum(row[9]-row[8] for row in rows),40)
        server.setup()
        self.assertEqual(rows,self.snapshot()["history"])
        self.admin("resetStats")
        server.setup()
        self.assertEqual(self.snapshot()["history"],[])

    def test_migration_and_gap(self):
        self.post("log",project="old",run="r",source="one",start=True,begin=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            history.reset(db)
            db.execute("DELETE FROM current_execution")
            db.execute("DELETE FROM spans")
            db.execute("DELETE FROM executions")
            db.execute("DELETE FROM flags WHERE key='executionHistory1'")
            db.execute("UPDATE created SET stamp=1000")
            db.execute("UPDATE latest SET stamp=10000")
        server.setup()
        server.setup()
        rows = self.snapshot()["history"]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0][6:],["stopped",1,1000,10000])
        self.post("log",project="old",run="r",source="one",heartbeat=True)
        rows = self.snapshot()["history"]
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0][0],rows[1][0])
        self.assertEqual(sum(row[9]-row[8] for row in rows),9000)

    def test_security(self):
        data = self.snapshot()
        self.assertEqual(len(data["devices"]),1)
        self.assertNotIn(self.cookie.split("=")[1],json.dumps(data))
        self.assertNotIn("local-test",json.dumps(data))
        target = self.path.with_name("backup.db")
        target.write_bytes(self.admin("backup"))
        with closing(sqlite3.connect(target)) as db:
            for table in ("sessions","training_sessions","grants","settings"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)
        self.admin("ip",ip="192.0.2.1",policy="deny")
        self.assertDenied(400,lambda:self.admin("ip",ip="127.0.0.1",policy="deny"))
        cfg = data["config"]
        cfg["rules"][0]=[1,60]
        self.admin("policy",config=cfg)
        self.assertDenied(401,lambda:self.post("login",password="wrong"))
        self.assertDenied(429,lambda:self.post("login",password="local-test"))
        self.assertEqual(self.snapshot()["audit"][0][4],"blocked")
        self.admin("ip",ip="127.0.0.1",policy="")
        self.post("training-session",password="local-test")
        self.assertEqual(len(self.snapshot()["devices"]),2)
        self.admin("revoke",id="others")
        self.assertEqual(len(self.snapshot()["devices"]),1)
        self.admin("password",newPassword="other-test")
        self.assertDenied(403,self.snapshot)
        self.post("login",password="other-test")
        self.assertDenied(403,self.snapshot)


if __name__=="__main__":
    unittest.main()
