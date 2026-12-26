"""Local HTTPS/WSS and isolated SSH fixture. No real shell or SSH account is used."""
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from csp_lab_view import server, tls

try:
    import websocket
    import paramiko as ssh
    from csp_lab_view import terminal
except ImportError:
    ssh = None


if ssh:
    class Echo(ssh.ServerInterface):
        def check_auth_publickey(self, username, key):
            if username=="fixture" and key==self.allowed:
                return ssh.AUTH_SUCCESSFUL
            return ssh.AUTH_FAILED

        def check_auth_password(self, username, password):
            if (username,password)==("fixture","test-only"):
                return ssh.AUTH_SUCCESSFUL
            return ssh.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            return ssh.OPEN_SUCCEEDED if kind=="session" else ssh.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_pty_request(self, *args):
            return True

        def check_channel_window_change_request(self, channel, width, height, *args):
            self.sizes.append((width,height))
            return True

        def check_channel_shell_request(self, ch):
            def echo():
                try:
                    while data:=ch.recv(1000):
                        ch.sendall(data)
                except OSError:
                    pass
            threading.Thread(target=echo,daemon=True).start()
            return True

        def check_channel_exec_request(self, ch, cmd):
            if not cmd.startswith(b"nvidia-smi "):
                return False
            ch.sendall(b"0, Fixture, 20, 120, 240, 50\n")
            ch.send_exit_status(0)
            ch.shutdown_write()
            return True


    class MemoryFS(ssh.SFTPServerInterface):
        data = b""

        def lstat(self,path):
            attrs=ssh.SFTPAttributes.from_stat(os.stat(__file__))
            attrs.st_size=len(self.data)
            return attrs

        stat=lstat

        def chattr(self,path,attrs):
            return ssh.SFTP_OK

        def posix_rename(self,old,new):
            self.data=self.temp
            return ssh.SFTP_OK

        def remove(self,path):
            self.temp=None
            return ssh.SFTP_OK

        def open(self, path, flags, attr):
            h=ssh.SFTPHandle(flags)
            if flags & os.O_WRONLY:
                h.writefile=io.BytesIO()
                key="temp" if "/.csp-edit-" in path else "data"
                h.close=lambda: setattr(self,key,h.writefile.getvalue())
            else:
                h.readfile=io.BytesIO(self.data)
                h.stat=lambda:ssh.SFTPAttributes.from_stat(os.stat(__file__))
            return h

        def list_folder(self, path):
            return [ssh.SFTPAttributes.from_stat(os.stat(__file__),"test.txt")]


