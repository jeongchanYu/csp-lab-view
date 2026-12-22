"""Run with python test_csp_lab_view.py."""
import json
import subprocess
import sys
import time
from unittest.mock import patch
import os
import tempfile
import threading
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from csp_lab_view import Run, server


def test_main_script():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app = root / "training"
        app.mkdir()
        (app / "__init__.py").write_text("", encoding="utf-8")
        (app / "model.py").write_text("pass", encoding="utf-8")
        (root / "helper.py").write_text(
            "from csp_lab_view import Run\n"
            "def build():\n"
            "    return Run('entry', url='http://127.0.0.1', password='test-only', "
            "upload_code=True, auto_start=False)\n", encoding="utf-8")
        script = app / "train.py"
        script.write_text(
            "from pathlib import Path\nfrom helper import build\n"
            "run = build()\nassert run.entry_file == Path(__file__).resolve()\n"
            "assert set(run.code_files) == {'train.py','model.py','__init__.py'}\n", encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parent), str(root)]))
        for args in ([str(script)], ["-m", "training.train"]):
            subprocess.run([sys.executable, *args], env=env, cwd=root, check=True, timeout=15)
        print("Main script passed")


def test_server():
    with tempfile.TemporaryDirectory() as tmp:
        server.DB = Path(tmp) / "http.db"
        os.environ["CSP_LAB_VIEW_PASSWORD"] = "1234567"
        try:
            server.setup()
        except SystemExit as error:
            assert "8+" in str(error)
        else:
            raise AssertionError("7 characters accepted")
        os.environ["CSP_LAB_VIEW_PASSWORD"] = "test8pwd"
        server.setup()
        Run("test", url="http://192.0.2.10:8765", password="example-password", auto_start=False)
        with server.Server(("127.0.0.1", 0), server.Handler) as http:
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                exercise("http://127.0.0.1:" + str(http.server_port))
                print("HTTP passed")
            finally:
                http.shutdown()


