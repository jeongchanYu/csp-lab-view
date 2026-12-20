"""A removable example project. Only inserted once, on the first dashboard visit."""
import json
import math
import time

SOURCE = """import math

def metrics(epoch, speed):
    loss = math.exp(-epoch / speed)
    return {
        "train/loss": loss + 0.04,
        "test/loss": loss + 0.11 + 0.02 * math.sin(epoch / 3),
        "train/accuracy": 0.98 - 0.6 * loss,
        "test/accuracy": 0.94 - 0.62 * loss,
    }
"""


def seed(db, palette, large=False):
    flag = "demo100" if large else "demo"
    if db.execute("SELECT 1 FROM flags WHERE key=?", (flag,)).fetchone():
        return
    db.execute("BEGIN IMMEDIATE")
    if not db.execute("INSERT OR IGNORE INTO flags VALUES(?)", (flag,)).rowcount:
        return
    p = "100 Runs · 샘플" if large else "Vision Models"
    if not db.execute("INSERT OR IGNORE INTO projects VALUES(?)", (p,)).rowcount:
        return
    now = int(time.time()*1000)
    db.execute("INSERT INTO profile(project,used,icon,color) VALUES(?,0,3,'#a63451')",(p,))
    models = ["ResNet-50","EfficientNet-B0","ViT-B16","MobileNet-V3"]
    for index in range(100 if large else 4):
        j = index % 4
        model = models[j] + (f" · {index+1:03}" if large else "")
        user, host = ["minsu", "jiwon","hyun","jiwon"][j], f"gpu-0{j+1}"
        run = json.dumps([model,user,host])
        speed = [24,17,32,42][j] + index*0.19
        created = now-7400000+index*6000
        params = dict(lr=[.001,.003,.0001,.01][j], batch_size=16*(j+1), speed=speed)
        db.execute("INSERT INTO owners VALUES(?,?,'sample')",(p,run))
        db.execute("INSERT INTO created VALUES(?,?,?)",(p,run,created))
        db.execute("INSERT INTO prefs VALUES(?,'color',?,?)",(p,run,json.dumps(palette[index%len(palette)])))
        files = {"train.py":SOURCE, "config.json":json.dumps(params,indent=2)}
        csv = ["epoch,train/loss,test/loss,train/accuracy,test/accuracy"]
        for i in range(0,101,5 if large else 1):
            a = math.exp(-i/speed)
            m = {"train/loss":a+.04, "test/loss":a+.11+.02*math.sin(i/3),
                 "train/accuracy":.98-.6*a, "test/accuracy":.94-.62*a}
            csv.append(",".join(map(str,[i,*m.values()])))
            event = dict(run=model,user=user,host=host,created=created,params=params,
                         status="finished",step=i,time=created+i*65000,metrics=m)
            db.execute("INSERT INTO events(project,run,step,payload) VALUES(?,?,?,?)",
                       (p,run,i,json.dumps(event)))
        files["results/metrics.csv"] = "\n".join(csv)
        db.execute("INSERT INTO code_files VALUES(?,?,?)",(p,run,json.dumps(files)))