@unittest.skipUnless(ssh and shutil.which("openssl"), "Install terminal extra, websocket-client and openssl")
class TerminalTest(unittest.TestCase):
    handler = server.Handler

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        env=patch.dict(os.environ,CSP_LAB_VIEW_PASSWORD="local-test-only")
        env.start()
        self.addCleanup(env.stop)
        db=patch.object(server,"DB",self.root/"test.db",create=True)
        db.start()
        self.addCleanup(db.stop)
        server.setup()
        conn=sqlite3.connect(server.DB)
        conn.execute("INSERT INTO sessions VALUES('fixture',0)")
        conn.commit()
        conn.close()
        listener=socket.create_server(("127.0.0.1",0))
        self.addCleanup(listener.close)
        self.target="127.0.0.1:"+str(listener.getsockname()[1])
        key=ssh.RSAKey.generate(2048)
        self.client_key=ssh.RSAKey.generate(2048)
        def accept():
            while True:
                try:
                    sock,_=listener.accept()
                except OSError:
                    return
                t=ssh.Transport(sock)
                t.add_server_key(key)
                t.set_subsystem_handler("sftp",ssh.SFTPServer,MemoryFS)
                auth=Echo()
                auth.sizes=self.sizes
                auth.allowed=self.client_key
                t.start_server(event=threading.Event(),server=auth)
        self.sizes=[]
        threading.Thread(target=accept,daemon=True).start()
        self.web=tls.SecureServer(("127.0.0.1",0),self.handler,self.root,"127.0.0.1")
        self.web.ssh_hosts=[self.target]
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        threading.Thread(target=self.web.serve_forever,daemon=True).start()
        self.host=f"127.0.0.1:{self.web.server_port}"

    def client(self,cookie="__Host-csp_sid=fixture",origin=None):
        ws=websocket.create_connection("wss://"+self.host+"/api/terminal/ws",timeout=6,
            cookie=cookie,origin=origin or "https://"+self.host,
            sslopt={"ca_certs":str(self.root/"certificates"/"ca.crt")})
        self.addCleanup(ws.shutdown)
        return ws

    def test_limits(self):
        for kwargs,status in [({"origin":"https://invalid.example"},403),({"cookie":"invalid=x"},401)]:
            with self.assertRaises(websocket.WebSocketBadStatusException) as err:
                self.client(**kwargs)
            self.assertEqual(err.exception.status_code,status)
        ws=self.client()
        ws.send(json.dumps(dict(op="open",target="127.0.0.1:1")))
        self.assertEqual(json.loads(ws.recv())["type"],"error")
        self.web.ssh_hosts=[]
        with self.assertRaises(websocket.WebSocketBadStatusException) as err:
            self.client()
        self.assertEqual(err.exception.status_code,403)

    def test_unrestricted_terminal(self):
        self.web.terminal_enabled=True
        self.web.ssh_hosts=[]
        self.assertEqual(terminal.endpoint("Lab.Host"),"lab.host:22")
        for invalid in ("bad host", "http://host", "host:0", "host:65536", "1.2.3.999", "host:"):
            with self.assertRaises(ValueError):
                terminal.endpoint(invalid)
        ws=self.client()
        ws.send(json.dumps(dict(op="open",target=self.target)))
        self.assertEqual(json.loads(ws.recv())["type"],"host")

    def test_shared_items(self):
        import ssl
        import urllib.request
        from urllib.error import HTTPError
        ctx=ssl.create_default_context(cafile=str(self.root/"certificates"/"ca.crt"))
        def request(payload=None):
            req=urllib.request.Request("https://"+self.host+"/api/terminal",
                data=json.dumps(payload).encode() if payload else None,
                headers={"Content-Type":"application/json","Cookie":"__Host-csp_sid=fixture"})
            with urllib.request.urlopen(req,context=ctx) as response:
                return json.load(response)
        uid="af114386-9763-477a-b980-3a4036ef2b2e"
        for kind,value in [("servers",dict(name="Lab",user="test",target=self.target,folder="~",conda="",tmux="")),
                           ("commands",dict(name="Test",text="echo hi"))]:
            req=dict(kind=kind,id=uid,action="save",value=value)
            with self.assertRaises(HTTPError) as err:
                request(dict(req,value=dict(value,secret="forbidden")))
            self.assertEqual(err.exception.code,400)
            request(req)
            self.assertEqual(request()[kind],[dict(value,id=uid)])
            other=uid[:-1]+"a"
            request(dict(req,id=other))
            request(dict(kind=kind,id=uid,action="move",value=dict(target=other,after=True)))
            request(dict(req,id=other,value=dict(value,name="edited")))
            self.assertEqual([x["id"] for x in request()[kind]],[other,uid])
            request(dict(kind=kind,id=uid,action="move",value=dict(target=other,after=False)))
            self.assertEqual([x["id"] for x in request()[kind]],[uid,other])
            request(dict(kind=kind,id=other,action="delete"))
            self.assertEqual(request(dict(kind=kind,id=uid,action="delete"))[kind],[])

    def test_home_directory_startup(self):
        for folder in ("~", "~/"):
            self.assertEqual(
                terminal.startup(dict(folder=folder, conda="torch213", tmux="0")),
                'cd -- "$HOME" && conda activate torch213 && tmux new-session -A -s 0',
            )
        self.assertEqual(terminal.startup(dict(folder="~/my project")),
                         """cd -- "$HOME"/'my project'""")

    def test_pin_and_profile(self):
        ws=self.client()
        ws.send(json.dumps(dict(op="open",target=self.target)))
        host=json.loads(ws.recv())
        buf=io.StringIO()
        self.client_key.write_private_key(buf)
        login=dict(op="login",pin="wrong",user="fixture",key=buf.getvalue(),password="",
                   folder="~/my project",conda="torch213",tmux="lab",cols=80,rows=24)
        ws.send(json.dumps(login))
        self.assertEqual(json.loads(ws.recv())["type"],"error")
        ws=self.client()
        ws.send(json.dumps(dict(op="open",target=self.target)))
        self.assertEqual(json.loads(ws.recv())["pin"],host["pin"])
        login["pin"]=host["pin"]
        ws.send(json.dumps(login))
        self.assertEqual(json.loads(ws.recv())["type"],"ready")
        self.assertEqual(ws.recv().decode(), terminal.startup(login)+"\n")
        with self.assertRaises(ValueError):
            terminal.startup({"conda":"bad\nname"})

    def test_hidden_output(self):
        ws=self.client()
        def send(op,**data):
            ws.send(json.dumps(dict(op=op,**data)))
        send("open",target=self.target)
        pin=json.loads(ws.recv())["pin"]
        send("login",user="fixture",password="test-only",pin=pin,cols=80,rows=24,visible=False)
        self.assertEqual(json.loads(ws.recv())["type"],"ready")
        def hidden(data):
            send("input",data=data)
            ws.settimeout(.35)
            with self.assertRaises(websocket.WebSocketTimeoutException):
                ws.recv()
            ws.settimeout(6)
        hidden("가나다")
        send("visibility",visible=True,redraw=True)
        send("input",data="live")
        out=b""
        while len(out)<13:
            out+=ws.recv()
        self.assertEqual(out,"가나다live".encode())
        self.assertEqual(self.sizes,[])
        with patch.object(terminal,"OUTPUT_LIMIT",5):
            send("visibility",visible=False)
            hidden("123456789")
            send("visibility",visible=True,redraw=True)
            self.assertEqual(json.loads(ws.recv()),dict(type="truncated",count=4))
            self.assertEqual(ws.recv(),b"56789")
            send("visibility",visible=True,redraw=True)
            send("input",data="next")
            self.assertEqual(ws.recv(),b"next")
            self.assertEqual(self.sizes,[(80,23),(80,24)])

    def test_roundtrip(self):
        ws=self.client()
        def rpc(op,**kwargs):
            ws.send(json.dumps(dict(op=op,id=1,**kwargs)))
            return json.loads(ws.recv())
        host=rpc("open",target=self.target)
        self.assertTrue(host["pin"].startswith("SHA256:"))
        self.assertEqual(rpc("login",pin=host["pin"],user="fixture",password="test-only",cols=80,rows=24)["type"],"ready")
        ws.send(json.dumps(dict(op="resize",cols=120,rows=30)))
        ws.send(json.dumps(dict(op="input",data="hello")))
        self.assertEqual(ws.recv(),b"hello")
        self.assertEqual(rpc("gpu")["gpus"][0][1],"Fixture")
        self.assertEqual(rpc("file",action="list")["items"][0][0],"test.txt")
        for action in ("upload","write","end","download"):
            self.assertNotIn("error",rpc("file",action=action,path="test",chunk="aGk="))
        self.assertEqual(rpc("file",action="read")["chunk"],"aGk=")
        original=rpc("file",action="editRead",path="/test.txt")
        self.assertEqual(original["content"],"aGk=")
        saved=rpc("file",action="editSave",path="/test.txt",content="bmV3",version=original["version"])
        self.assertNotEqual(saved["version"],original["version"])
        conflict=rpc("file",action="editSave",path="/test.txt",content="b2xk",version=original["version"])
        self.assertIn("error",conflict)
        self.assertIn("error",rpc("file",action="editSave",path="/test.txt",content="AA==",version=saved["version"]))
        self.assertEqual(rpc("file",action="editRead",path="/test.txt")["content"],"bmV3")
        conn=sqlite3.connect(server.DB)
        conn.execute("DELETE FROM sessions")
        conn.commit()
        conn.close()
        self.assertEqual(json.loads(ws.recv())["type"],"expired")
