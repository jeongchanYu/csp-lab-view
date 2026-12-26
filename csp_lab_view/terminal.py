"""Optional HTTPS-only SSH relay. One authenticated WebSocket owns one SSH transport."""
import base64
import hashlib
import io
import ipaddress
import json
import os
import re
import select
import shlex
import socket
import stat
import threading
import time

import paramiko
from wsproto import ConnectionType, WSConnection
from wsproto import events as ws
from wsproto.utilities import ProtocolError

slots = threading.BoundedSemaphore(32)
OUTPUT_LIMIT = 1024 * 1024  # Retain the newest 1 MiB per hidden terminal.


def endpoint(value):
    host, _, port = value.partition(":")
    host = host.lower()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host):
        raise ValueError("Invalid SSH host")
    if re.fullmatch(r"[0-9.]+",host):
        ip = ipaddress.IPv4Address(host)
        if ip.is_unspecified or ip.is_multicast:
            raise ValueError("Invalid SSH host")
    elif any(not part or len(part)>63 or part.startswith("-") or part.endswith("-") for part in host.split(".")):
        raise ValueError("Invalid SSH host")
    if _ and not re.fullmatch(r"[0-9]{1,5}",port):
        raise ValueError("Invalid SSH port")
    port = int(port or 22)
    if not 1 <= port <= 65535:
        raise ValueError("Invalid SSH host")
    return f"{host}:{port}"


def startup(data):
    folder, env, tmux = (data.get(k, "") for k in ("folder", "conda", "tmux"))
    if any(not isinstance(v,str) or len(v)>1024 or not v.isprintable() for v in (folder,env,tmux)):
        raise ValueError
    if any(v and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,99}", v) for v in (env,tmux)):
        raise ValueError
    commands = []
    if folder:
        if folder in ("~", "~/"):
            path = '"$HOME"'
        elif folder.startswith("~/"):
            path = '"$HOME"/' + shlex.quote(folder[2:])
        else:
            path = shlex.quote(folder)
        commands.append("cd -- " + path)
    if env:
        commands.append("conda activate " + shlex.quote(env))
    if tmux:
        commands.append("tmux new-session -A -s " + shlex.quote(tmux))
    return " && ".join(commands)


def items(db):
    result = {"servers": [], "commands": []}
    for kind, uid, value in db.execute("SELECT kind,id,value FROM terminal_items ORDER BY position IS NULL,position,rowid"):
        result[kind].append(dict(json.loads(value), id=uid))
    return result


def update_item(db, data, hosts):
    kind, uid = data["kind"], data["id"]
    if kind not in ("servers", "commands") or not re.fullmatch(r"[0-9a-f-]{36}", uid):
        raise ValueError
    if data["action"] == "move":
        target, after = data["value"]["target"], data["value"]["after"]
        if target == uid or not isinstance(after,bool):
            raise ValueError
        db.execute("BEGIN IMMEDIATE")
        ids = [r[0] for r in db.execute("""SELECT id FROM terminal_items WHERE kind=?
                                         ORDER BY position IS NULL,position,rowid""", (kind,))]
        ids.remove(uid)
        ids.insert(ids.index(target)+int(after),uid)
        db.executemany("UPDATE terminal_items SET position=? WHERE kind=? AND id=?",
                       ((i,kind,key) for i,key in enumerate(ids)))
        return
    if data["action"] == "delete":
        db.execute("DELETE FROM terminal_items WHERE kind=? AND id=?", (kind,uid))
        return
    value = data["value"]
    fields = {"name": 80, "text": 16384} if kind == "commands" else {
        "name": 64, "target": 259, "user": 80, "folder": 1024, "conda": 100, "tmux": 100}
    if data["action"] != "save" or not isinstance(value,dict) or value.keys() != fields.keys():
        raise ValueError
    for key, limit in fields.items():
        v = value[key]
        if not isinstance(v,str) or len(v)>limit or (key!="text" and not v.isprintable()):
            raise ValueError
        if key in ("name","user","text") and not v.strip():
            raise ValueError
    if kind == "servers":
        target = value["target"]
        if endpoint(target)!=target or (hosts and target not in hosts):
            raise ValueError
        startup(value)
    db.execute("""INSERT INTO terminal_items(kind,id,value) VALUES(?,?,?)
                  ON CONFLICT(kind,id) DO UPDATE SET value=excluded.value""",
               (kind,uid,json.dumps(value,ensure_ascii=False)))


