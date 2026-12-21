"""Execution history independent of removable runs. All timestamps in milliseconds."""
import json
import time


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS executions(
        id INTEGER PRIMARY KEY, project TEXT, user TEXT, host TEXT,
        started INTEGER, last INTEGER, status TEXT, estimated INTEGER);
    CREATE TABLE IF NOT EXISTS spans(
        id INTEGER PRIMARY KEY, execution INTEGER, start INTEGER, end INTEGER);
    CREATE INDEX IF NOT EXISTS by_execution ON spans(execution,id);
    CREATE TABLE IF NOT EXISTS current_execution(
        project TEXT, run TEXT, execution INTEGER, PRIMARY KEY(project,run));
    """)
    if not db.execute("INSERT OR IGNORE INTO flags VALUES('executionHistory1')").rowcount:
        return
    rows = db.execute("""SELECT o.project,o.run,c.stamp,l.status,l.stamp
        FROM owners o JOIN created c USING(project,run) LEFT JOIN latest l USING(project,run)
        WHERE o.source NOT IN ('sample','deleted') AND o.source NOT LIKE 'ui:%'""")
    for project, run, first, status, last in rows:
        if last is None or status=="stopped":
            row = db.execute("""SELECT payload FROM events WHERE project=? AND run=?
                AND (step IS NULL OR step>=0) ORDER BY id DESC LIMIT 1""", (project,run)).fetchone()
            if not row:
                continue
            event = json.loads(row[0])
            last, status = event["time"], status or event["status"]
        create(db, (project,run), first, max(last,first), status, 1)
    expire(db, int(time.time()*1000))


def create(db, pair, first, last, status, estimated=0):
    _, user, host = json.loads(pair[1])
    key = db.execute("INSERT INTO executions VALUES(NULL,?,?,?,?,?,?,?)",
                     (pair[0],user,host,first,last,status,estimated)).lastrowid
    db.execute("INSERT INTO spans VALUES(NULL,?,?,?)", (key,first,last))
    db.execute("INSERT OR REPLACE INTO current_execution VALUES(?,?,?)", (*pair,key))


def expire(db, now):
    db.execute("UPDATE executions SET status='stopped' WHERE status='running' AND last<?", (now-75000,))


def detach(db, project, run=None):
    condition, args = ("project=?", (project,)) if run is None else ("project=? AND run=?", (project,run))
    db.execute(f"""UPDATE executions SET status='stopped' WHERE status='running'
        AND id IN (SELECT execution FROM current_execution WHERE {condition})""", args)
    db.execute(f"DELETE FROM current_execution WHERE {condition}", args)


def record(db, pair, event, restart):
    now, status = event["time"], event["status"]
    if restart:
        detach(db, *pair)
    row = db.execute("""SELECT id,last FROM executions JOIN current_execution c ON c.execution=id
                        WHERE c.project=? AND c.run=?""", pair).fetchone()
    if not row:
        create(db, pair, now, now, status)
        return
    key, last = row
    now = max(last, now)
    # A resumed heartbeat starts another interval, never bill the silent gap.
    if now-last > 75000:
        db.execute("INSERT INTO spans VALUES(NULL,?,?,?)", (key,now,now))
    else:
        db.execute("UPDATE spans SET end=? WHERE id=(SELECT max(id) FROM spans WHERE execution=?)", (now,key))
    db.execute("UPDATE executions SET last=?,status=? WHERE id=?", (now,status,key))


def edit(db, project, old, new, status):
    _, user, host = json.loads(new)
    db.execute("""UPDATE executions SET user=?,host=?,status=coalesce(?,status)
        WHERE id=(SELECT execution FROM current_execution WHERE project=? AND run=?)""",
        (user,host,status,project,old))
    db.execute("UPDATE current_execution SET run=? WHERE project=? AND run=?", (new,project,old))


def rename_project(db, old, new):
    db.execute("""UPDATE executions SET project=? WHERE id IN
        (SELECT execution FROM current_execution WHERE project=?)""", (new,old))
    db.execute("UPDATE current_execution SET project=? WHERE project=?", (new,old))


def reset(db):
    for table in ("current_execution","spans","executions"):
        db.execute(f"DELETE FROM {table}")
    now = int(time.time()*1000)
    for p,r in db.execute("""SELECT project,run FROM latest JOIN owners USING(project,run)
            WHERE status='running' AND stamp>=? AND source NOT IN ('deleted','sample') AND source NOT LIKE 'ui:%'""",(now-75000,)):
        create(db,(p,r),now,now,"running")


def report(db, start, end):
    rows = db.execute("""SELECT e.id,e.project,e.user,e.host,e.started,e.last,e.status,e.estimated,
            s.start,s.end FROM executions e JOIN spans s ON e.id=s.execution
            WHERE s.end>=? AND s.start<? ORDER BY s.start""", (start,end))
    return [list(row) for row in rows]
