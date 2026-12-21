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
        self.cookie = ""
        self.assertDenied(401,lambda:self.admin("storage"))
        self.post("login",password="local-test")
        self.assertEqual(self.admin("storage"),[])

    def post(self,path,**data):
        url = f"http://127.0.0.1:{self.http.server_port}/api/{path}"
        req = Request(url,json.dumps(data).encode(),{"Content-Type":"application/json",
                      "Cookie":self.cookie})
        with urlopen(req,timeout=10) as res:
            if path=="login":
                self.cookie = res.headers["Set-Cookie"].split(";")[0]
            return res.read() if data.get("action")=="backup" else json.load(res)

    def get(self,path):
        req = Request(f"http://127.0.0.1:{self.http.server_port}/api/{path}",headers={"Cookie":self.cookie})
        with urlopen(req,timeout=10) as res:
            return json.load(res)

    def test_notifications(self):
        for i in range(5):
            self.assertDenied(401,lambda:self.post("login",password="invalid"))
        alerts = self.get("notices")
        self.assertEqual([a["status"] for a in alerts],["auto_block","login_failures"])
        self.assertEqual([a["count"] for a in alerts],[5,3])
        self.assertTrue(all(a["security"] for a in alerts))
        self.admin("clearAudit")
        self.assertEqual(self.get("notices"),[])
        self.post("logout")
        self.assertDenied(401,self.snapshot)

    def test_notice_filters(self):
        from urllib.parse import urlencode
        with closing(sqlite3.connect(self.path)) as db, db:
            def add(project,user):
                db.execute("INSERT INTO notices(project,run,status,stamp) VALUES(?,?,?,?)",
                           (project,json.dumps(["r",user,"pc"]),"finished",int(time.time()*1000)))
            add("실험: A","kim+test")
            add("실험: A","lee")
            for i in range(105):
                add("other","park")
            server.admin.security_notice(db,"192.0.2.10","login_failures",3)
        def filtered(scope):
            return self.get("notices?"+urlencode(dict(scope=scope)))
        self.assertEqual(len(self.get("notices")),100)
        rows=filtered("project:실험: A")
        self.assertTrue(rows[0]["security"])
        self.assertEqual([row["run"][1] for row in rows[1:]],["lee","kim+test"])
        self.assertEqual(filtered("user:kim+test"),[rows[0],rows[2]])
        self.assertEqual(filtered("project:missing"),[rows[0]])
        self.assertDenied(400,lambda:filtered("unknown:other"))

    def test_rate_notice(self):
        from csp_lab_view import admin
        with closing(sqlite3.connect(self.path)) as db, db:
            cfg = admin.config(db)
            cfg["limit"]=60
            admin.change(db,dict(action="policy",config=cfg),"127.0.0.1","")
            db.commit()
            with patch.dict(admin.windows,{},clear=True), patch.object(admin.time,"time",return_value=time.time()):
                for cycle in range(2):
                    admin.windows.clear()
                    for i in range(60):
                        self.assertTrue(admin.allow(db,"192.0.2.4"))
                    self.assertFalse(admin.allow(db,"192.0.2.4"))
            self.assertEqual(db.execute("SELECT count(*) FROM notices WHERE status='rate'").fetchone()[0],1)

    def test_manual(self):
        self.post("project",project="p")
        target = dict(project="p",user="kim",host="pc",run="manual")
        self.post("manage",**target,action="createRun",params={"lr":0.1})
        self.assertDenied(409,lambda:self.post("manage",**target,action="createRun"))
        def add(selected,**values):
            preview = self.post("manage",**target,**values,action="previewMetrics")
            return self.post("manage",**target,**values,action="importMetrics",
                             selected=selected,preview=preview["preview"])["saved"]
        self.assertEqual(add(["loss"],step=0,value=1,metric="loss"),1)
        csv="\ufeffepoch,loss,accuracy,note\n0,,0.7,x\n1,2,0.9,y\n"
        self.assertEqual(add(["loss","accuracy"],csv=csv),3)
        preview = self.post("manage",**target,csv=csv,action="previewMetrics")
        self.assertEqual(preview["columns"][1]["overwrites"],2)
        add(["accuracy"],step=1,metric="accuracy",value=.8)
        self.assertDenied(409,lambda:self.post("manage",**target,csv=csv,action="importMetrics",
                          selected=["accuracy"],preview=preview["preview"]))
        self.assertDenied(400,lambda:add(["loss"],csv="epoch,loss\n1,3\n1,4"))
        self.assertDenied(400,lambda:add(["note"],csv=csv))
        self.post("manage",**target,action="editMetric",step=1,metric="loss",previous=2,value=4)
        points = {r["step"]:r["metrics"] for i,r in self.get("events?project=p&after=0")["rows"] if r["metrics"]}
        self.assertEqual(points,{0:{"loss":1,"accuracy":.7},1:{"loss":4,"accuracy":.8}})
        self.assertFalse(self.snapshot()["history"])
        self.post("log",**target,source="training",begin=True,start=True,code_files={"train.py":"pass"})
        self.assertEqual(add(["extra"],csv="epoch,extra\n0,10\n2,20"),2)
        version = self.post("code",**target,versioned=True)["version"]
        self.assertDenied(400,lambda:self.post("upload-code",**target,version=version,files={"../x":"y"}))
        self.assertDenied(409,lambda:self.post("upload-code",**target,version=version,files={"train.py":"x"}))
        self.post("upload-code",**target,version=version,files={"src/a.py":"x"})
        self.assertDenied(409,lambda:self.post("upload-code",**target,version=version,files={"x":"y"}))
        self.assertEqual(self.post("code",**target),{"train.py":"pass","src/a.py":"x"})
        self.post("log",**target,source="training",step=2,metrics={"test":.6})
        rows=self.get("events?project=p&after=0")["rows"]
        self.assertEqual(rows[-1][1]["metrics"],{"extra":20,"test":.6})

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
            for table in ("sessions","training_sessions","settings"):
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
        self.assertEqual(sum(d["current"] for d in self.snapshot()["devices"]),1)
        self.post("login",password="other-test")
        self.assertEqual(sum(d["current"] for d in self.snapshot()["devices"]),1)


if __name__=="__main__":
    unittest.main()