def key_from_text(text, password):
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(text), password=password or None)
        except (paramiko.SSHException, ValueError, TypeError):
            continue
    raise ValueError("Invalid private key")


def size(data):
    return {"width":max(10,min(500,int(data["cols"]))),"height":max(2,min(250,int(data["rows"])))}


EDIT_LIMIT = 1024 * 1024


class EditError(ValueError):
    pass


def text_bytes(data):
    if len(data)>EDIT_LIMIT or b"\0" in data:
        raise EditError("1 MiB 이하의 UTF-8 텍스트 파일만 편집할 수 있습니다.")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise EditError("UTF-8로 저장된 파일만 편집할 수 있습니다.") from None
    return data


def read_remote(sftp, path, writable=False):
    attrs = sftp.lstat(path)
    if not stat.S_ISREG(attrs.st_mode):
        raise EditError("일반 파일만 편집할 수 있습니다. 링크는 원본 경로를 여세요.")
    if attrs.st_size>EDIT_LIMIT:
        raise EditError("1 MiB 이하의 파일만 편집할 수 있습니다.")
    with sftp.open(path,"r+" if writable else "rb") as f:
        data=text_bytes(f.read(EDIT_LIMIT+1))
    return data, attrs, hashlib.sha256(data).hexdigest()


def save_remote(sftp, path, data, expected):
    text_bytes(data)
    folder=path.rsplit("/",1)[0]
    tmp=folder+"/.csp-edit-"+os.urandom(12).hex()
    with sftp.open(tmp,"wx") as f:
        try:
            sftp.chmod(tmp,0o600)
            f.write(data)
            f.flush()
            f.close()
            _,attrs,current=read_remote(sftp,path,writable=True)
            if current!=expected:
                raise EditError("다른 곳에서 파일을 변경했습니다. 편집 내용을 복사한 뒤 다시 열어 주세요.")
            new=sftp.stat(tmp)
            if new.st_uid!=attrs.st_uid or new.st_gid!=attrs.st_gid:
                raise EditError("파일 소유자 또는 그룹이 바뀌므로 저장하지 않았습니다.")
            sftp.chmod(tmp,attrs.st_mode & 0o777)
            sftp.posix_rename(tmp,path)
        except Exception:
            try:
                sftp.remove(tmp)
            except (OSError,paramiko.SSHException):
                pass
            raise
    return hashlib.sha256(data).hexdigest()


class Files:
    """Chunk transfers use an exclusive handle so uploads cannot replace existing files."""
    def __init__(self, transport):
        self.transport = transport
        self.client = self.handle = None

    def close_file(self):
        if self.handle:
            self.handle.close()
            self.handle = None

    def close(self):
        self.close_file()
        if self.client:
            self.client.close()

    def request(self, data):
        if not self.client:
            channel = self.transport.open_session(timeout=10)
            channel.settimeout(20)
            channel.invoke_subsystem("sftp")
            self.client = paramiko.SFTPClient(channel)
        sftp = self.client
        op, path = data["action"], data.get("path","")
        if op in ("editRead","editSave"):
            if not isinstance(path,str) or not path.startswith("/"):
                raise ValueError
            if op=="editRead":
                content,_,version=read_remote(sftp,path)
                return dict(content=base64.b64encode(content).decode(),version=version)
            return dict(version=save_remote(sftp,path,base64.b64decode(data["content"],validate=True),data["version"]))
        if op == "list":
            path = sftp.normalize(path or ".")
            items = []
            for f in sftp.listdir_iter(path):
                if len(items)>=5000:
                    raise ValueError("Directory too large")
                if f.filename in (".","..") or "/" in f.filename:
                    continue
                items.append([f.filename,stat.S_ISDIR(f.st_mode),f.st_size])
            return dict(path=path,items=items)
        if op == "mkdir":
            sftp.mkdir(path)
        elif op in ("upload","download"):
            self.close_file()
            self.handle = sftp.open(path,"wx" if op=="upload" else "rb")
            self.writing = op=="upload"
            return dict(size=0 if self.writing else self.handle.stat().st_size)
        elif op == "read" and self.handle and not self.writing:
            return dict(chunk=base64.b64encode(self.handle.read(65536)).decode())
        elif op == "write" and self.handle and self.writing:
            self.handle.write(base64.b64decode(data["chunk"],validate=True))
        elif op == "end":
            self.close_file()
        else:
            raise ValueError
        return {}