def exercise(url):
    cookie = ""

    def request(path, data=None):
        req = Request(url+"/api/"+path, None if data is None else json.dumps(data).encode(),
                      {"Content-Type": "application/json", "Cookie": cookie})
        with urlopen(req) as res:
            return json.load(res), res.headers.get("Set-Cookie", "")

    def denied(code, fn):
        try:
            fn()
        except HTTPError as err:
            assert err.code == code
        else:
            raise AssertionError("Request should have failed")

    denied(401, lambda: request("projects"))
    denied(401, lambda: request("summary?project=test"))
    denied(401, lambda: request("points", {}))
    denied(401, lambda: request("log", {}))
    password = os.environ["CSP_LAB_VIEW_PASSWORD"]
    assert "Max-Age" not in request("login", dict(password=password))[1]
    _, header = request("login", dict(password=password, remember=True))
    assert "Max-Age=34560000" in header and "HttpOnly" in header
    assert "; Secure" not in header
    cookie = header.split(";")[0]
    server.setup()
    assert request("projects")[0] == []
    denied(401,lambda:request("training-session",dict(password="bad-password")))

    params = {"lr": 0.01, "window": [512], "shape": (32, 64), "options": {"amp": True}}

    def run(user="A", host="gpu1", project="test"):
        obj = Run(project, "same", user=user, params=params, auto_start=False, url=url, async_upload=False)
        obj.host = host
        return obj

    first = run()
    for epoch in range(4):
        first.log(epoch, {"loss": epoch})
    for obj in (run("B"), run(host="gpu2"), run(project="other")):
        with obj:
            obj.log(0, {"loss": 9})
    with run() as new:
        new.log(2, {"loss": 42})
        new.log(2, {"loss": 43})
    denied(409, lambda: first.log(4, {"loss": 0}))
    denied(409, first.finish)

    def entries():
        return [e for _, e in request("events?project=test&after=0")[0]["rows"]
                if e.get("metrics")]

    data = entries()
    assert len(data) == 6
    data.sort(key=lambda e:e["step"])
    assert [e["metrics"]["loss"] for e in data if e["user"] == "A" and e["host"] == "gpu1"] == [0, 1, 43, 3]
    assert params["window"] == [512] and params["shape"] == (32, 64)
    for event in data:
        saved = event["params"]
        assert saved["lr"] == 0.01 and saved["window"] == "[512]"
        assert json.loads(saved["shape"]) == [32, 64]
        assert json.loads(saved["options"]) == {"amp": True}
    request("delete", dict(project="test", run="same", user="A", host="gpu1"))
    assert len(entries()) == 2
    with run() as again:
        again.log(7, {"loss": 5})
    assert len(entries()) == 3
    ident = dict(project="test", run="same", user="A", host="gpu1")
    path = server.DB.parent / "model.py"
    path.write_text("print('광운대 <script>')", encoding="utf-8")
    script = path.with_name("train.py")
    script.write_text("pass", encoding="utf-8")
    config = path.with_name("config.yaml")
    config.write_text("lr: 0.1", encoding="utf-8")
    folder = path.parent / "extra"
    (folder / "src").mkdir(parents=True)
    (folder / "src" / "model.py").write_text("nested", encoding="utf-8")
    (folder / "icon.bin").write_bytes(b"\0\xff")
    opts = dict(auto_start=False,url=url,user="A",entry_file=script,code_files=[config],code_dirs=[folder])
    assert not Run("test", "same", **opts).code_files
    assert list(Run("test", "same", url=url,auto_start=False,upload_code=True,entry_file=False,
                    code_files=config).code_files)==["files/1/config.yaml"]
    with Run("test", "same", upload_code=True, async_upload=False, **opts) as logged:
        logged.host = "gpu1"
        logged.log(8, {"loss": 4})
    assert request("code", ident)[0] == {
        "model.py":path.read_text(encoding="utf-8"), "train.py":"pass",
        "folders/1/extra/src/model.py":"nested","files/1/config.yaml":"lr: 0.1",
        "folders/1/extra/icon.bin":{"base64":"AP8="}}
    denied(401,lambda:request("login",dict(password="wrong")))
    request("manage",dict(project="test",action="edit",icon=4,color="#BBAACC"))
    request("manage",dict(project="other",action="open"))
    assert request("catalog")[0][0]["name"] == "other"
    request("manage",dict(project="test",action="open"))
    assert request("catalog")[0][0]["icon"] == 4
    request("preference",dict(**ident,kind="color",value="#123456"))
    request("preference",dict(project="test",kind="chart",item="loss",
                              value={"ylog":True,"ymin":0.1,"widgetMin":True}))
    denied(400,lambda:request("preference",dict(project="test",kind="chart",item="loss",
                                                value={"ylog":True,"ymin":0})))
    for kind, item, value in (("size","loss",[2,8]),("order","grid",["loss","val"]),("columns","grid",3)):
        request("preference",dict(project="test",kind=kind,item=item,value=value))
    server.setup()
    cookie = request("login",dict(password=password))[1].split(";")[0]
    rows = request("prefs?project=test")[0]
    assert any(k=="color" and v=="#123456" for k,i,v in rows)
    assert any(k=="chart" and v["ylog"] and v["widgetMin"] for k,i,v in rows)
    assert ["size","loss",[2,8]] in rows
    request("delete", dict(project="test",batch=[ident,dict(ident,user="B")]))
    assert request("code",ident)[0] == {} and len(entries())==1
    request("manage",dict(project="test",action="remove"))
    assert request("prefs?project=test")[0]==[] and entries()==[]
    assert request("projects")[0]==["other"]
    denied(409,lambda:logged._send(step=9,metrics={"loss":0}))
    assert request("projects")[0]==["other"]
    # Exercise four real child interpreters, including one that bypasses atexit.
    env = dict(os.environ,CSP_LAB_VIEW_URL=url, CSP_LAB_VIEW_QUEUE_DIR=str(server.DB.parent / "queue"))
    for run_name, tail, status in [
        ("success","r.log(0, {'loss':1}); r.finish()", "finished"),
        ("exception","raise RuntimeError('test failure')", "failed"),
        ("unfinished","r.log(2, {'loss':1})","stopped"),
        ("killed","assert r.flush();os._exit(13)","running")
    ]:
        src = f"import os;from csp_lab_view import Run;r=Run('processes','{run_name}');"+tail
        proc = subprocess.run([sys.executable,"-c",src],env=env,cwd=Path(__file__).parent,
                              capture_output=True,timeout=20)
        assert proc.returncode == {"exception":1,"killed":13}.get(run_name,0),proc.stderr
        events = request("events?project=processes&after=0")[0]["rows"]
        record = [e for _,e in events if e["run"]==run_name][-1]
        assert record["status"] == status, record
        assert record["created"] <= record["time"]
    with patch("time.time",return_value=time.time()+76):
        assert request("events?project=processes&after=0")[0]["rows"][-1][1]["status"]=="stopped"
    assert {"failed","finished","stopped"} <= {n["status"] for n in request("notices")[0]}
    client = Run("merge", "first", user="dev", url=url, async_upload=False)
    assert client.timeout==30
    client.log(3, {"train/loss":1})
    client.log(3, {"test/loss":2})
    points = [e["metrics"] for _,e in request("events?project=merge&after=0")[0]["rows"] if e["metrics"]]
    assert points == [{"train/loss":1,"test/loss":2}]
    snapshot = request("summary?project=merge")[0]
    header, = snapshot["runs"]
    assert header["lastStep"] == 3 and header["metrics"] == {}
    assert set(header["metricNames"]) == {"train/loss", "test/loss"}
    assert set(request("metric-names?project=merge")[0]) == set(header["metricNames"])
    batch = dict(project="merge",cursor=snapshot["cursor"],runs=[["first","dev",client.host]])
    history, = request("points",batch)[0]
    assert history[0][0] == 3 and history[0][2] == points[0]
    assert request("points",dict(batch,cursor=0))[0] == [[]]
    denied(400,lambda: request("points",dict(batch,runs=batch["runs"]*2)))
    client._transport._session = "expired"  # the next request must fetch a fresh session
    ident = dict(project="merge",run="first",host=client.host,user="dev")
    board = dict(known=["loss"],items=[dict(id="w", title="제목", type="graph",metrics=["loss"],x=0,y=1,w=30,h=15)])
    board["items"][0]["config"] = dict(references=[
        dict(kind="x", value=100, color="#0088ff", style="solid", locked=True),
        dict(kind="y", value=0.2, color="#cc0000", style="dot", width=3),
        dict(kind="max", source=["first", "dev", client.host], metric="train/loss", color="#234567")])
    for invalid in (dict(kind="x",value=-1),dict(kind="min",source=[]),dict(kind="y",value=1,width=6)):
        denied(400, lambda: request("preference",dict(project="merge",kind="chart",item="loss",
               value=dict(references=[dict(color="#123456",**invalid)]))))
    request("preference",dict(**ident,kind="detail",value=board))
    request("preference",dict(project="merge",kind="dashboard",item="main",value=board))
    denied(409,lambda:request("manage",dict(project="merge",action="edit",newName="other",icon=0,color="#123456")))
    request("manage",dict(**ident,action="renameRun",newName="second",newUser="usr",newHost="gpu-edited",params={"lr":0.01,"removed":1}))
    # The detail editor changes only parameters, preserving the run identity.
    request("manage",dict(project="merge",run="second",user="usr",host="gpu-edited",
                          action="renameRun",newName="second",params={"lr":0.03,"test":True}))
    request("manage",dict(project="merge",action="edit",newName="renamed",icon=0,color="#123456"))
    client.log(3, {"train/loss":4})
    for invalid in ("bad", "running", None):
        try:
            client.finish(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid status accepted")
    with patch.object(client, "_send", side_effect=TimeoutError):
        try:
            client.finish()
        except TimeoutError:
            pass
        else:
            raise AssertionError("finish not retried")
    assert client.finish() == 1
    assert client.finish() is None
    events = request("events?project=renamed&after=0")[0]["rows"]
    assert [e["metrics"] for _,e in events if e["metrics"]] == [{"train/loss":4,"test/loss":2}]
    assert all((e["run"],e["user"],e["host"],e["params"])==("second","usr","gpu-edited",{"lr":0.03,"test":True}) for _,e in events)
    assert any(k=="detail" and "second" in item for k,item,_ in request("prefs?project=renamed")[0])
    saved = [v["items"][0]["config"]["references"] for k,i,v in request("prefs?project=renamed")[0]
             if k in ("detail","dashboard")]
    assert len(saved)==2
    for refs in saved:
        assert refs[0]["value"]==100 and refs[0]["locked"] and refs[0]["style"]=="solid"
        assert refs[1]["value"]==0.2 and refs[1]["width"]==3
        assert refs[2]["source"]==["second","usr","gpu-edited"]
    assert all(v["items"][0]["title"]=="제목" for k,i,v in request("prefs?project=renamed")[0] if k in ("detail","dashboard"))
    assert events[-1][1]["status"] == "finished"
    edited = dict(project="renamed", run="second", user="usr", host="gpu-edited")
    edit = dict(**edited, action="editMetric", metric="test/loss", step=3, previous=2, value=0.123)
    request("manage", edit)
    denied(409, lambda: request("manage", edit))
    denied(404, lambda: request("manage", dict(edit, step=4)))
    denied(404, lambda: request("manage", dict(edit, metric="unknown")))
    denied(400, lambda: request("manage", dict(edit, value=float("inf"))))
    denied(400, lambda: request("manage", dict(**edited, action="renameRun",newName="other",status="bad")))
    for status in ("failed", "running", "stopped", "finished"):
        request("manage",dict(**edited,action="renameRun",newName="second",status=status))
        after = request("events?project=renamed&after=0")[0]["rows"]
        assert after[-1][1]["status"]==status
        assert after[0][1]["metrics"]=={"train/loss":4, "test/loss":0.123}
        assert after[0][1]["time"]==events[0][1]["time"]
    request("demo",{})
    assert any(p["count"]==100 for p in request("catalog")[0])
    assert "Vision Models" not in request("projects")[0]
    from urllib.parse import quote
    prefs = request("prefs?project="+quote("100 Runs - 샘플"))[0]
    assert len(next(v for k,i,v in prefs if k=="sampleHidden"))==96
    shown = next(v for k,i,v in prefs if k=="sampleVisible")
    assert sorted(row[0][-3:] for row in shown) == ["097","098","099","100"]
    assert "minsu" in request("notice-users")[0]
    demo = dict(project="100 Runs - 샘플",run="ResNet-50 · 001",user="minsu",host="gpu-01")
    assert "results/metrics.csv" in request("code",demo)[0]
    request("preference",dict(**demo,kind="overlay",value={"test/loss":"#123abc"}))
    request("preference",dict(**demo,kind="widgetMax",item="train/loss",value=[323,204]))
    request("remove-projects",dict(projects=["processes","renamed","100 Runs - 샘플"]))
    request("demo",{})
    assert request("projects")[0]==["other"]
    request("logout", {})
    denied(401, lambda: request("projects"))
    print("PASS")


if __name__ == "__main__":
    test_main_script()
    test_server()
