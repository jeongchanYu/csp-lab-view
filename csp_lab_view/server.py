"""CSP Lab View - Python 3.10+, standard library only."""
import base64
import colorsys
import csv
import getpass
import gzip
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import ssl
from . import admin, history, library, updates
import time
from contextlib import closing
from functools import lru_cache
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer as Server
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parent
VERSION = "0.16.28"
WHEEL = f"csp_lab_view-{VERSION}-py3-none-any.whl"
TTL = 400 * 86400
PALETTE = ("#1f77b4","#ff7f0e","#2ca02c","#d62728","#9467bd","#8c564b","#e377c2","#7f7f7f","#bcbd22","#17becf")


def color_coordinates(shade):
    rgb = bytes.fromhex(shade[1:])
    return colorsys.rgb_to_yiq(*(v/255 for v in rgb))


@lru_cache(maxsize=1)
def extra_run_colors():
    """Generate saturated candidates with moderate luminance for both chart themes."""
    candidates = {}
    for hue in range(0,360,3):
        for lightness in (.36,.46,.56,.66):
            for saturation in (.62,.93):
                rgb = colorsys.hls_to_rgb(hue/360,lightness,saturation)
                linear = [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb]
                brightness = sum(v*w for v,w in zip(linear,(.2126,.7152,.0722)))
                if .15 <= brightness <= .30:
                    shade = "#" + bytes(round(v*255) for v in rgb).hex()
                    candidates[shade] = color_coordinates(shade)
    return candidates


def next_run_color(recent):
    """Input contains distinct colors in newest-first order, including custom ones."""
    neighbors = [color_coordinates(shade) for shade in list(recent)[:12]]
    def separation(coords):
        return min((math.dist(coords,other) for other in neighbors),default=1)
    for shade in PALETTE:
        if shade not in recent and separation(color_coordinates(shade)) >= .10:
            return shade
    candidates = extra_run_colors()
    unused = (shade for shade in candidates if shade not in recent)
    return max(unused, key=lambda shade: separation(candidates[shade]),
               default=next(reversed(recent),PALETTE[0]))


def assign_run_color(db, pair):
    recent = {}
    for (value,) in db.execute("""
            SELECT p.value FROM created c
            JOIN owners o USING(project,run)
            JOIN prefs p ON p.project=c.project AND p.item=c.run AND p.kind='color'
            WHERE c.project=? AND o.source!='deleted'
            ORDER BY c.stamp DESC, c.rowid DESC""", (pair[0],)):
        recent.setdefault(json.loads(value).lower(), None)
    selected = next_run_color(recent)
    db.execute("INSERT OR IGNORE INTO prefs VALUES(?,'color',?,?)", (*pair,json.dumps(selected)))


def digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600000)


