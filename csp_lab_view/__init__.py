"""Lightweight CSP Lab View training client."""
import atexit
from . import outbox
from urllib.error import HTTPError
import time
import base64
import sys
import getpass
import json
import os
import socket
import ssl
import hashlib
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _paths(value):
    if isinstance(value, (str, os.PathLike)):
        return [Path(value)]
    return [Path(p) for p in (value or [])]


def _main_file():
    """Resolve the running program, even when Run is created in an imported helper."""
    main = sys.modules.get("__main__")
    source = getattr(main, "__file__", None) or getattr(getattr(main, "__spec__", None), "origin", None)
    if not source or str(source).startswith("<"):
        return None
    return Path(source).resolve()


def _snapshot(entry_file, files, folders):
    """Collect the script's Python siblings and explicit extras, never following links."""
    result, seen = {}, set()
    remaining = 12 * 1024 * 1024

    def add(path, label):
        nonlocal remaining
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected a regular file: {path}")
        real = path.resolve()
        if real.parent.name == "certificates" and real.name in ("ca.key", "server.key"):
            raise ValueError("Private server keys cannot be attached")
        if real in seen:
            return
        if label in result:
            raise ValueError(f"Duplicate attachment path: {label}")
        if len(result) >= 2048 or len(label) > 1024 or not label.isprintable():
            raise ValueError("Too many files or invalid attachment name")
        with path.open("rb") as f:
            raw = f.read(remaining + 1)
        remaining -= len(raw)
        if remaining < 0:
            raise ValueError("Attachments exceed 12 MiB. Select fewer files or smaller folders.")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        result[label] = (text if text is not None and "\0" not in text else
                         {"base64": base64.b64encode(raw).decode("ascii")})
        seen.add(real)

    if entry_file is not False:
        if not entry_file or not Path(entry_file).is_file():
            raise ValueError("No main script found. Set entry_file to a script path or False for extras only.")
        root = Path(entry_file).resolve().parent
        for path in sorted(root.iterdir()):
            if path.suffix.lower() == ".py" and path.is_file() and not path.is_symlink():
                add(path, path.name)
    for index, path in enumerate(_paths(files), 1):
        add(path, f"files/{index}/{path.name}")
    for index, folder in enumerate(_paths(folders), 1):
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError(f"Expected a regular directory: {folder}")
        folder = folder.resolve()
        def fail(error):
            raise error
        for current, dirs, names in os.walk(folder, onerror=fail, followlinks=False):
            here = Path(current)
            dirs[:] = sorted(d for d in dirs if d not in {".git", ".venv", "__pycache__"}
                             and not (here/d).is_symlink()
                             and not getattr(here/d, "is_junction", lambda: False)())
            for filename in sorted(names):
                path = here / filename
                if path.is_file() and not path.is_symlink():
                    add(path, f"folders/{index}/{folder.name}/{path.relative_to(folder).as_posix()}")
    return result


_active = set()
_installed = False


def _close_open(status):
    for run in list(_active):
        if run.pid == os.getpid():
            try:
                run.finish(status)
            except Exception:
                pass  # Server also checks the last signal if shutdown cannot be sent.


def _watch(run):
    global _installed
    if not _installed:
        previous = sys.excepthook

        def report(kind, value, tb):
            _close_open("stopped" if issubclass(kind, KeyboardInterrupt) else "failed")
            previous(kind, value, tb)

        sys.excepthook = report
        atexit.register(outbox.shutdown)
        atexit.register(_close_open, "stopped")
        _installed = True
    _active.add(run)


def _encode_params(params):
    """Keep scalar values typed and encode structured values for existing servers."""
    if not isinstance(params, dict):
        raise TypeError("params must be a dictionary")
    result = {}
    for key, value in params.items():
        if (not isinstance(key, str) or not key or len(key) > 160
                or not key.isprintable() or key != key.strip()):
            raise ValueError(f"Invalid params key: {key!r}")
        if isinstance(value, (list, tuple, dict)):
            try:
                value = json.dumps(value, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"params[{key!r}] must be JSON serializable: {exc}") from exc
        elif not isinstance(value, (str, int, float, bool)):
            raise TypeError(f"Unsupported params[{key!r}] type: {type(value).__name__}")
        result[key] = value
    if len(json.dumps(result, allow_nan=False)) > 32768:
        raise ValueError("Encoded params exceed the server limit of 32768 characters")
    return result