def gpu_status(transport):
    with transport.open_session(timeout=5) as ch:
        ch.settimeout(6)
        ch.exec_command("nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits")
        output = ch.makefile("rb").read(65536).decode("utf8","replace").strip()
        if not output or len(output)>=65536 or not ch.status_event.wait(2) or ch.recv_exit_status()!=0:
            raise ValueError
        return [line.split(", ") for line in output.splitlines()]


def active(db, sid):
    return db.execute("SELECT 1 FROM sessions WHERE id=? AND (expires=0 OR expires>?)",
                      (sid,time.time())).fetchone() is not None


class Relay:
    def __init__(self, h, db, sid):
        self.h, self.db, self.sid = h, db, sid
        self.sock = h.connection
        self.ws = WSConnection(ConnectionType.SERVER)
        self.buffer = ""
        self.paused = False
        self.pending = bytearray()
        self.omitted = 0
        self.transport = self.channel = self.files = None
        self.deadline = time.monotonic()+120

    def send(self, **fields):
        self.sock.sendall(self.ws.send(ws.TextMessage(data=json.dumps(fields,ensure_ascii=False))))

    def output(self, chunk):
        if not self.paused:
            self.sock.sendall(self.ws.send(ws.BytesMessage(data=chunk)))
            return
        self.pending.extend(chunk)
        overflow = len(self.pending) - OUTPUT_LIMIT
        if overflow > 0:
            del self.pending[:overflow]
            self.omitted += overflow

    def visibility(self, visible, redraw=False):
        if not isinstance(visible, bool):
            raise ValueError
        self.paused = not visible
        if not visible or not self.pending:
            return
        if not active(self.db,self.sid):
            self.send(type="expired")
            raise EOFError
        if self.omitted:
            self.send(type="truncated", count=self.omitted)
        # Flush before the next SSH read so live data cannot overtake the backlog.
        for offset in range(0,len(self.pending),32768):
            self.output(bytes(self.pending[offset:offset+32768]))
        self.pending.clear()
        repaint = self.omitted and redraw and not self.channel.closed and not self.channel.eof_received
        self.omitted = 0
        if repaint:
            # tmux emits incremental screen updates. Request a full repaint via
            # a temporary PTY resize, without injecting keys into the remote job.
            rows = self.pty_size["height"]
            self.channel.resize_pty(width=self.pty_size["width"],height=rows-1 if rows>2 else 3)
            time.sleep(.08)  # Separate the two window-change signals for tmux.
            if not self.channel.closed and not self.channel.eof_received:
                self.channel.resize_pty(**self.pty_size)

    def process(self, data):
        op = data["op"]
        if not self.transport:
            target = data.get("target")
            allowed = self.h.server.ssh_hosts
            if op!="open" or not isinstance(target,str) or endpoint(target)!=target or (allowed and target not in allowed):
                raise ValueError
            ip, port = target.split(":")
            sock = socket.create_connection((ip,int(port)),timeout=10)
            self.transport = t = paramiko.Transport(sock)
            t.auth_timeout = 15
            t.channel_timeout = 12
            t.start_client(timeout=12)
            key = t.get_remote_server_key()
            self.pin = "SHA256:"+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
            self.send(type="host",pin=self.pin,algorithm=key.get_name())
        elif not self.channel:
            if op!="login" or data.get("pin")!=self.pin or not active(self.db,self.sid):
                raise ValueError
            t = self.transport
            command = startup(data)
            if data.get("key"):
                t.auth_publickey(data["user"],key_from_text(data.pop("key"),data.pop("password")))
            else:
                t.auth_password(data["user"],data.pop("password"),fallback=False)
            if not t.is_authenticated():
                raise paramiko.AuthenticationException
            t.set_keepalive(20)
            self.channel = ch = t.open_session(timeout=12)
            ch.settimeout(15)
            self.pty_size = size(data)
            ch.get_pty(term="xterm-256color",**self.pty_size)
            ch.invoke_shell()
            if command:
                ch.sendall((command+"\n").encode())
            self.files = Files(t)
            self.visibility(data.get("visible",True))
            self.send(type="ready")
        elif op=="visibility":
            self.visibility(data["visible"],data.get("redraw") is True)
        elif op=="input":
            self.channel.sendall(data["data"].encode())
        elif op=="resize":
            self.pty_size = size(data)
            self.channel.resize_pty(**self.pty_size)
        elif op=="gpu" or op=="file":
            try:
                result = dict(gpus=gpu_status(self.transport)) if op=="gpu" else self.files.request(data)
                self.send(type="reply",id=data["id"],**result)
            except EditError as exc:
                self.send(type="reply",id=data["id"],error=str(exc))
            except (OSError,EOFError,ValueError,paramiko.SSHException):
                self.send(type="reply",id=data["id"],error="GPU 정보를 읽지 못했습니다." if op=="gpu" else
                          "SFTP 요청 실패 · 경로, 권한, 중복 파일명과 연결 상태를 확인하세요.")
        else:
            raise ValueError

    def run(self):
        self.ws.initiate_upgrade_connection([(k.encode(),v.encode("latin1")) for k,v in self.h.headers.items()],self.h.path)
        for event in self.ws.events():
            if isinstance(event,ws.Request):
                self.sock.sendall(self.ws.send(ws.AcceptConnection()))
        self.h.close_connection = True
        check = ping = time.monotonic()
        while True:
            now = time.monotonic()
            if now-check>=3:
                if not active(self.db,self.sid):
                    self.send(type="expired")
                    return
                check=now
            if now-ping>=25:
                self.sock.sendall(self.ws.send(ws.Ping()))
                ping=now
            if not self.channel and now>self.deadline:
                return
            ready = self.channel and self.channel.recv_ready()
            if ready:
                buf = self.channel.recv(32768)
                if not buf:
                    return
                self.output(buf)
            elif self.channel and (self.channel.closed or self.channel.eof_received):
                # Keep final output available until the browser resumes or disconnects.
                if not self.pending:
                    return
            if not self.sock.pending() and not select.select([self.sock],[],[],0 if ready else .035)[0]:
                continue
            chunk = self.sock.recv(65536)
            if not chunk:
                return
            self.ws.receive_data(chunk)
            for event in self.ws.events():
                if isinstance(event,ws.CloseConnection):
                    return
                if isinstance(event,ws.Ping):
                    self.sock.sendall(self.ws.send(event.response()))
                elif isinstance(event,ws.TextMessage):
                    self.buffer += event.data
                    if len(self.buffer)>1500000:
                        raise ValueError
                    if event.message_finished:
                        msg=json.loads(self.buffer)
                        self.buffer=""
                        if not isinstance(msg,dict):
                            raise ValueError
                        self.process(msg)
                        del msg


def connect(handler, db, sid):
    if (handler.headers.get("Origin")!="https://"+handler.headers.get("Host","")
            or handler.headers.get("Upgrade","").lower()!="websocket"
            or handler.headers.get("Sec-WebSocket-Version")!="13"):
        return handler.reply({},403)
    if not slots.acquire(False):
        return handler.reply({},429)
    relay = Relay(handler,db,sid)
    try:
        try:
            relay.run()
        except paramiko.AuthenticationException:
            relay.send(type="error",error="SSH 인증 실패 · 계정과 인증 정보를 확인하세요.")
        except (OSError,EOFError,ValueError,KeyError,TypeError,paramiko.SSHException):
            relay.send(type="error",error="SSH 연결 실패 · 주소, 키 형식과 서버 설정을 확인하세요.")
    except (OSError,ProtocolError):
        pass
    finally:
        try:
            if relay.transport:
                relay.transport.close()
        finally:
            slots.release()
