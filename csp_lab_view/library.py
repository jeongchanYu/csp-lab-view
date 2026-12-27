"""Transactional run operations, recoverable deletion and exports."""
import base64
import csv
import hashlib
import io
import json
import secrets
import time
import zipfile
import zlib


class Conflict(Exception):
    pass


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS run_meta(
        project TEXT,run TEXT,uid TEXT UNIQUE,note TEXT DEFAULT '',tags TEXT DEFAULT '[]',
        locked INTEGER DEFAULT 0,dirs TEXT DEFAULT '[]',PRIMARY KEY(project,run));
    CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY,uid TEXT,stamp INTEGER,ip TEXT,detail TEXT);
    CREATE INDEX IF NOT EXISTS changes_run ON changes(uid,id);
    CREATE TABLE IF NOT EXISTS trash(id INTEGER PRIMARY KEY AUTOINCREMENT,stamp INTEGER,kind TEXT,
        project TEXT,run TEXT,uid TEXT,label TEXT,data BLOB);
    CREATE TABLE IF NOT EXISTS retention(id INTEGER PRIMARY KEY,days INTEGER);
    INSERT OR IGNORE INTO retention VALUES(1,30);
    """)
    cleanup(db)


def cleanup(db):
    db.execute("DELETE FROM trash WHERE stamp<=?-(SELECT days FROM retention)*86400",(int(time.time()),))


def ident(d):
    from .server import name
    return name(d["project"]),json.dumps([name(d[k]) for k in ("run","user","host")])


def exists(db,pair):
    return db.execute("SELECT 1 FROM owners WHERE project=? AND run=? AND source!='deleted'",pair).fetchone()


def unlocked(db,pair):
    if db.execute("SELECT 1 FROM run_meta WHERE project=? AND run=? AND locked=1",pair).fetchone():
        raise Conflict("잠긴 런입니다. 먼저 잠금을 해제하세요.")


def meta(db,pair):
    if not exists(db,pair):
        raise Conflict("런이 삭제되었거나 이동되었습니다.")
    db.execute("INSERT OR IGNORE INTO run_meta(project,run,uid) VALUES(?,?,?)",(*pair,secrets.token_hex(16)))
    uid,note,tags,locked,dirs=db.execute("SELECT uid,note,tags,locked,dirs FROM run_meta WHERE project=? AND run=?",pair).fetchone()
    return dict(uid=uid,note=note,tags=json.loads(tags),locked=bool(locked),dirs=json.loads(dirs))


def log(db,pair,ip,detail):
    uid=meta(db,pair)["uid"]
    db.execute("INSERT INTO changes VALUES(NULL,?,?,?,?)",(uid,int(time.time()*1000),ip,detail[:1500]))


def bump(db,p):
    db.execute("UPDATE profile SET revision=revision+1 WHERE project=?",(p,))


def recycle(db,pair,kind,label,data):
    uid=meta(db,pair)["uid"] if pair[1] else ""
    packed=zlib.compress(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode(),3)
    db.execute("INSERT INTO trash VALUES(NULL,?,?,?,?,?,?,?)",(int(time.time()),kind,*pair,uid,label,packed))


RUN_TABLES=("created","latest","param_edits","code_files","run_meta")
RUN_PREFS="kind IN ('color','overlay','detail','pin')"


def snapshot(db,pair):
    result={t:db.execute(f"SELECT * FROM {t} WHERE project=? AND run=?",pair).fetchone() for t in RUN_TABLES}
    result["events"]=db.execute("SELECT step,payload FROM events WHERE project=? AND run=? AND (step>=0 OR step IS NULL) ORDER BY id",pair).fetchall()
    result["prefs"]=db.execute(f"SELECT kind,value FROM prefs WHERE project=? AND item=? AND {RUN_PREFS}",pair).fetchall()
    result["sample"]=db.execute("SELECT source FROM owners WHERE project=? AND run=?",pair).fetchone()[0]=="sample"
    return result


def archive_run(db,pair,ip):
    unlocked(db,pair)
    log(db,pair,ip,"런 삭제")
    recycle(db,pair,"run","런 전체",snapshot(db,pair))
    db.execute("DELETE FROM run_meta WHERE project=? AND run=?",pair)


def archive_project(db,p,ip):
    from .server import remove_project
    if db.execute("SELECT 1 FROM run_meta WHERE project=? AND locked=1",(p,)).fetchone():
        raise Conflict("프로젝트에 잠긴 런이 있습니다.")
    profile=db.execute("SELECT icon,color FROM profile WHERE project=?",(p,)).fetchone()
    if not profile:
        raise Conflict("프로젝트가 없습니다.")
    prefs=db.execute(f"SELECT kind,item,value FROM prefs WHERE project=? AND NOT ({RUN_PREFS})",(p,)).fetchall()
    runs={}
    for r, in db.execute("SELECT run FROM owners WHERE project=? AND source!='deleted'",(p,)):
        log(db,(p,r),ip,"프로젝트 삭제")
        runs[r]=snapshot(db,(p,r))
    recycle(db,(p,""),"project",f"프로젝트 · 런 {len(runs)}개",dict(profile=profile,prefs=prefs,runs=runs))
    remove_project(db,p)


def reserve(db,pair):
    if not db.execute("SELECT 1 FROM projects WHERE name=?",(pair[0],)).fetchone():
        raise Conflict("대상 프로젝트가 없습니다. 프로젝트를 먼저 복구하세요.")
    if exists(db,pair):
        raise Conflict("같은 이름·사용자·서버의 런이 이미 있습니다.")
    db.execute("DELETE FROM owners WHERE project=? AND run=?",pair)
    db.execute("DELETE FROM events WHERE project=? AND run=? AND step=-1",pair)


def restore_run(db,pair,data,ip):
    reserve(db,pair)
    source="sample" if data["sample"] else "ui:"+secrets.token_hex(16)
    db.execute("INSERT INTO owners VALUES(?,?,?)",(*pair,source))
    for t in RUN_TABLES:
        row=data[t]
        if row:
            if t=="latest" and row[2]=="running":
                row[2]="stopped"
            db.execute(f"INSERT INTO {t} VALUES("+",".join("?" for _ in row)+")",(*pair,*row[2:]))
    for step,raw in data["events"]:
        event=json.loads(raw)
        if event["status"]=="running":
            event["status"]="stopped"
        db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,?,?)",(*pair,step,json.dumps(event)))
    for k,v in data["prefs"]:
        db.execute("INSERT INTO prefs VALUES(?,?,?,?)",(pair[0],k,pair[1],v))
    log(db,pair,ip,"런 복구")
    bump(db,pair[0])


def trash_view(db):
    cleanup(db)
    return dict(days=db.execute("SELECT days FROM retention").fetchone()[0],
        entries=[dict(id=i,time=t,kind=k,project=p,run=json.loads(r) if r else [],label=l,size=n)
            for i,t,k,p,r,l,n in db.execute("SELECT id,stamp,kind,project,run,label,length(data) FROM trash ORDER BY id DESC")])


def trash_action(db,d,ip):
    from .server import touch
    cleanup(db)
    if d["action"]=="retention":
        if type(d["days"])!=int or not 1<=d["days"]<=3650:
            raise ValueError
        db.execute("UPDATE retention SET days=?",(d["days"],))
        cleanup(db)
        return
    if d["action"]=="emptyTrash":
        db.execute("DELETE FROM trash WHERE id<=?",(d["through"],))
        return
    row=db.execute("SELECT kind,project,run,uid,label,data FROM trash WHERE id=?",(d["id"],)).fetchone()
    if not row:
        raise Conflict("이미 처리됐거나 보관 기간이 지났습니다.")
    kind,p,r,uid,label,packed=row
    if d["action"]=="restore":
        data=json.loads(zlib.decompress(packed))
        if kind=="project":
            if db.execute("SELECT 1 FROM projects WHERE name=?",(p,)).fetchone():
                raise Conflict("같은 이름의 프로젝트가 있습니다.")
            db.execute("INSERT INTO projects VALUES(?)",(p,))
            touch(db,p)
            db.execute("UPDATE profile SET icon=?,color=? WHERE project=?",(*data["profile"],p))
            for pref in data["prefs"]:
                db.execute("INSERT INTO prefs VALUES(?,?,?,?)",(p,*pref))
            for run,item in data["runs"].items():
                restore_run(db,(p,run),item,ip)
        elif kind=="run":
            restore_run(db,(p,r),data,ip)
        else:
            pair=db.execute("SELECT project,run FROM run_meta WHERE uid=?",(uid,)).fetchone()
            if not pair:
                raise Conflict("원래 런을 먼저 복구하세요.")
            unlocked(db,pair)
            if kind=="files":
                files,_=get_files(db,pair)
                dirs=set(meta(db,pair)["dirs"])
                if files.keys() & data["files"].keys() or dirs.intersection(data["dirs"]):
                    raise Conflict("같은 경로가 이미 있습니다.")
                save_files(db,pair,{**files,**data["files"]},dirs.union(data["dirs"]))
            else:
                restore_metrics(db,pair,data)
            log(db,pair,ip,"복구 · "+label)
            bump(db,pair[0])
    elif d["action"]!="purge":
        raise ValueError
    db.execute("DELETE FROM trash WHERE id=?",(d["id"],))


def transfer(db,pair,d,ip):
    from .server import assign_run_color,name,touch
    p,r=pair
    dst=name(d["target"])
    if d["action"]=="move":
        reserve(db,(dst,r))
        for t in (*RUN_TABLES,"notices","events","owners","current_execution"):
            db.execute(f"UPDATE {t} SET project=? WHERE project=? AND run=?",(dst,p,r))
        db.execute(f"UPDATE prefs SET project=? WHERE project=? AND item=? AND {RUN_PREFS}",(dst,p,r))
        db.execute("UPDATE executions SET project=? WHERE id IN (SELECT execution FROM current_execution WHERE project=? AND run=?)",(dst,dst,r))
        db.execute("INSERT INTO owners VALUES(?,?,'deleted')",pair)
        bump(db,p)
        log(db,(dst,r),ip,f"런 이동 · {p} → {dst}")
    else:
        info=meta(db,pair)
        title=name(d["newName"])
        new=(dst,json.dumps([title,*json.loads(r)[1:]]))
        reserve(db,new)
        row=last_point(db,pair)
        params=row["params"] if d["params"] else {}
        now=int(time.time()*1000)
        db.execute("INSERT INTO owners VALUES(?,?,?)",(*new,"ui:"+secrets.token_hex(16)))
        db.execute("INSERT INTO created VALUES(?,?,?)",(*new,now))
        assign_run_color(db,new)
        db.execute("INSERT INTO latest VALUES(?,?,'finished',?)",(*new,now))
        if d["metrics"]:
            for step,raw in db.execute("SELECT step,payload FROM events WHERE project=? AND run=? AND step>=0 ORDER BY id",pair):
                point=json.loads(raw)
                point.update(run=title,params=params,created=now,status="finished")
                db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,?,?)",(*new,step,json.dumps(point)))
        row.update(run=title,params=params,created=now,time=now,status="finished",metrics={},begin=False)
        db.execute("INSERT INTO events(project,run,payload) VALUES(?,?,?)",(*new,json.dumps(row)))
        if d["files"]:
            db.execute("INSERT INTO code_files SELECT ?,?,files FROM code_files WHERE project=? AND run=?",(*new,*pair))
        meta(db,new)
        db.execute("UPDATE run_meta SET note=?,tags=?,dirs=? WHERE project=? AND run=?",
                   (info["note"],json.dumps(info["tags"]),json.dumps(info["dirs"] if d["files"] else []),*new))
        if d["metrics"]:
            db.execute("INSERT INTO prefs SELECT ?,kind,?,value FROM prefs WHERE project=? AND item=? AND kind IN ('overlay','detail')",(*new,*pair))
        log(db,new,ip,f"런 복제 · {p} / {json.loads(r)[0]}")
        log(db,pair,ip,f"복제본 생성 · {dst} / {title}")
        r=new[1]
    touch(db,dst)
    bump(db,dst)
    return dict(project=dst,id=json.loads(r))


def last_point(db,pair):
    return json.loads(db.execute("SELECT payload FROM events WHERE project=? AND run=? AND (step IS NULL OR step>=0) ORDER BY id DESC LIMIT 1",pair).fetchone()[0])


def get_files(db,pair):
    row=db.execute("SELECT files FROM code_files WHERE project=? AND run=?",pair).fetchone()
    raw=row[0] if row else ""
    folders=db.execute("SELECT dirs FROM run_meta WHERE project=? AND run=?",pair).fetchone()
    dirs=folders[0] if folders else "[]"
    return (json.loads(raw) if raw else {}),hashlib.sha256((raw+dirs).encode()).hexdigest()


def checked_path(path):
    if (not isinstance(path,str) or not path.isprintable() or len(path)>1024 or len(path.split("/"))>100
        or "\\" in path or ":" in path or any(x.rstrip(". ")=="" for x in path.split("/"))):
        raise Conflict("유효한 상대 경로를 입력하세요.")
    return path


def save_files(db,pair,files,dirs):
    from .server import validate_files
    if len(dirs)>2048:
        raise Conflict("폴더는 2,048개까지 저장할 수 있습니다.")
    validate_files(files)
    for path in dirs:
        checked_path(path)
        if any("/".join(path.split("/")[:i]) in files for i in range(1,len(path.split("/"))+1)):
            raise Conflict("파일과 폴더의 경로가 겹칩니다.")
    db.execute("INSERT OR REPLACE INTO code_files VALUES(?,?,?)",(*pair,json.dumps(files,ensure_ascii=False)))
    db.execute("UPDATE run_meta SET dirs=? WHERE project=? AND run=?",(json.dumps(sorted(dirs)),*pair))


def directories(files,dirs):
    result=set(dirs)
    for path in [*files,*dirs]:
        parts=path.split("/")
        result.update("/".join(parts[:i]) for i in range(1,len(parts)))
    return result


def selection(files,dirs,d):
    paths=d["paths"]
    if paths is None:
        return set(files),directories(files,dirs)
    if not isinstance(paths,list) or not paths:
        raise ValueError
    available=directories(files,dirs)
    selected,folders=set(),set()
    for path in paths:
        if path.endswith("/") and path[:-1] in available:
            selected.update(k for k in files if k.startswith(path))
            folders.update(k for k in available if (k+"/").startswith(path))
        elif path in files:
            selected.add(path)
        else:
            raise Conflict("파일 목록이 변경되었습니다. 새로고침하세요.")
    return selected,folders


def change_files(db,pair,d,info):
    files,version=get_files(db,pair)
    if d.get("version")!=version:
        raise Conflict("파일 목록이 변경되었습니다. 새로고침하세요.")
    dirs=set(info["dirs"])
    available=directories(files,dirs)
    action=d["action"]
    if action=="folder":
        target=checked_path(d["target"])
        if target in available or target in files:
            raise Conflict("같은 경로가 있습니다.")
        dirs.add(target)
        label="폴더 생성 · "+target
    elif action=="fileMove":
        source=d["source"]
        paths,folders=selection(files,dirs,dict(paths=[source]))
        target=checked_path(d["target"])
        parent=source.rstrip("/").rpartition("/")[0]
        if parent:
            dirs.add(parent)
        if target in files or target in available or (source.endswith("/") and target.startswith(source)):
            raise Conflict("같은 경로가 있거나 자신의 하위 폴더입니다.")
        def dest(path):
            return target+path[len(source.rstrip("/")):]
        for path in paths:
            files[dest(path)]=files.pop(path)
        dirs.difference_update(folders)
        if source.endswith("/"):
            dirs.update(dest(path) for path in folders)
        label=f"경로 변경 · {source} → {target}"
    else:
        paths,folders=selection(files,dirs,d)
        if not paths and not folders:
            raise Conflict("삭제할 항목이 없습니다.")
        parents={path.rpartition("/")[0] for path in paths|folders}
        dirs.update(parents-{""}-folders)
        label=f"파일 {len(paths)}개 · 폴더 {len(folders)}개 삭제 · "+", ".join(sorted(paths|folders)[:5])
        recycle(db,pair,"files",label,dict(files={k:files.pop(k) for k in paths},dirs=list(folders)))
        dirs.difference_update(folders)
    save_files(db,pair,files,dirs)
    return label


def points(db,pair):
    for i,step,raw in db.execute("SELECT id,step,payload FROM events WHERE project=? AND run=? AND step>=0 ORDER BY step",pair):
        yield i,step,json.loads(raw)


def export(db,pair,d):
    if not exists(db,pair):
        raise Conflict("런을 찾을 수 없습니다.")
    files,_=get_files(db,pair)
    record=db.execute("SELECT note,tags,dirs FROM run_meta WHERE project=? AND run=?",pair).fetchone() or ("","[]","[]")
    whole=d["action"]=="export"
    selected,dirs=selection(files,json.loads(record[2]),dict(paths=None) if whole else d)
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as archive:
        if whole:
            point=last_point(db,pair)
            summary=dict(project=pair[0],note=record[0],tags=json.loads(record[1]))
            summary.update({k:point.get(k) for k in ("run","user","host","status","created","time")})
            if summary["status"]=="running" and summary["time"]<time.time()*1000-75000:
                summary["status"]="stopped"
            archive.writestr("run.json",json.dumps(summary,ensure_ascii=False,indent=2))
            archive.writestr("params.json",json.dumps(point["params"],ensure_ascii=False,indent=2))
            keys=sorted({k for _,_,pt in points(db,pair) for k in pt["metrics"]})
            with archive.open("metrics.csv","w") as raw, io.TextIOWrapper(raw,encoding="utf-8-sig",newline="") as stream:
                writer=csv.writer(stream)
                writer.writerow(["epoch",*["'"+k if k.startswith(("=","+","-","@")) else k for k in keys]])
                for _,step,pt in points(db,pair):
                    writer.writerow([step,*[pt["metrics"].get(k,"") for k in keys]])
        prefix="code/" if whole else ""
        for folder in sorted(dirs):
            archive.writestr(prefix+checked_path(folder)+"/",b"")
        for path in sorted(selected):
            data=files[path]
            archive.writestr(prefix+checked_path(path),data if isinstance(data,str) else base64.b64decode(data["base64"]))
    return out.getvalue()


def rename_widgets(db,pair,old,new):
    p,r=pair
    shared=db.execute("""SELECT 1 FROM events e,json_each(e.payload,'$.metrics') m
           WHERE project=? AND run!=? AND step>=0 AND m.key=? LIMIT 1""",(p,r,old)).fetchone()
    for kind in ("chart","box","widgetMin","widgetMax","size"):
        db.execute("INSERT OR IGNORE INTO prefs SELECT project,kind,?,value FROM prefs WHERE project=? AND kind=? AND item=?",(new,p,kind,old))
        if not shared:
            db.execute("DELETE FROM prefs WHERE project=? AND kind=? AND item=?",(p,kind,old))
    for kind,item,raw in db.execute("""SELECT kind,item,value FROM prefs WHERE project=?
             AND (kind='dashboard' OR (kind IN ('detail','overlay') AND item=?))""",(p,r)).fetchall():
        data=json.loads(raw)
        keep=bool(shared and kind=="dashboard")
        def update(keys):
            return list(dict.fromkeys(
                v for k in keys for v in (([old,new] if keep else [new]) if k==old else [k])))
        def colors(mapping):
            if old in mapping:
                mapping.setdefault(new,mapping[old])
                if not keep:
                    del mapping[old]
        if kind=="overlay":
            colors(data)
        else:
            data["known"]=update(data["known"])
            for w in data["items"]:
                w["metrics"]=update(w["metrics"])
                colors(w["colors"])
        db.execute("UPDATE prefs SET value=? WHERE project=? AND kind=? AND item=?",(json.dumps(data),p,kind,item))


def change_metrics(db,pair,d):
    from .server import name,validate
    action=d["action"]
    old=name(d["metric"]) if d.get("metric") is not None else None
    if action=="cells":
        edits=d["edits"]
        if not isinstance(edits,list) or not 1<=len(edits)<=10000:
            raise ValueError
        grouped={}
        for e in edits:
            k=name(e["metric"])
            validate(dict(run="r",step=e["step"],metrics={k:e["value"]}))
            grouped.setdefault(e["step"],{})[k]=e
        for step,changes in grouped.items():
            row=db.execute("SELECT id,payload FROM events WHERE project=? AND run=? AND step=?",(*pair,step)).fetchone()
            if not row:
                raise Conflict("Epoch가 변경되었습니다.")
            item=json.loads(row[1])
            for k,e in changes.items():
                if item["metrics"].get(k)!=e["previous"]:
                    raise Conflict("값이 변경되었습니다. 새로고침하세요.")
                item["metrics"][k]=e["value"]
            if len(item["metrics"])>256:
                raise ValueError
            db.execute("UPDATE events SET payload=? WHERE id=?",(json.dumps(item),row[0]))
        return f"표 편집 · {len(edits)}개 값 · "+", ".join(sorted({e["metric"] for e in edits})[:8])
    copying=action in ("renameMetric","copyMetric")
    if copying:
        new=name(d["target"])
        if not old or db.execute("""SELECT 1 FROM events e,json_each(e.payload,'$.metrics') m
            WHERE project=? AND run=? AND step>=0 AND m.key=? LIMIT 1""",(*pair,new)).fetchone():
            raise Conflict("지표 이름이 이미 사용 중입니다.")
    steps=set(d["steps"]) if d.get("steps") is not None else None
    low,high=d.get("low",0),d.get("high",2**53)
    if not 0<=low<=high<=2**53:
        raise ValueError
    backup=[]
    latest=last_point(db,pair)
    changed=0
    for i,step,point in points(db,pair):
        values=point["metrics"]
        if (old and old not in values) or not low<=step<=high or (steps is not None and step not in steps):
            continue
        if copying:
            values[new]=values[old]
            if action=="renameMetric":
                del values[old]
            if len(values)>256:
                raise Conflict("Epoch당 최대 256개 지표를 저장할 수 있습니다.")
            changed+=1
        else:
            removed={old:values.pop(old)} if old else dict(values)
            if not old:
                values.clear()
            backup.append([step,point.get("pointTime",point["time"]),removed])
            changed+=len(removed)
        if values:
            db.execute("UPDATE events SET payload=? WHERE id=?",(json.dumps(point),i))
        else:
            db.execute("DELETE FROM events WHERE id=?",(i,))
    if not changed:
        raise Conflict("해당하는 지표가 없습니다.")
    if copying:
        if action=="renameMetric":
            rename_widgets(db,pair,old,new)
        return ("지표 이름 변경" if action=="renameMetric" else "지표 복제")+f" · {old} → {new}"
    if changed!=d["count"]:
        raise Conflict("삭제 대상이 변경되었습니다. 새로고침하세요.")
    if not db.execute("SELECT 1 FROM events WHERE project=? AND run=? AND step IS NULL",pair).fetchone():
        latest.update(step=0,metrics={},begin=False)
        latest.pop("pointTime",None)
        db.execute("INSERT INTO events(project,run,payload) VALUES(?,?,?)",(*pair,json.dumps(latest)))
    label=f"{old or '전체 지표'} · {changed}개 값 삭제 · Epoch "+", ".join(str(t[0]) for t in backup[:8])
    recycle(db,pair,"metrics",label,backup)
    return label


def restore_metrics(db,pair,data):
    base=last_point(db,pair)
    for step,stamp,values in data:
        row=db.execute("SELECT id,payload FROM events WHERE project=? AND run=? AND step=?",(*pair,step)).fetchone()
        if row:
            point=json.loads(row[1])
            if point["metrics"].keys() & values.keys() or len(point["metrics"])+len(values)>256:
                raise Conflict(f"Epoch {step}에 같은 지표가 있거나 지표 수 제한을 초과합니다.")
            point["metrics"].update(values)
            db.execute("UPDATE events SET payload=? WHERE id=?",(json.dumps(point),row[0]))
        else:
            point=dict(base,step=step,metrics=values,pointTime=stamp,begin=False)
            db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,?,?)",(*pair,step,json.dumps(point)))


def set_locks(db,d,ip):
    from .server import name
    project, locked, batch = name(d["project"]), d["locked"], d.get("batch",[d])
    if type(locked)!=bool or not isinstance(batch,list) or not batch:
        raise ValueError
    changed=0
    for entry in batch:
        if not isinstance(entry,dict):
            raise ValueError
        pair=ident(dict(entry,project=project))
        if meta(db,pair)["locked"]==locked:
            continue
        db.execute("UPDATE run_meta SET locked=? WHERE project=? AND run=?",(int(locked),*pair))
        log(db,pair,ip,"런 잠금" if locked else "잠금 해제")
        changed+=1
    if changed:
        bump(db,project)
    revision=db.execute("SELECT revision FROM profile WHERE project=?",(project,)).fetchone()[0]
    return dict(changed=changed,revision=revision)


def manage(db,d,ip):
    action=d["action"]
    if action=="lock":
        return set_locks(db,d,ip)
    pair=ident(d)
    info=meta(db,pair)
    if action=="changes":
        return db.execute("SELECT stamp,ip,detail FROM changes WHERE uid=? ORDER BY id DESC",(info["uid"],)).fetchall()
    if action!="duplicate":
        unlocked(db,pair)
    if action in ("move","duplicate"):
        return transfer(db,pair,d,ip)
    if action=="notes":
        from .server import name
        if not isinstance(d["note"],str) or len(d["note"])>20000 or not isinstance(d["tags"],list) or len(d["tags"])>50:
            raise ValueError
        tags=list(dict.fromkeys(name(k) for k in d["tags"]))
        db.execute("UPDATE run_meta SET note=?,tags=? WHERE project=? AND run=?",(d["note"],json.dumps(tags),*pair))
        label="메모 및 태그 수정"
    elif action in ("folder","fileMove","deleteFiles"):
        label=change_files(db,pair,d,info)
    elif action in ("renameMetric","copyMetric","deleteMetrics","cells"):
        label=change_metrics(db,pair,d)
    else:
        raise ValueError
    log(db,pair,ip,label)
    bump(db,pair[0])
    return {}
