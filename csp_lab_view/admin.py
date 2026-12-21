"""Dashboard administration. A short-lived grant is bound to the browser session."""
import hashlib
import ipaddress
import json
import platform
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from . import history

START = time.time()
DEFAULT = {"days":90, "rules":[[5,60],[10,600],[20,3600],[30,86400]], "limit":1200}
guard = threading.Lock()
windows = {}
requests = deque()
errors = deque(maxlen=30)
last_cleanup = 0
auth_slots = threading.BoundedSemaphore(4)


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, stamp INTEGER,ip TEXT,kind TEXT,agent TEXT,result TEXT);
    CREATE INDEX IF NOT EXISTS audit_time ON audit(stamp);
    CREATE TABLE IF NOT EXISTS access(ip TEXT PRIMARY KEY,policy TEXT,fails INTEGER,until INTEGER,last INTEGER);
    CREATE TABLE IF NOT EXISTS devices(key TEXT PRIMARY KEY,kind TEXT,ip TEXT,agent TEXT,created INTEGER,seen INTEGER);
    DROP TABLE IF EXISTS grants;
    CREATE INDEX IF NOT EXISTS security_notices ON notices(status,stamp) WHERE project='';
    CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY,config TEXT);
    CREATE TABLE IF NOT EXISTS traffic(hour INTEGER PRIMARY KEY,bytes INTEGER);
    """)
    db.execute("INSERT OR IGNORE INTO policy VALUES(1,?)",(json.dumps(DEFAULT),))
    cleanup(db, int(time.time()), config(db))


def config(db):
    return json.loads(db.execute("SELECT config FROM policy WHERE id=1").fetchone()[0])


def key(sid):
    return hashlib.sha256(sid.encode()).hexdigest()


def cleanup(db, now, cfg):
    global last_cleanup
    from .library import cleanup as expire_trash
    expire_trash(db)
    db.execute("DELETE FROM audit WHERE stamp<?",(now-cfg["days"]*86400,))
    db.execute("DELETE FROM access WHERE policy='' AND last<? AND until<=?",(now-86400,now))
    db.execute("DELETE FROM notices WHERE project='' AND stamp<?",((now-cfg["days"]*86400)*1000,))
    db.execute("DELETE FROM sessions WHERE expires>0 AND expires<=?",(now,))
    db.execute("DELETE FROM training_sessions WHERE expires<=?",(now,))
    db.create_function("device_key",1,key)
    db.execute("""DELETE FROM devices WHERE key NOT IN
        (SELECT device_key(id) FROM sessions UNION ALL SELECT device_key(token) FROM training_sessions)""")
    last_cleanup = now


def allow(db, ip):
    now = int(time.time())
    cfg = config(db)
    if now-last_cleanup>=3600:
        cleanup(db,now,cfg)
        db.commit()
    policy = db.execute("SELECT policy FROM access WHERE ip=?",(ip,)).fetchone()
    with guard:
        requests.append(time.monotonic())
        while requests and requests[0]<requests[-1]-60:
            requests.popleft()
        if len(windows)>4096:
            for address,(minute,_) in list(windows.items()):
                if minute!=now//60:
                    del windows[address]
        minute, count = windows.get(ip,(now//60,0))
        count = count+1 if minute==now//60 else 1
        windows[ip] = (now//60,count)
    if not policy or not policy[0]:
        if count==cfg["limit"]+1:
            db.execute("BEGIN IMMEDIATE")
            security_notice(db,ip,"rate",count)
            db.commit()
    return policy != ("deny",) and (policy==("trust",) or count<=cfg["limit"])


def security_notice(db, ip, event, count):
    # Empty project names are reserved. Share the notice sequence and unread cursor.
    now = int(time.time()*1000)
    if db.execute("""SELECT 1 FROM notices WHERE project='' AND status=? AND stamp>?
                     AND json_extract(run,'$[0]')=? LIMIT 1""",(event,now-300000,ip)).fetchone():
        return
    db.execute("INSERT INTO notices(project,run,status,stamp) VALUES('',?,?,?)",
               (json.dumps([ip,count]),event,now))


def audit(db, ip, kind, agent, result):
    db.execute("INSERT INTO audit VALUES(NULL,?,?,?,?,?)",(int(time.time()),ip,kind,agent[:180],result))


def verify(db, ip, kind, agent, password, check):
    if not auth_slots.acquire(blocking=False):
        audit(db,ip,kind,agent,"blocked")
        db.commit()
        return 429
    try:
        now = int(time.time())
        row = db.execute("SELECT policy,fails,until,last FROM access WHERE ip=?",(ip,)).fetchone()
        policy, fails, until, last = row or ("",0,0,0)
        if policy=="deny" or until>now:
            audit(db,ip,kind,agent,"blocked")
            db.commit()
            return 429
        ok = isinstance(password,str) and check(password)
        db.execute("BEGIN IMMEDIATE")
        policy, fails, until, last = db.execute(
            "SELECT policy,fails,until,last FROM access WHERE ip=?",(ip,)).fetchone() or ("",0,0,0)
        if policy=="deny" or until>now:
            result = "blocked"
        elif ok:
            result = "success"
            db.execute("UPDATE access SET fails=0,until=0 WHERE ip=?",(ip,))
        else:
            result = "failed"
            fails = (fails if now-last<86400 or until else 0)+1
            wait = max((s for n,s in config(db)["rules"] if fails>=n),default=0)
            until = now+wait if wait and policy!="trust" else 0
            db.execute("INSERT OR REPLACE INTO access VALUES(?,?,?,?,?)",(ip,policy,fails,until,now))
            if until:
                security_notice(db,ip,"auto_block",fails)
            elif fails>=3:
                security_notice(db,ip,"login_failures",fails)
        audit(db,ip,kind,agent,result)
        db.commit()
        return {"success":200,"failed":401,"blocked":429}[result]
    finally:
        auth_slots.release()


def device(db,sid,kind,ip,agent,new=False):
    now = int(time.time())
    k = key(sid)
    row = db.execute("SELECT seen FROM devices WHERE key=?",(k,)).fetchone()
    if not row:
        db.execute("INSERT OR IGNORE INTO devices VALUES(?,?,?,?,?,?)",(k,kind,ip,agent[:180],now if new else 0,now))
    elif now-row[0]>=30:
        db.execute("UPDATE devices SET seen=?,ip=?,agent=? WHERE key=?",(now,ip,agent[:180],k))
    else:
        return
    db.commit()


def devices(db,sid):
    now = time.time()
    info = {r[0]:r[1:] for r in db.execute("SELECT key,ip,agent,created,seen FROM devices")}
    return [dict(id=key(s),current=s==sid,kind=k,expires=e,info=info.get(key(s),["—","—",0,0]))
            for s,e,k in db.execute("""SELECT id,expires,'web' FROM sessions WHERE expires=0 OR expires>?
                UNION ALL SELECT token,expires,'python' FROM training_sessions WHERE expires>?""",(now,now))]


def revoke(db, sid, target):
    db.create_function("device_key",1,key)
    for table,col in [("sessions","id"),("training_sessions","token")]:
        if target=="others":
            db.execute(f"DELETE FROM {table} WHERE {col}!=?",(sid,))
        else:
            db.execute(f"DELETE FROM {table} WHERE device_key({col})=?",(target,))


def backup(db):
    # Copy a consistent snapshot including WAL pages. Never export live credentials.
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"runs.db"
        copy = sqlite3.connect(path)
        try:
            db.backup(copy)
            for table in ("sessions","training_sessions","devices","settings"):
                copy.execute(f"DELETE FROM {table}")
            copy.commit()
            copy.execute("VACUUM")
        finally:
            copy.close()
        return path.read_bytes()


def process_info():
    try:
        import psutil
        proc = psutil.Process()
        cpu = proc.cpu_times()
        return [cpu.user+cpu.system,proc.memory_info().rss]
    except (ImportError,OSError):
        pass
    rss = None
    try:
        if platform.system()=="Linux":
            import os
            rss = int(Path("/proc/self/statm").read_text().split()[1])*os.sysconf("SC_PAGE_SIZE")
        elif platform.system()=="Windows":
            import ctypes as ct
            class Counters(ct.Structure):
                _fields_ = [("size",ct.c_ulong),("faults",ct.c_ulong),("peak",ct.c_size_t),
                            ("rss",ct.c_size_t),("extra",ct.c_size_t*6)]
            info = Counters()
            info.size = ct.sizeof(info)
            if ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(-1),ct.byref(info),info.size):
                rss = info.rss
    except (OSError,ValueError,IndexError):
        pass
    return [time.process_time(),rss]


def snapshot(db,path,start,end,view="overview"):
    now = int(time.time())
    cfg = config(db)
    disk = shutil.disk_usage(path.parent)
    size = sum(f.stat().st_size for f in (path,Path(str(path)+"-wal")) if f.exists())
    with guard:
        rate = sum(t>time.monotonic()-60 for t in requests)/60
        recent = list(errors)
    summary = view=="overview"
    training = view in ("overview","users","projects","hosts")
    return dict(now=now,started=int(START),disk=list(disk),size=size,cpu=process_info(),
        os=platform.platform(),python=platform.python_version(),rate=rate,errors=recent,
        config=cfg,history=history.report(db,start,end) if training else [],
        projects=db.execute("SELECT count(*) FROM projects").fetchone()[0],
        runs=db.execute("SELECT count(*) FROM owners WHERE source NOT IN ('deleted','sample')").fetchone()[0],
        traffic=db.execute("SELECT hour,bytes FROM traffic WHERE hour>=? AND hour<?",(start//3600000,end/3600000)).fetchall() if summary else [],
        audit=db.execute("""SELECT stamp,ip,kind,agent,result FROM audit
            WHERE stamp>=? AND stamp<? ORDER BY id DESC""",(start//1000,end/1000)).fetchall() if summary or view=="audit" else [],
        access=db.execute("SELECT * FROM access ORDER BY last DESC").fetchall())


def storage(db):
    return db.execute("""SELECT name,
        coalesce((SELECT sum(length(cast(payload AS blob))) FROM events WHERE project=name),0),
        coalesce((SELECT sum(length(cast(files AS blob))) FROM code_files WHERE project=name),0)
        FROM projects ORDER BY 2 DESC""").fetchall()


def change(db,d,my_ip,sid):
    action = d["action"]
    if action=="ip":
        ip = str(ipaddress.ip_address(d["ip"]))
        policy = d["policy"]
        if policy not in ("deny","trust","") or (ip==my_ip and policy=="deny"):
            raise ValueError
        db.execute("DELETE FROM access WHERE ip=?",(ip,))
        if policy:
            db.execute("INSERT INTO access VALUES(?,?,0,0,?)",(ip,policy,int(time.time())))
    elif action=="policy":
        c = d["config"]
        if not (1<=int(c["days"])<=3650 and 60<=int(c["limit"])<=1000000 and len(c["rules"])==4):
            raise ValueError
        prev = 0
        for n,s in c["rules"]:
            if type(n)!=int or type(s)!=int or not (prev<n<=10000 and 1<=s<=604800):
                raise ValueError
            prev=n
        cfg = dict(days=int(c["days"]),limit=int(c["limit"]),rules=c["rules"])
        db.execute("UPDATE policy SET config=?",(json.dumps(cfg),))
        cleanup(db,int(time.time()),cfg)
    elif action=="revoke":
        revoke(db,sid,d["id"])
    elif action=="clearAudit":
        db.execute("DELETE FROM audit")
        db.execute("DELETE FROM notices WHERE project=''")
    elif action=="resetStats":
        history.reset(db)
    else:
        raise ValueError
