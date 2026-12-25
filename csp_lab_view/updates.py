"""Install a pinned server-only snapshot. The original Python environment stays intact."""
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from contextlib import closing
from pathlib import Path
from urllib.request import Request, urlopen

REPO = "jeongchanYu/csp-lab-view"
BASE = Path(__file__).resolve().parents[1]
LIMIT = 32 * 1024 * 1024


def version(text):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", text):
        raise ValueError("Invalid version")
    return tuple(map(int, text.split(".")))


def fetch(url):
    req = Request(url, headers={"User-Agent": "CSP-Lab-View-updater"})
    with urlopen(req, timeout=25) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected redirect")
        data = response.read(LIMIT+1)
        if len(data) > LIMIT:
            raise ValueError("Update too large")
        return data


def latest():
    commit = json.loads(fetch(f"https://api.github.com/repos/{REPO}/commits/main"))
    sha = commit["sha"]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Invalid commit")
    config = fetch(f"https://raw.githubusercontent.com/{REPO}/{sha}/pyproject.toml").decode()
    match = re.search(r'^version\s*=\s*"([0-9.]+)"', config, re.M)
    if not match:
        raise ValueError("Missing version")
    version(match[1])
    return dict(sha=sha, latest=match[1], notes=commit["commit"]["message"][:1000])


def stage(root, release, terminal):
    sha = release["sha"]
    archive = fetch(f"https://codeload.github.com/{REPO}/zip/{sha}")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    prefix = f"csp-lab-view-{sha}/csp_lab_view/"
    with tempfile.TemporaryDirectory(dir=root) as tmp, zipfile.ZipFile(io.BytesIO(archive)) as z:
        package = Path(tmp)/"csp_lab_view"
        total = 0
        for member in z.infolist():
            if not member.filename.startswith(prefix) or member.is_dir():
                continue
            name = member.filename[len(prefix):]
            if not re.fullmatch(r"(?:vendor/)?[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", name):
                raise ValueError("Unexpected package path")
            total += member.file_size
            if total > LIMIT:
                raise ValueError("Package too large")
            dest = package/name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("xb") as f:
                f.write(z.read(member))
        for name in ("__init__.py","index.html","header.js","admin.html","updates.py","terminal.js","server.py"):
            if not (package/name).is_file():
                raise ValueError("Incomplete package")
        check = """import sys
sys.path.insert(0,sys.argv[1])
from csp_lab_view import server
if server.VERSION != sys.argv[2]: raise ValueError("Version mismatch")
if sys.argv[3] == '1': import csp_lab_view.terminal
"""
        subprocess.run([sys.executable,"-c",check,tmp,release["latest"],str(int(terminal))],
                       check=True,timeout=40,stdin=subprocess.DEVNULL)
        dest = root/(sha+"-"+os.urandom(4).hex())
        Path(tmp).rename(dest)
        return dest


def read_state(root):
    file = root/"state.json"
    return json.loads(file.read_text(encoding="utf8")) if file.exists() else {}


def write_state(root, data):
    tmp = root/"state.tmp"
    tmp.write_text(json.dumps(data),encoding="utf8")
    tmp.replace(root/"state.json")


def launch(path, args):
    boot = "import sys;sys.path.insert(0,sys.argv.pop(1));from csp_lab_view.server import main;main()"
    os.execv(sys.executable,[sys.executable,"-c",boot,str(path),*args])


def redirect(root, current):
    active = read_state(root)
    if version(active.get("version","0.0.0")) > version(current):
        folder = active["folder"]
        if not re.fullmatch("[a-f0-9]{40}-[a-f0-9]{8}",folder):
            raise ValueError("Invalid release folder")
        target = root/folder
        if target != BASE and (target/"csp_lab_view/server.py").is_file():
            launch(target,sys.argv[1:])


def copy_db(src, dest):
    with closing(sqlite3.connect(src)) as db, closing(sqlite3.connect(dest)) as output:
        db.backup(output)
        if output.execute("PRAGMA quick_check").fetchone()!=("ok",):
            raise RuntimeError("Database verification failed")


