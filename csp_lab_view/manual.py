"""Manual runs and atomic, per-metric imports for existing runs."""
import csv
import hashlib
import io
import json
import math
import secrets

from . import server


def create(db, project, d):
    event = server.validate({**d,"status":d.get("status","finished"),"metrics":{}})
    pair = project,json.dumps([event[k] for k in ("run","user","host")])
    if db.execute("SELECT 1 FROM owners WHERE project=? AND run=? AND source!='deleted'",pair).fetchone():
        raise FileExistsError
    event["created"] = event["time"]
    db.execute("INSERT OR REPLACE INTO owners VALUES(?,?,?)",(*pair,"ui:"+secrets.token_hex(16)))
    db.execute("INSERT OR REPLACE INTO created VALUES(?,?,?)",(*pair,event["time"]))
    db.execute("INSERT OR REPLACE INTO latest VALUES(?,?,?,?)",(*pair,event["status"],event["time"]))
    db.execute("DELETE FROM events WHERE project=? AND run=? AND step=-1",pair)
    db.execute("INSERT INTO events(project,run,payload) VALUES(?,?,?)",(*pair,json.dumps(event)))
    n = db.execute("SELECT count(*) FROM owners WHERE project=? AND source!='deleted'",(project,)).fetchone()[0]
    db.execute("INSERT INTO prefs VALUES(?,'color',?,?)",(*pair,json.dumps(server.PALETTE[(n-1)%len(server.PALETTE)])))
    server.touch(db,project)
    db.execute("UPDATE profile SET revision=revision+1 WHERE project=?",(project,))


def parse(d):
    if "csv" not in d:
        metric = server.name(d["metric"])
        point = server.validate({"run":d["run"],"metrics":{metric:d["value"]},"step":d["step"]})
        return [metric],{point["step"]:point["metrics"]},{}
    text = d["csv"]
    if not isinstance(text,str):
        raise ValueError
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"),newline=""),strict=True)
    head = next(reader,[])
    if not 2<=len(head)<=257 or head[0].strip().lower()!="epoch":
        raise ValueError("첫 열은 epoch, 다음 열부터는 지표 이름을 입력하세요. 지표는 최대 256개입니다.")
    names = [server.name(h) for h in head[1:]]
    if len(set(names))!=len(names):
        raise ValueError("중복된 지표 이름이 있습니다.")
    rows,invalid = {},{}
    for row in reader:
        if not any(s.strip() for s in row):
            continue
        line = reader.line_num
        if len(row)!=len(head) or not row[0].strip().isdecimal():
            raise ValueError(f"{line}행의 열 수 또는 Epoch를 확인하세요.")
        step = int(row[0])
        if step>=2**53 or step in rows:
            raise ValueError(f"{line}행의 Epoch가 너무 크거나 중복되었습니다.")
        if len(rows)>=50000:
            raise ValueError("한 번에 최대 50,000행을 추가할 수 있습니다.")
        values = rows[step] = {}
        for key,cell in zip(names,row[1:]):
            if not cell.strip():
                continue
            try:
                value = float(cell)
                if not math.isfinite(value):
                    raise ValueError
                values[key] = value
            except ValueError:
                invalid.setdefault(key,line)
    if not rows:
        raise ValueError("CSV에 값이 없습니다.")
    return names,rows,invalid


def metrics(db, project, d):
    pair = project,json.dumps([server.name(d[k]) for k in ("run","user","host")])
    latest = db.execute("""SELECT payload FROM events WHERE project=? AND run=?
                          AND (step IS NULL OR step>=0) ORDER BY id DESC LIMIT 1""",pair).fetchone()
    if not latest:
        raise FileNotFoundError
    base = json.loads(latest[0])
    names,rows,invalid = parse(d)
    columns = {k:dict(name=k,cells=0,overwrites=0,invalid=invalid.get(k)) for k in names}
    selected = d.get("selected",[])
    apply = d["action"]=="importMetrics"
    if apply and (not isinstance(selected,list) or not selected or not set(selected)<=set(names)-invalid.keys()):
        raise ValueError("추가할 숫자 지표를 선택하세요.")
    selected = set(selected)
    digest = hashlib.sha256()
    digest.update(json.dumps([pair,base.get("created"),names]).encode())
    saved = size = 0
    for step,values in rows.items():
        row = db.execute("SELECT id,payload FROM events WHERE project=? AND run=? AND step=?",(*pair,step)).fetchone()
        point = json.loads(row[1]) if row else dict(base,step=step,metrics={},begin=False)
        if not row:
            point.pop("pointTime",None)
        current = point["metrics"]
        digest.update(json.dumps([step,values,[current.get(k) for k in values]]).encode())
        for k in values:
            columns[k]["cells"]+=1
            columns[k]["overwrites"]+=int(k in current)
        if not apply:
            continue
        changes = {k:v for k,v in values.items() if k in selected}
        if not changes:
            continue
        current.update(changes)
        if len(current)>256:
            raise ValueError(f"Epoch {step}의 지표가 256개를 초과합니다.")
        payload = json.dumps(point,ensure_ascii=False)
        size += len(payload.encode())
        if size>64*1024*1024:
            raise ValueError("저장할 데이터가 64 MB를 초과합니다. CSV를 나누어 추가하세요.")
        if row:
            db.execute("UPDATE events SET payload=? WHERE id=?",(payload,row[0]))
        else:
            db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,?,?)",(*pair,step,payload))
        saved+=len(changes)
    if not apply:
        return dict(columns=list(columns.values()),preview=digest.hexdigest())
    if not saved:
        raise ValueError("선택한 열에 추가할 값이 없습니다.")
    if d.get("preview")!=digest.hexdigest():
        raise FileExistsError
    db.execute("UPDATE profile SET revision=revision+1 WHERE project=?",(project,))
    return dict(saved=saved)