def setup():
    global salt, verifier
    with closing(sqlite3.connect(DB)) as db, db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS terminal_items(kind TEXT,id TEXT,value TEXT,PRIMARY KEY(kind,id));
        CREATE TABLE IF NOT EXISTS settings(salt BLOB, verifier BLOB);
        CREATE TABLE IF NOT EXISTS param_edits(project TEXT,run TEXT,params TEXT,PRIMARY KEY(project,run));
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, expires INTEGER);
        CREATE TABLE IF NOT EXISTS deliveries(source TEXT PRIMARY KEY, seq INTEGER, started INTEGER, origin INTEGER);
        CREATE TABLE IF NOT EXISTS training_sessions(token TEXT PRIMARY KEY, expires INTEGER);
        CREATE TABLE IF NOT EXISTS latest(project TEXT,run TEXT,status TEXT,stamp INTEGER,PRIMARY KEY(project,run));
        CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY AUTOINCREMENT,project TEXT,run TEXT,status TEXT,stamp INTEGER);
        CREATE INDEX IF NOT EXISTS notices_project ON notices(project,id);
        CREATE INDEX IF NOT EXISTS notices_user ON notices(json_extract(run,'$[1]'),id);
        CREATE INDEX IF NOT EXISTS live_status ON latest(status,stamp);
        CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS flags(key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS created(project TEXT, run TEXT, stamp INTEGER, PRIMARY KEY(project,run));
        CREATE TABLE IF NOT EXISTS profile(project TEXT PRIMARY KEY, used INTEGER, icon INTEGER, color TEXT);
        CREATE TABLE IF NOT EXISTS prefs(project TEXT, kind TEXT, item TEXT, value TEXT,
                                         PRIMARY KEY(project,kind,item));
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, run TEXT, step INTEGER, payload TEXT);
        CREATE TABLE IF NOT EXISTS code_files(project TEXT, run TEXT, files TEXT,
                                               PRIMARY KEY(project,run));
        CREATE TABLE IF NOT EXISTS owners(project TEXT, run TEXT, source TEXT, PRIMARY KEY(project,run));
        CREATE INDEX IF NOT EXISTS by_source ON owners(source);
        CREATE INDEX IF NOT EXISTS by_run ON events(project,run,step);
        CREATE INDEX IF NOT EXISTS run_events ON events(project,run,id);
        CREATE INDEX IF NOT EXISTS by_project ON events(project,id);
        """)
        history.setup(db)
        library.setup(db)
        admin.setup(db)
        if "position" not in [r[1] for r in db.execute("PRAGMA table_info(terminal_items)")]:
            db.execute("ALTER TABLE terminal_items ADD COLUMN position INTEGER")
        if "revision" not in [r[1] for r in db.execute("PRAGMA table_info(profile)")]:
            db.execute("ALTER TABLE profile ADD COLUMN revision INTEGER DEFAULT 0")
        db.execute("DELETE FROM training_sessions WHERE expires<=?",(time.time(),))
        db.execute("""INSERT OR IGNORE INTO profile(project,used,icon,color)
                    SELECT name, coalesce((SELECT max(id) FROM events WHERE project=name),0),0,'#8b2131'
                    FROM projects""")
        db.execute("""INSERT OR IGNORE INTO created SELECT project,run,min(json_extract(payload,'$.time'))
                      FROM events WHERE step IS NULL OR step>=0 GROUP BY project,run""")
        for p,r in db.execute("""SELECT project,run FROM owners WHERE source!='deleted'
                AND NOT EXISTS (SELECT 1 FROM prefs WHERE prefs.project=owners.project
                  AND kind='color' AND item=owners.run) ORDER BY rowid""").fetchall():
            assign_run_color(db,(p,r))
        if "token" in [r[1] for r in db.execute("PRAGMA table_info(settings)")]:
            db.execute("CREATE TABLE password_settings(salt BLOB, verifier BLOB)")
            db.execute("INSERT INTO password_settings SELECT salt,verifier FROM settings")
            db.execute("DROP TABLE settings")
            db.execute("ALTER TABLE password_settings RENAME TO settings")
        row = db.execute("SELECT * FROM settings").fetchone()
        password = os.getenv("CSP_LAB_VIEW_PASSWORD")
        if row:
            salt, verifier = row
        else:
            if not password:
                password = getpass.getpass("Set dashboard password (8+ chars): ")
                if password != getpass.getpass("Confirm: "):
                    raise SystemExit("Passwords do not match")
        if password is not None:
            if len(password) < 8:
                raise SystemExit("Use 8+ characters")
            if not row or not secrets.compare_digest(digest(password, salt), verifier):
                salt = secrets.token_bytes(16)
                verifier = digest(password, salt)
                db.execute("DELETE FROM sessions")
                db.execute("DELETE FROM training_sessions")
                db.execute("DELETE FROM settings")
                db.execute("INSERT INTO settings VALUES(?,?)", (salt, verifier))
        db.execute("DELETE FROM sessions WHERE expires > 0 AND expires <= ?", (time.time(),))


def name(s):
    if not isinstance(s, str) or not s.strip() or len(s) > 160 or not s.isprintable():
        raise ValueError
    return s.strip()


def validate(d):
    if not isinstance(d, dict):
        raise ValueError
    status = d.get("status", "running")
    if status not in ("running", "finished", "failed", "stopped"):
        raise ValueError
    step = d.get("step", 0)
    if type(step) != int or not 0 <= step < 2**53:
        raise ValueError
    metrics = d.get("metrics", {})
    if not isinstance(metrics, dict) or len(metrics) > 256:
        raise ValueError
    for k, v in metrics.items():
        if name(k) != k or type(v) not in (int, float) or not math.isfinite(v):
            raise ValueError
    params = d.get("params", {})
    if not isinstance(params, dict) or len(json.dumps(params)) > 32768:
        raise ValueError
    for k, v in params.items():
        if name(k) != k or type(v) not in (str, int, float, bool) or (type(v) is float and not math.isfinite(v)):
            raise ValueError
    return dict(begin=d.get("begin") is True, run=name(d["run"]), user=name(d.get("user", "-")), host=name(d.get("host", "-")), status=status, params=params,
                step=step, metrics=metrics, time=int(time.time()*1000))


def validate_files(files):
    if not isinstance(files,dict) or len(files)>2048:
        raise ValueError
    total = 0
    for filename, content in files.items():
        if (len(filename.split("/"))>100 or not filename.isprintable() or len(filename)>1024 or "\\" in filename
                or any(s in ("", ".", "..") for s in filename.split("/"))):
            raise ValueError
        if isinstance(content,str):
            total += len(content.encode())
        elif isinstance(content,dict) and set(content)=={"base64"}:
            total += len(base64.b64decode(content["base64"], validate=True))
        else:
            raise ValueError
    if total > 12*1024*1024:
        raise ValueError
    for filename in files:
        parts = filename.split("/")
        if any("/".join(parts[:i]) in files for i in range(1,len(parts))):
            raise ValueError


def color(value):
    if not isinstance(value, str) or not re.fullmatch("#[0-9a-fA-F]{6}", value):
        raise ValueError
    return value


def reference_line(line):
    if not isinstance(line, dict) or line.get("kind") not in ("x", "y", "min", "max"):
        raise ValueError
    width = line.get("width", 2)
    style = line.get("style", "dot")
    if type(width) is not int or not 1 <= width <= 5 or style not in ("solid", "dot", "dash", "dashdot"):
        raise ValueError
    result = dict(kind=line["kind"], color=color(line.get("color")), width=width, style=style,
                  label=name(line["label"]) if line.get("label") else "",
                  hidden=bool(line.get("hidden")), locked=bool(line.get("locked")),
                  showValue=bool(line.get("showValue", True)))
    if line["kind"] in ("min", "max"):
        source = line.get("source")
        if not isinstance(source, list) or len(source) != 3:
            raise ValueError
        result.update(source=[name(x) for x in source], metric=name(line.get("metric")))
    else:
        value = line.get("value")
        if type(value) not in (int, float) or not -1e308 <= value <= 1e308:
            raise ValueError
        if line["kind"] == "x" and (value < 0 or int(value) != value):
            raise ValueError
        result["value"] = value
    return result


def preference(kind, v):
    if kind in ("dashboard","detail"):
        return board_spec(v)
    if kind in ("box","widgetMin","widgetMax"):
        if not isinstance(v,list) or len(v)!=2 or not all(type(n) is int for n in v):
            raise ValueError
        if not (1<=v[0]<=1000 and 100<=v[1]<=3000):
            raise ValueError
        return v
    if kind == "overlay":
        if not isinstance(v,dict) or len(v)>256:
            raise ValueError
        return {name(k):color(c) for k,c in v.items()}
    if kind == "pin" and isinstance(v,bool):
        return v
    if kind == "color":
        return color(v)
    if kind == "order" and isinstance(v, list):
        return [name(k) for k in v]
    if kind == "columns" and v in (1, 2, 3):
        return int(v)
    if kind == "size" and isinstance(v, list) and len(v) == 2:
        if all(type(x) is int for x in v) and 1 <= v[0] <= 3 and 5 <= v[1] <= 24:
            return v
    if kind == "chart" and isinstance(v, dict):
        result = {}
        for axis in ("x", "y"):
            log = result[axis+"log"] = bool(v.get(axis+"log"))
            lo, hi = v.get(axis+"min"), v.get(axis+"max")
            for n in (lo, hi):
                if n is not None and (type(n) not in (int,float) or not math.isfinite(n) or (log and n <= 0)):
                    raise ValueError
            if lo is not None and hi is not None and lo >= hi:
                raise ValueError
            result[axis+"min"], result[axis+"max"] = lo, hi
        for k in ("min","max","widgetMin","widgetMax"):
            result[k] = bool(v.get(k))
        lines = v.get("references", [])
        if not isinstance(lines, list) or len(lines) > 64:
            raise ValueError
        if lines:
            result["references"] = [reference_line(line) for line in lines]
        return result
    raise ValueError


def touch(db, project):
    db.execute("""INSERT INTO profile(project,used,icon,color) VALUES(?,?,0,'#8b2131')
                  ON CONFLICT(project) DO UPDATE SET used=excluded.used""", (project, time.time_ns()))


def remove_project(db, project):
    history.detach(db,project)
    for table in ("events","prefs","profile","code_files","created","notices","latest","param_edits","run_meta"):
        db.execute(f"DELETE FROM {table} WHERE project=?", (project,))
    db.execute("DELETE FROM projects WHERE name=?", (project,))
    db.execute("UPDATE owners SET source='deleted' WHERE project=?", (project,))


def board_spec(value):
    if not isinstance(value,dict) or not isinstance(value.get("items"),list) or len(value["items"])>512:
        raise ValueError
    output = {"items":[], "known":[name(k) for k in value.get("known",[])]}
    if "view" in value:
        view=value["view"]
        if (not isinstance(view,dict) or view["axis"] not in (0,1)
                or type(view["smoothing"])!=int or not 0<=view["smoothing"]<=99):
            raise ValueError
        output["view"]=dict(axis=int(view["axis"]),smoothing=view["smoothing"],sync=bool(view["sync"]))
        if "hoverValues" in view:
            if view["hoverValues"] not in ("all","source","off"):
                raise ValueError
            output["view"]["hoverValues"]=view["hoverValues"]
    for w in value["items"]:
        if not isinstance(w,dict) or w["type"] not in ("graph","min","max"):
            raise ValueError
        item = dict(id=name(w["id"]),type=w["type"],metrics=[name(k) for k in w["metrics"]],
                    colors=preference("overlay",w.get("colors",{})),
                    config=preference("chart",w.get("config",{})))
        if "order" in w:
            if w["type"]=="graph" or w["order"] not in ("raw-asc","raw-desc","epoch-asc","epoch-desc","name-asc","name-desc"):
                raise ValueError
            item["order"]=w["order"]
        if w.get("title"):
            item["title"] = name(w["title"])
        for k in ("x","y","w","h"):
            if type(w[k])!=int or not 0<=w[k]<=100000:
                raise ValueError
            item[k]=w[k]
        if item["w"]<1 or item["h"]<1 or item["x"]+item["w"]>60 or item["h"]>200 or not item["metrics"]:
            raise ValueError
        output["items"].append(item)
    return output


def presets(db, project, data):
    kind, action = data["kind"], data["action"]
    if kind not in ("preset","runPreset"):
        raise ValueError
    if action=="list":
        return [r[0] for r in db.execute("SELECT item FROM prefs WHERE project=? AND kind=? ORDER BY item COLLATE NOCASE",(project,kind))]
    key = (project,kind,name(data["name"]))
    row = db.execute("SELECT value FROM prefs WHERE project=? AND kind=? AND item=?",key).fetchone()
    if action=="save":
        if not row and data.get("overwrite") is True:
            raise library.Conflict("프리셋이 삭제되었거나 이름이 변경되었습니다.")
        if row and data.get("overwrite") is not True:
            raise library.Conflict("이미 같은 이름의 프리셋이 있습니다.")
        value = board_spec(data["value"])
        db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?,?,?)", (*key,json.dumps(value)))
        return {}
    if not row:
        raise library.Conflict("프리셋이 삭제되었거나 이름이 변경되었습니다.")
    if action=="load":
        return json.loads(row[0])
    if action=="rename":
        if not db.execute("UPDATE OR IGNORE prefs SET item=? WHERE project=? AND kind=? AND item=?",
                          (name(data["next"]),*key)).rowcount:
            raise library.Conflict("이미 같은 이름의 프리셋이 있습니다.")
    elif action=="delete":
        db.execute("DELETE FROM prefs WHERE project=? AND kind=? AND item=?",key)
    else:
        raise ValueError
    return {}


def edit_metric(db, project, d):
    ident = json.dumps([name(d[k]) for k in ("run", "user", "host")])
    metric, step, value = name(d["metric"]), d["step"], d["value"]
    validate({"run": d["run"], "step": step, "metrics": {metric: value}})
    row = db.execute("SELECT id,payload FROM events WHERE project=? AND run=? AND step=?",
                     (project, ident, step)).fetchone()
    if not row:
        raise FileNotFoundError
    point = json.loads(row[1])
    if metric not in point["metrics"]:
        raise FileNotFoundError
    if point["metrics"][metric] != d["previous"]:
        return False
    point["metrics"][metric] = value
    db.execute("UPDATE events SET payload=? WHERE id=?", (json.dumps(point, ensure_ascii=False), row[0]))
    db.execute("UPDATE profile SET revision=revision+1 WHERE project=?", (project,))
    return True


def set_run_status(db, project, ident, status):
    if status not in ("running", "finished", "failed", "stopped"):
        raise ValueError
    row = db.execute("SELECT payload FROM events WHERE project=? AND run=? AND (step IS NULL OR step>=0) ORDER BY id DESC LIMIT 1",
                     (project, ident)).fetchone()
    if not row:
        raise ValueError
    point = json.loads(row[0])
    stamp = int(time.time()*1000)
    point.update(status=status, time=stamp, metrics={}, step=0, begin=False)
    point.pop("pointTime", None)
    db.execute("DELETE FROM events WHERE project=? AND run=? AND step IS NULL", (project, ident))
    db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,NULL,?)",
               (project, ident, json.dumps(point, ensure_ascii=False)))
    notify_status(db, project, ident, status, stamp)


def rename(db, p, d):
    target = name(d["newName"])
    if d["action"]=="renameRun":
        old = [name(d[k]) for k in ("run","user","host")]
        new = [target,name(d.get("newUser",old[1])),name(d.get("newHost",old[2]))]
        a,b = json.dumps(old),json.dumps(new)
        if not db.execute("SELECT 1 FROM owners WHERE project=? AND run=? AND source!='deleted'",(p,a)).fetchone():
            raise ValueError
        history.edit(db,p,a,b,d.get("status"))
        if a!=b:
            if db.execute("SELECT 1 FROM owners WHERE project=? AND run=? AND source!='deleted'",(p,b)).fetchone():
                raise FileExistsError
            db.execute("DELETE FROM owners WHERE project=? AND run=?",(p,b))
            db.execute("DELETE FROM events WHERE project=? AND run=? AND step=-1",(p,b))
            for table in ("owners","created","code_files","latest","notices","param_edits","run_meta"):
                db.execute(f"UPDATE {table} SET run=? WHERE project=? AND run=?",(b,p,a))
            db.execute("""UPDATE events SET run=?,payload=json_set(payload,'$.run',?,'$.user',?,'$.host',?)
                          WHERE project=? AND run=?""",(b,*new,p,a))
            db.execute(f"UPDATE prefs SET item=? WHERE project=? AND item=? AND {library.RUN_PREFS}",(b,p,a))
            for kind, item, value in db.execute(
                    "SELECT kind,item,value FROM prefs WHERE project=? AND kind IN ('dashboard','detail','preset','runPreset')",
                    (p,)).fetchall():
                board = json.loads(value)
                changed = False
                for widget in board["items"]:
                    for line in widget["config"].get("references", []):
                        if line.get("source") == old:
                            line["source"] = new
                            changed = True
                if changed:
                    db.execute("UPDATE prefs SET value=? WHERE project=? AND kind=? AND item=?",
                               (json.dumps(board), p, kind, item))
        if "params" in d:
            params = validate(dict(zip(("run","user","host"),new),params=d["params"]))["params"]
            data = json.dumps(params,ensure_ascii=False)
            db.execute("INSERT OR REPLACE INTO param_edits VALUES(?,?,?)",(p,b,data))
            db.execute("UPDATE events SET payload=json_set(payload,'$.params',json(?)) WHERE project=? AND run=?",(data,p,b))
        if "status" in d:
            set_run_status(db, p, b, d["status"])
        db.execute("UPDATE profile SET revision=revision+1 WHERE project=?",(p,))
    elif target!=p:
        if db.execute("SELECT 1 FROM projects WHERE name=?",(target,)).fetchone():
            raise FileExistsError
        db.execute("DELETE FROM owners WHERE project=? AND source='deleted'",(target,))
        history.rename_project(db,p,target)
        db.execute("UPDATE projects SET name=? WHERE name=?",(target,p))
        for table in ("events","prefs","profile","owners","created","code_files","latest","notices","param_edits","run_meta"):
            db.execute(f"UPDATE {table} SET project=? WHERE project=?",(target,p))


def notify_status(db,p,r,status,stamp):
    previous = db.execute("SELECT status FROM latest WHERE project=? AND run=?", (p, r)).fetchone()
    db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,?,?)",(p,r,status,stamp))
    if status in ("finished","failed","stopped") and previous != (status,):
        db.execute("INSERT INTO notices(project,run,status,stamp) VALUES(?,?,?,?)",(p,r,status,stamp))


def project_summary(db, project):
    # Read the watermark and run headers from the same SQLite snapshot.
    db.execute("BEGIN")
    cursor = db.execute("SELECT coalesce(max(id),0) FROM events WHERE project=?", (project,)).fetchone()[0]
    rows = db.execute("""
        SELECT e.payload, c.stamp,
               last.step, json_extract(last.payload,'$.metrics')
        FROM owners o JOIN events e ON e.id=(
            SELECT id FROM events WHERE project=o.project AND run=o.run ORDER BY id DESC LIMIT 1)
        LEFT JOIN events last ON last.id=(
            SELECT id FROM events WHERE project=o.project AND run=o.run AND step>=0 ORDER BY step DESC LIMIT 1)
        LEFT JOIN created c ON c.project=o.project AND c.run=o.run
        WHERE o.project=? AND o.source!='deleted' ORDER BY o.rowid""", (project,))
    headers = []
    for raw, created, last_step, metrics in rows:
        item = json.loads(raw)
        item["metricNames"] = list(json.loads(metrics)) if metrics else []
        item["metrics"] = {}
        item["lastStep"] = last_step
        item["created"] = item.get("created") or created or item["time"]
        headers.append(item)
    db.commit()
    return dict(cursor=cursor, now=int(time.time()*1000), runs=headers)


def chart_points(db, data):
    project, cursor, batch = name(data["project"]), data["cursor"], data["runs"]
    if type(cursor) is not int or not 0 <= cursor < 2**63 or not isinstance(batch,list) or not 1 <= len(batch) <= 128:
        raise ValueError
    # Return only chart fields. Keep metrics as JSON to avoid decoding parameters
    # and serializing all the floats again for every epoch.
    groups = []
    seen = set()
    for key in batch:
        if not isinstance(key,list) or len(key)!=3:
            raise ValueError
        run = json.dumps([name(x) for x in key])
        if run in seen:
            raise ValueError
        seen.add(run)
        rows = db.execute("""
            SELECT json_array(step, coalesce(json_extract(payload,'$.pointTime'),json_extract(payload,'$.time')),
                              json_extract(payload,'$.metrics'))
            FROM events WHERE project=? AND run=? AND step>=0 AND id<=? ORDER BY step""",
            (project,run,cursor))
        groups.append("[" + ",".join(row[0] for row in rows) + "]")
    return ("[" + ",".join(groups) + "]").encode()


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    @property
    def cookie_name(self):
        return "__Host-csp_sid" if isinstance(self.connection, ssl.SSLSocket) else "http_sid"

    def reply(self, data, code=200, cookie=None, mime="application/json", compress=False):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        zipped = compress and len(data)>1024 and "gzip" in {
            token.strip() for token in self.headers.get("Accept-Encoding","").split(",")}
        if zipped:
            data = gzip.compress(data, compresslevel=1)
        self.send_response(code)
        if zipped:
            self.send_header("Content-Encoding","gzip")
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if self.path == "/terminal/frame":
            self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self' wss:; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
        self.send_header("X-Frame-Options", "SAMEORIGIN" if self.path=="/terminal/frame" else "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        cookie = cookie or getattr(self, "renew", None)
        if cookie:
            age = "; Max-Age=0" if cookie == "-" else (f"; Max-Age={TTL}" if getattr(self, "renew", None) else "")
            secure = "; Secure" if isinstance(self.connection, ssl.SSLSocket) else ""
            self.send_header("Set-Cookie", f"{self.cookie_name}={cookie}; HttpOnly; SameSite=Strict; Path=/{age}{secure}")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/packages","/packages/") and getattr(self.server,"wheel",None):
            page = f'<a href="/packages/{WHEEL}">{WHEEL}</a>'
            return self.reply(page.encode(), mime="text/html")
        if self.path == "/packages/"+WHEEL and getattr(self.server,"wheel",None):
            return self.reply(self.server.wheel, mime="application/octet-stream")
        if self.path in ("/terminal.js","/terminal.css","/vendor/xterm.js","/vendor/addon-fit.js","/vendor/xterm.css",
                         "/header.js","/header.css","/manual.js","/library.js","/library.css"):
            return self.reply((ROOT/self.path[1:]).read_bytes(),mime="text/javascript" if self.path.endswith(".js") else "text/css")
        if self.path in ("/terminal","/terminal/"):
            self.send_response(302)
            self.send_header("Location", "/#terminal")
            self.end_headers()
            return
        if self.path == "/terminal/frame":
            return self.reply((ROOT/"terminal.html").read_bytes(),mime="text/html")
        if self.path in ("/admin","/admin/"):
            return self.reply((ROOT/"admin.html").read_bytes(),mime="text/html")
        if self.path == "/":
            return self.reply((ROOT/"index.html").read_bytes(), mime="text/html")
        try:
            with closing(sqlite3.connect(DB, timeout=10)) as db, db:
                self.route(db)
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            self.reply({}, 400)
        except library.Conflict as exc:
            self.reply({"error":str(exc)},409)
        except FileExistsError:
            self.reply({"error":"duplicate"},409)
        except (sqlite3.Error,OSError) as exc:
            with admin.guard:
                admin.errors.append([int(time.time()),type(exc).__name__])
            self.reply({}, 503)

    do_POST = do_GET

    def route(self, db):
        url = urlsplit(self.path)
        path = url.path
        post = self.command == "POST"
        ip = self.client_address[0]
        agent = self.headers.get("User-Agent","")[:180]
        login = {"/api/login":"web","/api/training-session":"python"}.get(path)
        if not admin.allow(db,ip):
            if post and login:
                admin.audit(db,ip,login,agent,"blocked")
                db.commit()
            return self.reply({},429)
        if post:
            size = int(self.headers.get("Content-Length", "0"))
            limit = 20 * 1024 * 1024 if path in ("/api/log","/api/upload-code") else 4194304
            if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
                raise ValueError
            d = json.loads(self.rfile.read(size))
            if not isinstance(d, dict):
                raise ValueError
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get(self.cookie_name)
        sid = cookie.value if cookie else ""
        if post and login:
            credentials = db.execute("SELECT salt,verifier FROM settings").fetchone()
            status = admin.verify(db,ip,login,agent,d.get("password"),
                lambda pw: secrets.compare_digest(digest(pw,credentials[0]),credentials[1]))
            if status!=200:
                return self.reply({},status)
            db.execute("BEGIN IMMEDIATE")
            if credentials!=db.execute("SELECT salt,verifier FROM settings").fetchone():
                return self.reply({},401)
            sid = secrets.token_urlsafe(32)
            if path == "/api/training-session":
                db.execute("DELETE FROM training_sessions WHERE expires<=?",(time.time(),))
                db.execute("INSERT INTO training_sessions VALUES(?,?)",(sid,time.time()+43200))
                admin.device(db,sid,login,ip,agent,True)
                db.commit()
                return self.reply({"token":sid})
            if d.get("remember") is True:
                self.renew = sid
            db.execute("INSERT INTO sessions VALUES(?,?)", (sid, 0 if hasattr(self, "renew") else time.time()+86400))
            admin.device(db,sid,login,ip,agent,True)
            db.commit()
            return self.reply({}, cookie=sid)
        writer = False
        if post and path=="/api/log" and self.headers.get("Authorization","").startswith("Bearer "):
            writer = db.execute("SELECT 1 FROM training_sessions WHERE token=? AND expires>?",
                                (self.headers["Authorization"][7:],time.time())).fetchone()
        if not writer:
            session = db.execute("SELECT expires FROM sessions WHERE id=?", (sid,)).fetchone()
            if not session or (session[0] and session[0] <= time.time()):
                return self.reply({}, 401)
            if not session[0] and path in ("/api/projects", "/api/catalog"):
                self.renew = sid
        admin.device(db,self.headers["Authorization"][7:] if writer else sid,
                     "python" if writer else "web",ip,agent)
        if path=="/api/terminal" or (not post and path=="/api/terminal/ws"):
            hosts = getattr(self.server, "ssh_hosts", ())
            enabled = isinstance(self.connection,ssl.SSLSocket) and getattr(self.server,"terminal_enabled",bool(hosts))
            if not enabled:
                if not post and path=="/api/terminal":
                    return self.reply({"hosts": [], "enabled": False})
                return self.reply({},403)
            from . import terminal
            if path=="/api/terminal":
                if post:
                    terminal.update_item(db,d,hosts)
                    db.commit()
                return self.reply({"hosts": hosts, "enabled": True, **terminal.items(db)})
            return terminal.connect(self, db, sid)
        if post and path=="/api/library":
            if d["action"] in ("export","zip"):
                db.execute("BEGIN")
                return self.reply(library.export(db,library.ident(d),d),mime="application/zip")
            db.execute("BEGIN IMMEDIATE")
            result=library.manage(db,d,ip)
            db.commit()
            return self.reply(result)
        if post and path=="/api/admin":
            action=d["action"]
            manager=getattr(self.server,"updates",None)
            if action in ("checkUpdate","installUpdate","updateStatus"):
                if not manager:
                    return self.reply({},503)
                if action=="updateStatus":
                    return self.reply(manager.status())
                origin=self.headers.get("Origin")
                scheme="https" if isinstance(self.connection,ssl.SSLSocket) else "http"
                if origin!=scheme+"://"+self.headers.get("Host",""):
                    return self.reply({},403)
                return self.reply(manager.request(action,d.get("sha")))
            if action=="trash":
                return self.reply(library.trash_view(db))
            if action in ("restore","purge","emptyTrash","retention"):
                db.execute("BEGIN IMMEDIATE")
                library.trash_action(db,d,ip)
                db.commit()
                return self.reply({})
            if action=="snapshot":
                start,end=int(d["start"]),int(d["end"])
                if not 0<=start<end<10**15:
                    raise ValueError
                now=int(time.time()*1000)
                history.expire(db,now)
                db.commit()
                result=admin.snapshot(db,Path(DB),start,end,d.get("view","overview"))
                result.update(devices=admin.devices(db,sid),ip=ip,version=VERSION,
                              envPassword=bool(os.getenv("CSP_LAB_VIEW_PASSWORD")))
                if manager and d.get("view")=="server":
                    result["update"]=manager.status()
                return self.reply(result)
            if action=="storage":
                return self.reply(admin.storage(db))
            if action=="backup":
                return self.reply(admin.backup(db),mime="application/octet-stream")
            if action=="vacuum":
                db.execute("VACUUM")
                return self.reply({})
            db.execute("BEGIN IMMEDIATE")
            if action=="password":
                pw=d["newPassword"]
                if not isinstance(pw,str) or len(pw)<8:
                    raise ValueError
                new_salt=secrets.token_bytes(16)
                db.execute("UPDATE settings SET salt=?,verifier=?",(new_salt,digest(pw,new_salt)))
                admin.revoke(db,sid,"others")
            else:
                admin.change(db,d,ip,sid)
            db.commit()
            return self.reply({})
        if post and path == "/api/logout":
            db.execute("DELETE FROM sessions WHERE id=?", (sid,))
            db.commit()
            return self.reply({}, cookie="-")
        if post and path == "/api/demo":
            from .demo import PROJECT, seed
            seed(db, PALETTE)
            db.commit()
            if not db.execute("SELECT 1 FROM flags WHERE key='sampleLayout2'").fetchone():
                db.execute("BEGIN IMMEDIATE")
                if db.execute("INSERT OR IGNORE INTO flags VALUES('sampleLayout2')").rowcount:
                    def is_sample(p):
                        sources = {r[0] for r in db.execute("SELECT source FROM owners WHERE project=?", (p,))}
                        return "sample" in sources and sources <= {"sample", "deleted"}

                    if is_sample("Vision Models"):
                        remove_project(db, "Vision Models")
                    old = "100 Runs · 샘플"
                    if is_sample(old) and not db.execute("SELECT 1 FROM projects WHERE name=?", (PROJECT,)).fetchone():
                        rename(db, old, dict(action="renameProject", newName=PROJECT))
                    if is_sample(PROJECT):
                        hidden = db.execute("""SELECT c.run FROM created c JOIN owners o USING(project,run)
                            WHERE c.project=? AND o.source='sample' ORDER BY c.stamp DESC LIMIT -1 OFFSET 4""", (PROJECT,))
                        db.execute("INSERT OR REPLACE INTO prefs VALUES(?,'sampleHidden','',?)",
                                   (PROJECT, json.dumps([json.loads(row[0]) for row in hidden])))
            db.commit()
            return self.reply({})
        if post and path == "/api/remove-projects":
            targets = d["projects"]
            if not isinstance(targets,list) or not targets:
                raise ValueError
            db.execute("BEGIN IMMEDIATE")
            for target in targets:
                library.archive_project(db,name(target),ip)
            db.commit()
            return self.reply({})
        if not post and path == "/api/notice-users":
            return self.reply([row[0] for row in db.execute(
                "SELECT DISTINCT json_extract(run,'$[1]') FROM owners WHERE source!='deleted' ORDER BY 1")])
        if not post and path == "/api/notices":
            now=int(time.time()*1000)
            if db.execute("SELECT 1 FROM latest WHERE status='running' AND stamp<? LIMIT 1",(now-75000,)).fetchone():
                db.execute("BEGIN IMMEDIATE")
                for p,r,t in db.execute("SELECT project,run,stamp FROM latest WHERE status='running' AND stamp<?",(now-75000,)).fetchall():
                    notify_status(db,p,r,"stopped",t+75000)
                db.commit()
            scope=parse_qs(url.query).get("scope",[""])[0]
            sql="SELECT * FROM notices"
            args=()
            if scope:
                kind,_,value=scope.partition(":")
                if kind not in ("project","user"):
                    raise ValueError
                field="project" if kind=="project" else "json_extract(run,'$[1]')"
                # Keep security warnings visible regardless of the training filter.
                sql+=f" WHERE project='' OR {field}=?"
                args=(name(value),)
            alerts=[dict(id=i,project=p,run=json.loads(r),status=s,time=t) if p else
                               dict(id=i,security=True,ip=json.loads(r)[0],count=json.loads(r)[1],status=s,time=t)
                               for i,p,r,s,t in db.execute(sql+" ORDER BY id DESC LIMIT 100",args)]
            manager=getattr(self.server,"updates",None)
            update=manager.notice() if manager else None
            return self.reply(([update] if update else [])+alerts)
        if not post and path == "/api/catalog":
            rows = db.execute("""SELECT p.project,p.icon,p.color,p.used,p.revision,
                        (SELECT count(*) FROM owners WHERE project=p.project AND source!='deleted')
                        FROM profile p ORDER BY used DESC, p.rowid DESC""")
            return self.reply([dict(name=n,icon=i,color=c,used=t//1000000,count=m,revision=v,wheel=bool(getattr(self.server,"wheel",None))) for n,i,c,t,v,m in rows])
        if not post and path == "/api/prefs":
            project = name(parse_qs(url.query)["project"][0])
            extra=[["metadata",r,dict(note=n,tags=json.loads(t),locked=bool(l))] for r,n,t,l in db.execute(
                "SELECT run,note,tags,locked FROM run_meta WHERE project=? AND (note!='' OR tags!='[]' OR locked=1)",(project,))]
            prefs = [[k, i, json.loads(v)] for k,i,v in db.execute(
                "SELECT kind,item,value FROM prefs WHERE project=? AND kind NOT IN ('preset','runPreset')", (project,))]
            for kind, _, value in prefs:
                if kind == "sampleHidden":
                    hidden = {tuple(row) for row in value}
                    samples = (json.loads(r) for r, in db.execute(
                        "SELECT run FROM owners WHERE project=? AND source='sample'", (project,)))
                    extra.append(["sampleVisible", "", [row for row in samples if tuple(row) not in hidden]])
            return self.reply(extra + prefs)
        if post and path in ("/api/code","/api/upload-code"):
            pair = (name(d["project"]), json.dumps([name(d[k]) for k in ("run","user","host")]))
            upload = path=="/api/upload-code"
            if upload:
                db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("BEGIN")
            files,version=library.get_files(db,pair)
            if not upload:
                row=db.execute("SELECT dirs FROM run_meta WHERE project=? AND run=?",pair).fetchone()
                return self.reply(dict(files=files,version=version,dirs=json.loads(row[0]) if row else []) if d.get("versioned") else files)
            library.unlocked(db,pair)
            if not db.execute("SELECT 1 FROM owners WHERE project=? AND run=? AND source!='deleted'",pair).fetchone():
                return self.reply({},404)
            if d["version"]!=version:
                return self.reply({},409)
            additions = d["files"]
            if not isinstance(additions,dict) or not additions:
                raise ValueError
            if files.keys() & additions.keys() and d.get("overwrite") is not True:
                return self.reply({},409)
            overwritten={k:files[k] for k in files.keys() & additions.keys()}
            if overwritten:
                library.recycle(db,pair,"files",f"교체 전 파일 {len(overwritten)}개",dict(files=overwritten,dirs=[]))
            files.update(additions)
            library.save_files(db,pair,files,set(library.meta(db,pair)["dirs"]))
            library.log(db,pair,ip,"파일 업로드 · "+", ".join(list(additions)[:10]))
            db.commit()
            return self.reply({})
        if post and path in ("/api/manage","/api/preference","/api/delete","/api/presets","/api/import-pins"):
            project = name(d["project"])
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM projects WHERE name=?", (project,)).fetchone():
                return self.reply({},404)
            if path == "/api/import-pins":
                batch=d["runs"]
                if not isinstance(batch,list) or not 1<=len(batch)<=500:
                    raise ValueError
                for entry in batch:
                    if not isinstance(entry,list) or len(entry)!=3:
                        raise ValueError
                    pair=(project,json.dumps([name(k) for k in entry]))
                    if library.exists(db,pair):
                        # An explicit unpin is stored as false and wins over old browsers.
                        db.execute("INSERT OR IGNORE INTO prefs VALUES(?,'pin',?,'true')",pair)
                db.commit()
                return self.reply({})
            if path == "/api/presets":
                result=presets(db,project,d)
                db.commit()
                return self.reply(result)
            if path == "/api/manage":
                if d["action"] in ("editMetric","importMetrics","renameRun"):
                    library.unlocked(db,library.ident(d))
                if d["action"] in ("createRun","previewMetrics","importMetrics"):
                    from . import manual
                    if d["action"]=="createRun":
                        manual.create(db,project,d)
                        library.log(db,library.ident(d),ip,"런 생성")
                        db.commit()
                        return self.reply({})
                    try:
                        result = manual.metrics(db,project,d)
                        if d["action"]=="importMetrics":
                            library.log(db,library.ident(d),ip,"지표 추가 · "+", ".join(d["selected"])+f" · {result['saved']}개 값")
                    except FileNotFoundError:
                        return self.reply({},404)
                    except (ValueError,csv.Error) as exc:
                        db.rollback()
                        return self.reply(dict(error=str(exc)[:150]),400)
                    db.commit()
                    return self.reply(result)
                if d["action"] == "editMetric":
                    try:
                        changed = edit_metric(db, project, d)
                    except FileNotFoundError:
                        return self.reply({}, 404)
                    if not changed:
                        return self.reply({}, 409)
                    library.log(db,library.ident(d),ip,f"{d['metric']} · Epoch {d['step']} · {d['previous']} → {d['value']}")
                    version = db.execute("SELECT revision FROM profile WHERE project=?", (project,)).fetchone()[0]
                    db.commit()
                    return self.reply({"revision": version})
                elif d["action"]=="renameRun":
                    library.log(db,library.ident(d),ip,"런 정보 수정 · "+d["run"]+" → "+d["newName"])
                    rename(db,project,d)
                elif d["action"] == "remove":
                    library.archive_project(db,project,ip)
                elif d["action"] == "open":
                    touch(db,project)
                elif d["action"] == "edit":
                    if type(d["icon"]) is not int or not 0 <= d["icon"] < 24:
                        raise ValueError
                    db.execute("UPDATE profile SET color=?, icon=? WHERE project=?",
                               (color(d["color"]),d["icon"],project))
                    if d.get("newName"):
                        rename(db,project,d)
                else:
                    raise ValueError
            elif path == "/api/preference":
                kind = d["kind"]
                item = name(d["item"]) if kind not in ("color","overlay","detail","pin") else json.dumps([name(d[k]) for k in ("run","user","host")])
                if kind=="pin" and not library.exists(db,(project,item)):
                    return self.reply({},404)
                val = preference(kind,d["value"])
                db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?,?,?)",(project,kind,item,json.dumps(val)))
            else:
                batch = d.get("batch",[d])
                if not isinstance(batch,list) or not batch:
                    raise ValueError
                for entry in batch:
                    ident = [name(entry[k]) for k in ("run","user","host")]
                    pair = (project,json.dumps(ident))
                    library.archive_run(db,pair,ip)
                    history.detach(db,*pair)
                    db.execute("DELETE FROM events WHERE project=? AND run=?", pair)
                    db.execute("DELETE FROM code_files WHERE project=? AND run=?",pair)
                    db.execute(f"DELETE FROM prefs WHERE project=? AND {library.RUN_PREFS} AND item=?",pair)
                    db.execute("DELETE FROM created WHERE project=? AND run=?",pair)
                    db.execute("DELETE FROM param_edits WHERE project=? AND run=?",pair)
                    db.execute("DELETE FROM latest WHERE project=? AND run=?",pair)
                    db.execute("DELETE FROM notices WHERE project=? AND run=?",pair)
                    db.execute("INSERT OR REPLACE INTO owners VALUES(?,?,?)", (*pair, "deleted"))
                    db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,-1,?)",
                               (*pair, json.dumps(dict(run=ident[0], user=ident[1], host=ident[2], deleted=True))))
            db.commit()
            return self.reply({})
        if post and path in ("/api/project", "/api/log"):
            project = name(d["project"])
            rows = []
            if path == "/api/log":
                batch = d.get("batch", [d])
                if not isinstance(batch, list) or not 1 <= len(batch) <= 10000:
                    raise ValueError
                rows = [(validate(e), name(e.get("source","manual")), e.get("start")) for e in batch]
            db.execute("BEGIN IMMEDIATE")
            # Record the acknowledgement in the same transaction as the log entry.
            delivery = d.get("delivery") if path == "/api/log" else None
            if delivery is not None:
                if not isinstance(delivery, dict) or len(rows) != 1 or "batch" in d:
                    raise ValueError
                e, source, start = rows[0]
                seq, stamp, delay = (delivery[k] for k in ("seq", "stamp", "delay"))
                if not re.fullmatch("[0-9a-f]{32}", source) or any(
                        type(n) is not int or not 0 <= n < 2**63 for n in (seq, stamp, delay)):
                    raise ValueError
                if not seq or not stamp or delay > e["time"]:
                    raise ValueError
                prior = db.execute("SELECT seq,started,origin FROM deliveries WHERE source=?", (source,)).fetchone()
                if prior and prior[0] >= seq:
                    db.rollback()
                    return self.reply({"saved": 1})
                if prior:
                    elapsed = max(0, (stamp - prior[1]) // 1_000_000)
                    e["time"] = min(e["time"], prior[2] + elapsed)
                else:
                    e["time"] -= delay
            if len(rows)==1 and not rows[0][2] and rows[0][1]!="manual":
                e,source,_=rows[0]
                prior=db.execute("SELECT project,run FROM owners WHERE source=?",(source,)).fetchone()
                if prior and source not in ("sample","deleted"):
                    project=prior[0]
                    e["run"],e["user"],e["host"]=json.loads(prior[1])
            db.execute("INSERT OR IGNORE INTO projects VALUES(?)", (project,))
            if not rows or any(e["begin"] or e["metrics"] for e,_,_ in rows):
                touch(db, project)
            if path == "/api/project" and "icon" in d:
                if type(d["icon"]) is not int or not 0 <= d["icon"] < 24:
                    raise ValueError
                db.execute("UPDATE profile SET icon=?,color=? WHERE project=?", (d["icon"],color(d["color"]),project))
            for e, source, start in rows:
                pair = (project, json.dumps([e[k] for k in ("run","user","host")]))
                owner = db.execute("SELECT source FROM owners WHERE project=? AND run=?", pair).fetchone()
                if delivery is not None:
                    if start and owner and owner[0] != source:
                        # An older offline launch must not replace a newer launch.
                        newer = db.execute("SELECT started FROM deliveries WHERE source=?", owner).fetchone()
                        if newer and newer[0] > stamp:
                            db.rollback()
                            return self.reply({}, 409)
                    db.execute("""INSERT INTO deliveries VALUES(?,?,?,?)
                        ON CONFLICT(source) DO UPDATE SET seq=excluded.seq""", (source, seq, stamp, e["time"]))
                if start or not owner or owner[0]!=source or source=="manual":
                    library.unlocked(db,pair)
                if owner and owner[0] != source and not (start and (e["metrics"] or e["begin"])):
                    db.rollback()
                    return self.reply({}, 409)
                db.execute("INSERT OR IGNORE INTO created VALUES(?,?,?)",(*pair,e["time"]))
                e["created"] = db.execute("SELECT stamp FROM created WHERE project=? AND run=?",pair).fetchone()[0]
                if start and (e["metrics"] or e["begin"]):
                    if owner and owner[0]!="deleted":
                        old,_=library.get_files(db,pair)
                        dirs=library.meta(db,pair)["dirs"]
                        if old or dirs:
                            library.recycle(db,pair,"files","재학습 전 파일",dict(files=old,dirs=dirs))
                        db.execute("UPDATE run_meta SET dirs='[]' WHERE project=? AND run=?",pair)
                        library.log(db,pair,ip,"재학습 시작")
                    files = d.get("code_files", {})
                    if files and len(rows)!=1:
                        raise ValueError
                    validate_files(files)
                    db.execute("INSERT OR REPLACE INTO code_files VALUES(?,?,?)", (*pair,json.dumps(files,ensure_ascii=False)))
                db.execute("INSERT OR REPLACE INTO owners VALUES(?,?,?)", (*pair, source))
                if not owner or owner[0] == "deleted":
                    assign_run_color(db,pair)
                if start:
                    db.execute("DELETE FROM param_edits WHERE project=? AND run=?",pair)
                else:
                    edited = db.execute("SELECT params FROM param_edits WHERE project=? AND run=?",pair).fetchone()
                    if edited:
                        e["params"] = json.loads(edited[0])
                step = e["step"] if e["metrics"] else None
                db.execute("DELETE FROM events WHERE project=? AND run=? AND step IS NULL", pair)
                if step is not None:
                    previous = db.execute("SELECT payload FROM events WHERE project=? AND run=? AND step=?",(*pair,step)).fetchone()
                    if previous:
                        original=json.loads(previous[0])
                        e["metrics"]={**original["metrics"],**e["metrics"]}
                        e["pointTime"]=original.get("pointTime",original["time"])
                        db.execute("DELETE FROM events WHERE project=? AND run=? AND step=?", (*pair, step))
                if source not in ("sample","deleted"):
                    history.record(db,pair,e,not owner or owner[0]!=source or (source=="manual" and start))
                notify_status(db,*pair,e["status"],e["time"])
                db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,?,?)",
                           (*pair, step, json.dumps(e, ensure_ascii=False)))
            if rows:
                db.execute("""INSERT INTO traffic VALUES(?,?) ON CONFLICT(hour)
                            DO UPDATE SET bytes=bytes+excluded.bytes""",(int(time.time()//3600),size))
            db.commit()
            return self.reply({"saved": len(rows)})
        if not post and path == "/api/projects":
            return self.reply([r[0] for r in db.execute("SELECT name FROM projects ORDER BY rowid DESC")])
        if not post and path == "/api/summary":
            return self.reply(project_summary(db,name(parse_qs(url.query)["project"][0])),compress=True)
        if not post and path == "/api/metric-names":
            # Historical-only metrics are needed when choosing a widget, not at startup.
            project = name(parse_qs(url.query)["project"][0])
            rows = db.execute("""SELECT DISTINCT m.key FROM events e, json_each(e.payload,'$.metrics') m
                                 WHERE e.project=? AND e.step>=0""", (project,))
            return self.reply([key for key, in rows],compress=True)
        if post and path == "/api/points":
            return self.reply(chart_points(db,d),compress=True)
        if not post and path == "/api/events":
            q = parse_qs(url.query)
            rows = db.execute("SELECT id,payload FROM events WHERE project=? AND id>? ORDER BY id LIMIT 1000",
                              (q["project"][0], int(q["after"][0]))).fetchall()
            now = int(time.time()*1000)
            out = []
            for i, payload in rows:
                event = json.loads(payload)
                if event.get("status") == "running" and now-event["time"] > 75000:
                    event["status"] = "stopped"
                out.append([i,event])
            return self.reply(dict(now=now,rows=out))
        self.reply({}, 404)


def main(on_ready=None):
    import argparse
    global DB
    parser = argparse.ArgumentParser(prog="csp-lab-view")
    parser.add_argument("--host", default=os.getenv("CSP_LAB_VIEW_HOST"))
    parser.add_argument("--port", type=int, default=int(os.getenv("CSP_LAB_VIEW_PORT", "8765")))
    parser.add_argument("--data", type=Path, default=os.getenv("CSP_LAB_VIEW_DATA", "csp-lab-view-data"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--https", metavar="IP", help="Serve HTTPS with a local CA for the client-facing IPv4 address")
    mode.add_argument("--http", action="store_true", help="Allow HTTP on a network interface")
    parser.add_argument("--start", action="store_true", help="Listen on all interfaces unless --host is specified")
    parser.add_argument("--terminal",action="store_true",help="Enable the HTTPS-only SSH relay")
    parser.add_argument("--ssh-host",action="append",default=[],metavar="IP[:PORT]",help="Optional SSH restriction (repeatable, default: all destinations)")
    args = parser.parse_args()
    if not on_ready:
        updates.redirect(args.data.resolve()/"server-updates",VERSION)
    hosts = []
    if args.terminal or args.ssh_host:
        if not (args.terminal and args.https):
            parser.error("SSH requires --https IP --terminal")
        try:
            from .terminal import endpoint
            hosts = sorted(set(map(endpoint,args.ssh_host or [])))
        except ImportError as exc:
            parser.error(f"Install csp-lab-view[terminal] on this server ({exc})")
        except ValueError:
            parser.error("Use --ssh-host HOST[:port] for each SSH server")
    args.host = args.host or ("0.0.0.0" if args.start else "127.0.0.1")
    if args.https is not None:
        import ipaddress
        try:
            if ipaddress.IPv4Address(args.https).is_unspecified:
                raise ValueError
        except ValueError:
            parser.error("--https requires the IPv4 address used by clients, e.g. --https 192.168.0.20")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    if not args.https and args.host not in ("127.0.0.1","localhost"):
        if not (args.http or args.start):
            parser.error("Use --start or --http for network access")
        print("Warning: HTTP is unencrypted. Restrict access to a trusted LAN or VPN.")
    args.data.mkdir(mode=0o700, parents=True, exist_ok=True)
    DB = args.data / "runs.db"
    setup()
    address = (args.host, args.port)
    scheme = "https" if args.https else "http"
    if args.https:
        import shutil
        import subprocess
        from .tls import SecureServer
        if not shutil.which("openssl"):
            parser.error("HTTPS requires openssl on the server (Ubuntu: sudo apt install openssl)")
        try:
            instance = SecureServer(address, Handler, args.data, args.https)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            parser.error(f"HTTPS startup failed: {error}")
        print("Client CA file:", instance.data / "certificates" / "ca.crt")
    else:
        instance = Server(address, Handler)
    with instance as server:
        server.terminal_enabled = args.terminal
        server.ssh_hosts = hosts
        host = args.host
        if host == "0.0.0.0":
            print(f"Listening on all interfaces. Remote URL: {scheme}://{args.https or '<server-ip>'}:{args.port}")
            host = "127.0.0.1"
        print(f"CSP Lab View {scheme}://{host}:{args.port}")
        wheel = Path.cwd()/WHEEL
        if wheel.is_file() and not wheel.is_symlink():
            server.wheel=wheel.read_bytes()
            print("Local pip package: /packages/"+WHEEL)
        print("Training clients: set CSP_LAB_VIEW_PASSWORD to the dashboard password.", flush=True)
        manager=server.updates=updates.Manager(server,DB,VERSION)
        if on_ready:
            on_ready()
            manager.state=updates.read_state(manager.root)
            manager.message=manager.state["message"]
        server.serve_forever()
    if manager.restart:
        manager.replace()