class Transport:
    def __init__(self, url, password, timeout, ca_file=None):
        self.url = url.rstrip("/") + "/api/log"
        dest = urlsplit(self.url)
        if dest.scheme not in ("http","https") or not dest.hostname or dest.username is not None:
            raise ValueError("Use https://IP:PORT or http://IP:PORT")
        if not password:
            raise ValueError("Set CSP_LAB_VIEW_PASSWORD to the dashboard password")
        if ca_file is None:
            ca_file = os.getenv("CSP_LAB_VIEW_CA") or None
        self.destination = self.url
        if dest.scheme == "https":
            if ca_file is not None:
                pem = Path(ca_file).expanduser().read_bytes()
                context = ssl.create_default_context(cadata=pem.decode("ascii"))
                self.destination += "#" + hashlib.sha256(pem).hexdigest()
            else:
                context = ssl.create_default_context()
            self._open = build_opener(NoRedirect, HTTPSHandler(context=context)).open
        else:
            if ca_file is not None:
                raise ValueError("ca_file / CSP_LAB_VIEW_CA requires an https:// URL")
            self._open = build_opener(NoRedirect).open
        self._password = password
        self._session = None
        self.timeout = timeout

    def deliver(self, body):
        for attempt in range(2):
            if not self._session:
                login = Request(self.url.removesuffix("/log")+"/training-session",
                                json.dumps({"password":self._password}).encode(),
                                {"Content-Type":"application/json"})
                with self._open(login, timeout=self.timeout) as response:
                    self._session = json.load(response)["token"]
            req = Request(self.url, body,
                          {"Authorization": "Bearer " + self._session, "Content-Type": "application/json"})
            try:
                with self._open(req, timeout=self.timeout) as response:
                    result = json.load(response)["saved"]
                    return result
            except HTTPError as error:
                if error.code != 401 or not self._password or attempt:
                    raise
                error.close()
                self._session = None


class Run:
    def __init__(self, project, name=None, *, user=None, params=None, url=None, password=None, timeout=30,
                 upload_code=False, entry_file=None, code_files=None, code_dirs=None, auto_start=True,
                 async_upload=True, ca_file=None):
        self.params = {} if params is None else params
        self._stop = threading.Event()
        self._worker = None
        self.user = user or os.getenv("CSP_LAB_VIEW_USER") or getpass.getuser()
        self.source = uuid.uuid4().hex
        self.started = False
        if type(async_upload) is not bool:
            raise TypeError("async_upload must be True or False")
        self.async_upload = async_upload
        self._box = None
        self._transport = Transport(url or os.environ["CSP_LAB_VIEW_URL"],
                                    password or os.getenv("CSP_LAB_VIEW_PASSWORD"), timeout, ca_file)
        self.url = self._transport.url
        if type(upload_code) is not bool:
            raise TypeError("upload_code must be True or False")
        self.entry_file = _main_file() if entry_file is None else entry_file
        self.code_files = _snapshot(self.entry_file, code_files, code_dirs) if upload_code else {}
        self.project = project
        self.name = name or uuid.uuid4().hex
        self.host = socket.gethostname()
        self.timeout = timeout
        self.pid = os.getpid()
        self._last = 0
        self._lock = threading.RLock()
        if auto_start:
            self.start()

    def start(self):
        with self._lock:
            if self._stop.is_set():
                raise RuntimeError("Run already closed")
            if not self.started:
                self._send(begin=True)
                self.started = True
                self.code_files.clear()
                _watch(self)
                self._worker = threading.Thread(target=self._heartbeat, daemon=True)
                self._worker.start()
        return self

    def _send(self, **data):
        payload = dict(project=self.project, run=self.name, host=self.host, user=self.user,
                       source=self.source, params=_encode_params(self.params), start=not self.started, **data)
        if not self.started and self.code_files:
            payload["code_files"] = self.code_files
        body = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode()
        if len(body) + (128 if self.async_upload else 0) > 20 * 1024 * 1024:
            raise ValueError("Encoded request exceeds 20 MiB")
        if not self.async_upload:
            result = self._transport.deliver(body)
        else:
            if self._box is None:
                self._box = outbox.shared(self._transport)
            self._box.put(self.source, body)
            result = 1
        self._last = time.monotonic()
        return result

    def flush(self, timeout=30):
        """Wait up to timeout seconds for this run. False means data is still local."""
        return self._box is None or self._box.flush(timeout, self.source)

    def log(self, epoch, metrics):
        if int(epoch) != epoch or epoch < 0 or not metrics:
            raise ValueError("Use a non-negative integer epoch and non-empty metrics")
        with self._lock:
            self.start()
            return self._send(step=int(epoch), metrics={k: float(v) for k, v in metrics.items()})

    def _heartbeat(self):
        while not self._stop.wait(max(1, self._last + 20 - time.monotonic())):
            with self._lock:
                if not self._stop.is_set() and time.monotonic() - self._last >= 20:
                    try:
                        self._send(heartbeat=True)
                    except Exception:
                        self._last = time.monotonic()

    def finish(self, status="finished"):
        with self._lock:
            if self._stop.is_set():
                return
            if status not in ("finished", "failed", "stopped"):
                raise ValueError("Use finish(), finish('failed') or finish('stopped'). The run is still open.")
            result = self._send(status=status) if self.started else None
            self._stop.set()
            _active.discard(self)
            return result

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.finish()
        else:
            try:
                self.finish("failed")
            except Exception:
                pass
