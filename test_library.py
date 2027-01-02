"""Exercise the run library on an isolated server."""
import io
import json
import sqlite3
import unittest
import zipfile
from contextlib import closing
from urllib.request import Request,urlopen

import test_admin


class LibraryTest(unittest.TestCase):
    setUp=test_admin.AdminTest.setUp
    get=test_admin.AdminTest.get
    post=test_admin.AdminTest.post
    admin=test_admin.AdminTest.admin
    assertDenied=test_admin.AdminTest.assertDenied
    snapshot=test_admin.AdminTest.snapshot

    def seed(self):
        self.pair=dict(project="p",run="baseline",user="a",host="gpu")
        self.post("project",project="dest")
        for i in range(4):
            self.post("log",**self.pair,source="training",start=i==0,metrics={"loss":10-i,"acc":i},step=i,
                      params={"lr":0.1},code_files={"src/train.py":"print(1)","readme.txt":"hello"})
        self.post("log",**self.pair,source="training",params={"lr":0.1},status="finished")

    def act(self,action,**extra):
        return self.post("library",**self.pair,action=action,**extra)

    def files(self):
        return self.post("code",**self.pair,versioned=True)

    def archive(self,action,**extra):
        req=Request(f"http://127.0.0.1:{self.http.server_port}/api/library",
                    json.dumps(dict(**self.pair,action=action,**extra)).encode(),
                    {"Content-Type":"application/json","Cookie":self.cookie})
        with urlopen(req,timeout=10) as response:
            return zipfile.ZipFile(io.BytesIO(response.read()))

    def points(self):
        data=self.get("events?project="+self.pair["project"]+"&after=0")
        return {r["step"]:r["metrics"] for _,r in data["rows"] if r.get("metrics") and r["run"]==self.pair["run"]}

    def restore(self):
        item=self.admin("trash")["entries"][0]
        self.admin("restore",id=item["id"])

    def test_metrics(self):
        self.seed()
        start=self.points()
        self.act("deleteMetrics",metric="loss",steps=[0,2],count=2)
        self.assertEqual(self.points()[0],{"acc":0})
        self.restore()
        self.assertEqual(self.points(),start)
        self.act("deleteMetrics",metric=None,low=1,high=2,count=4)
        self.assertEqual(sorted(self.points()),[0,3])
        self.restore()
        self.assertEqual(self.points(),start)
        self.act("copyMetric",metric="loss",target="other")
        self.assertDenied(409,lambda:self.act("renameMetric",metric="other",target="loss"))
        self.act("cells",edits=[dict(metric="other",value=2,previous=10,step=0),dict(metric="new",previous=None,value=12,step=1)])
        self.assertEqual(self.points()[0]["other"],2)
        self.assertDenied(409,lambda:self.act("cells",edits=[dict(metric="other",value=3,previous=2,step=0),dict(metric="loss",previous=25,value=12,step=1)]))
        self.assertEqual(self.points()[0]["other"],2)
        board=dict(known=["loss"],items=[dict(id="x",type="max",metrics=["loss"],x=0,y=0,w=3,h=4,colors={"loss":"#123456"})])
        for kind in ("detail","dashboard"):
            self.post("preference",**self.pair,kind=kind,item="main",value=board)
        self.act("renameMetric",metric="loss",target="train/loss")
        for k,_,v in self.get("prefs?project=p"):
            if k in ("detail","dashboard"):
                self.assertEqual(v["items"][0]["metrics"],["train/loss"])
                self.assertIn("train/loss",v["items"][0]["colors"])
        self.assertEqual(len(self.points()),4)
        before=self.points()
        self.act("deleteMetrics",metric=None,count=13)
        self.assertEqual(self.points(),{})
        self.restore()
        self.assertEqual(self.points(),before)
        self.assertTrue(self.act("changes"))

    def test_files(self):
        self.seed()
        def change(action,**extra):
            self.act(action,version=self.files()["version"],**extra)
        change("deleteFiles",paths=["src/train.py"])
        self.assertIn("src",self.files()["dirs"])
        self.restore()
        change("folder",target="empty")
        change("fileMove",source="src/",target="empty/lib")
        change("fileMove",source="empty/lib/train.py",target="empty/lib/main.py")
        self.assertEqual(self.files()["files"]["empty/lib/main.py"],"print(1)")
        with self.archive("zip",paths=["empty/"]) as archive:
            self.assertNotIn("readme.txt",archive.namelist())
            self.assertEqual(archive.read("empty/lib/main.py"),b"print(1)")
        with self.archive("export") as archive:
            self.assertIn("code/readme.txt",archive.namelist())
            self.assertIn(b"epoch",archive.read("metrics.csv"))
            self.assertEqual(json.loads(archive.read("params.json")),{"lr":0.1})
        change("deleteFiles",paths=["empty/"])
        self.assertEqual(self.files()["files"],{"readme.txt":"hello"})
        self.restore()
        self.assertEqual(len(self.files()["files"]),2)
        change("deleteFiles",paths=None)
        self.assertFalse(self.files()["files"])
        self.restore()
        self.assertEqual(len(self.files()["files"]),2)
        self.assertDenied(409,lambda:change("fileMove",source="readme.txt",target="../out"))

    def test_extended_run_colors(self):
        from csp_lab_view.server import PALETTE, next_run_color
        self.assertNotEqual(next_run_color({"#1f77b5":None}),PALETTE[0])
        recent = {}
        for _ in range(126):
            shade = next_run_color(recent)
            self.assertRegex(shade,r"^#[0-9a-f]{6}$")
            self.assertNotIn(shade,recent)
            recent = {shade:None,**recent}

    def test_project_run_colors(self):
        from csp_lab_view.server import PALETTE
        self.seed()
        def colors(project="p"):
            return {json.loads(i)[0]:v for k,i,v in self.get("prefs?project="+project) if k=="color"}
        def create(run,project="p"):
            self.post("manage",**dict(self.pair,project=project,run=run),action="createRun")
        create("second")
        self.act("duplicate",target="p",newName="third",metrics=True,params=False,files=False)
        self.assertEqual(colors(),dict(baseline=PALETTE[0],second=PALETTE[1],third=PALETTE[2]))
        self.post("delete",**dict(self.pair,run="second"))
        self.post("log",**dict(self.pair,run="fourth"),source="training",start=True,step=0,metrics={"loss":2})
        self.assertEqual(colors()["fourth"],PALETTE[1])
        for i in range(3,10):
            create(str(i))
        self.assertEqual(set(colors().values()),set(PALETTE))
        create("repeat")
        self.assertNotIn(colors()["repeat"],PALETTE)
        create("next")
        self.assertEqual(len(set(colors().values())),12)
        create("independent","dest")
        self.assertEqual(colors("dest")["independent"],PALETTE[0])
        self.post("preference",**self.pair,kind="color",value="#ABCDEF")
        self.post("log",**self.pair,source="training",start=True,step=0,metrics={"loss":5})
        self.assertEqual(colors()["baseline"],"#ABCDEF")

    def test_shared_pins(self):
        self.seed()
        def pins(project="p"):
            return {tuple(json.loads(i)):v for k,i,v in self.get("prefs?project="+project) if k=="pin"}
        key=("baseline","a","gpu")
        old=dict(project="p",runs=[key,("missing","a","gpu")])
        self.post("import-pins",**old)
        self.assertEqual(pins(),{key:True})
        self.post("preference",**self.pair,kind="pin",value=False)
        self.post("import-pins",**old)
        self.assertEqual(pins(),{key:False})
        self.assertDenied(400,lambda:self.post("preference",**self.pair,kind="pin",value="false"))
        self.post("preference",**self.pair,kind="pin",value=True)
        self.post("manage",**self.pair,action="renameRun",newName="renamed")
        self.pair["run"]="renamed"
        expected={("renamed","a","gpu"):True}
        self.assertEqual(pins(),expected)
        self.act("move",target="dest")
        self.pair["project"]="dest"
        self.assertEqual(pins(),{})
        self.assertEqual(pins("dest"),expected)
        self.post("delete",**self.pair)
        self.assertEqual(pins("dest"),{})
        self.restore()
        self.assertEqual(pins("dest"),expected)

    def test_presets(self):
        self.seed()
        def presets(action,kind="preset",project="p",**fields):
            return self.post("presets",project=project,kind=kind,action=action,**fields)
        view=dict(axis=1,smoothing=20,sync=False,hoverValues="source")
        value=dict(items=[dict(id="first",type="max",order="raw-desc",metrics=["loss"],x=0,y=0,w=20,h=10)],known=["loss"],view=view)
        presets("save",name="Test",value=value)
        self.assertDenied(409,lambda:presets("save",name="Test",value=value))
        self.assertEqual(presets("list"),["Test"])
        self.assertEqual(presets("list",kind="runPreset"),[])
        self.assertEqual(presets("list",project="dest"),[])
        presets("rename",name="Test",next="New")
        self.assertEqual(presets("load",name="New")["view"],view)
        self.assertEqual(presets("load",name="New")["items"][0]["order"],"raw-desc")
        updated=dict(value,view=dict(view,smoothing=55))
        presets("save",name="New",value=updated,overwrite=True)
        self.assertEqual(presets("load",name="New")["view"],updated["view"])
        self.assertEqual(presets("list"),["New"])
        presets("delete",name="New")
        self.assertDenied(409,lambda:presets("save",name="New",value=value,overwrite=True))
        self.assertEqual(presets("list"),[])

    def test_batch_lock(self):
        self.seed()
        self.act("duplicate",target="p",newName="copy",metrics=True,params=False,files=False)
        copy=dict(self.pair,run="copy")
        self.act("lock",locked=True)
        def batch(locked,*rows):
            return self.post("library",project="p",action="lock",locked=locked,batch=list(rows))
        before=self.act("changes")
        self.assertEqual(batch(True,self.pair,copy)["changed"],1)
        self.assertEqual(self.act("changes"),before)
        self.assertDenied(409,lambda:self.post("delete",**copy))
        self.assertDenied(409,lambda:batch(False,copy,dict(copy,run="missing")))
        self.assertDenied(409,lambda:self.post("delete",**copy))
        self.assertEqual(batch(False,self.pair,copy)["changed"],2)
        self.assertEqual(batch(False,self.pair,copy)["changed"],0)
        self.post("delete",project="p",batch=[self.pair,copy])

    def test_transfer_lock_restore(self):
        self.seed()
        self.act("notes",note="memo",tags=["best"])
        self.act("lock",locked=True)
        self.assertDenied(409,lambda:self.post("remove-projects",projects=["dest","p"]))
        self.assertIn("dest",self.get("projects"))
        self.assertDenied(409,lambda:self.post("delete",**self.pair))
        self.assertDenied(409,lambda:self.post("log",**self.pair,start=True,begin=True,source="other"))
        self.assertDenied(409,lambda:self.act("deleteMetrics",metric=None,count=8))
        self.assertDenied(409,lambda:self.post("manage",**self.pair,action="editMetric",metric="loss",value=4,previous=10,step=0))
        self.act("duplicate",target="p",newName="copy",metrics=True,params=False,files=False)
        self.assertFalse(self.post("code",**dict(self.pair,run="copy")))
        self.act("lock",locked=False)
        self.act("move",target="dest")
        self.post("log",**self.pair,source="training",step=4,metrics={"loss":6})
        self.pair["project"]="dest"
        self.assertEqual(self.points()[4]["loss"],6)
        self.assertEqual(len(self.snapshot()["history"]),1)
        self.post("delete",**self.pair)
        self.restore()
        self.assertEqual(len(self.points()),5)
        self.post("remove-projects",projects=["dest"])
        self.restore()
        self.assertEqual(len(self.points()),5)
        self.assertEqual(len(self.snapshot()["history"]),1)
        self.assertTrue(any(k=="metadata" and v["tags"]==["best"] for k,_,v in self.get("prefs?project=dest")))
        self.assertEqual(len(self.files()["files"]),2)

    def test_expiration_conflict(self):
        self.seed()
        self.act("deleteMetrics",metric="acc",count=4)
        self.post("log",**self.pair,source="training",step=2,metrics={"acc":55})
        self.assertDenied(409,self.restore)
        self.assertNotIn("acc",self.points()[0])
        self.assertEqual(self.points()[2]["acc"],55)
        self.assertEqual(self.admin("trash")["days"],30)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("UPDATE trash SET stamp=stamp-172800")
        self.admin("retention",days=1)
        self.assertEqual(self.admin("trash")["entries"],[])


if __name__=="__main__":
    unittest.main()