def change_history(current, release=None):
    records=json.loads(Path(__file__).with_name("changes.json").read_text(encoding="utf8"))
    if release and release.get("available"):
        try:
            remote=json.loads(fetch(f"https://raw.githubusercontent.com/{REPO}/{release['sha']}/csp_lab_view/changes.json"))
            for v,note in remote.items():
                if version(current)<version(v)<=version(release["latest"]) and isinstance(note,str):
                    records[v]=note[:2000]
        except (OSError,ValueError,TypeError,AttributeError):
            pass
        records.setdefault(release["latest"],release["notes"])
    return [dict(version=v,notes=records[v],pending=version(v)>version(current))
            for v in sorted(records,key=version,reverse=True)]


class Manager:
    def __init__(self, server, db, current):
        self.server, self.db, self.current = server, db.resolve(), current
        self.root = self.db.parent/"server-updates"
        self.lock = threading.Lock()
        self.info = {}
        self.busy = False
        self.history=change_history(current)
        self.next_auto = 0
        self.next_check = 0
        self.restart = None
        self.state = read_state(self.root)
        self.message = self.state.get("message","")

    def status(self):
        return dict(**self.info, history=self.history, busy=self.busy, message=self.message,
                    installed=self.state.get("installed"), current=self.current)

    def notice(self):
        if time.monotonic()>=self.next_auto:
            self.request("checkUpdate")
        info=self.info
        if info.get("available"):
            return dict(id="update-"+info["latest"], update=info["latest"], time=0)

    def request(self, action, sha=None):
        with self.lock:
            if self.busy:
                return self.status()
            if action=="checkUpdate":
                if time.monotonic()<self.next_check:
                    return self.status()
                self.next_check=time.monotonic()+15
                self.next_auto=time.monotonic()+3*3600
                self.message="GitHub에서 버전을 확인하고 있습니다."
            elif action=="installUpdate":
                if not sha or sha!=self.info.get("sha") or not self.info.get("available"):
                    raise ValueError("Check the version first")
                self.message="새 버전을 내려받아 검사하고 있습니다."
            else:
                raise ValueError
            self.busy=True
            threading.Thread(target=self.work,args=(action,),daemon=True).start()
            return self.status()

    def work(self, action):
        try:
            if action=="checkUpdate":
                release=latest()
                release["available"]=version(release["latest"])>version(self.current)
                self.history=change_history(self.current, release)
                self.info=release
                self.message="업데이트할 수 있습니다." if release["available"] else "최신 버전입니다."
            else:
                target=stage(self.root,self.info,self.server.terminal_enabled)
                self.restart=target
                self.message="DB 백업 및 서버 재시작을 준비하고 있습니다."
                self.server.shutdown()
                return
        except Exception:
            traceback.print_exc()
            self.message=("GitHub 조회 실패 · 네트워크와 요청 제한을 확인하세요." if action=="checkUpdate"
                          else "업데이트 준비 실패 · 기존 서버를 유지합니다. 서버 로그를 확인하세요.")
        self.busy=False

    def replace(self):
        # Start with a clean interpreter and no open database writers or SSH sockets.
        os.execv(sys.executable,[sys.executable,str(Path(__file__).resolve()),str(self.db),
                                str(self.restart),self.info["latest"],*sys.argv[1:]])


def transition(db, target, new_version, args):
    root = db.parent/"server-updates"
    state = read_state(root)
    backup = root/("runs-"+time.strftime("%Y%m%d-%H%M%S")+"-"+os.urandom(3).hex()+".db")
    ready = copied = False

    def started():
        nonlocal ready
        write_state(root,dict(version=new_version,folder=target.name,installed=int(time.time()),
                              message="업데이트 완료 · 백업 "+backup.name))
        ready=True

    try:
        copy_db(db,backup)
        copied=True
        sys.path.insert(0,str(target))
        sys.argv=[sys.argv[0],*args]
        from csp_lab_view import server
        if server.VERSION!=new_version:
            raise ValueError("Unexpected server version")
        server.main(on_ready=started)
        if not ready:
            raise RuntimeError("Server did not start")
    except (Exception,SystemExit):
        if ready:
            raise
        traceback.print_exc()
        if copied:
            copy_db(backup,db)
        state["message"]="업데이트 실패 · 이전 버전으로 복구했습니다. 서버 로그를 확인하세요."
        try:
            write_state(root,state)
        except OSError:
            traceback.print_exc()
        launch(BASE,args)


if __name__=="__main__":
    transition(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3],sys.argv[4:])
