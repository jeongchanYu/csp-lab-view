"""Local CA and rotating IPv4 server certificates. Only the server needs OpenSSL."""
import ipaddress
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import tempfile
import time
from http.server import ThreadingHTTPServer


def _openssl(directory, *args, check=True):
    result = subprocess.run(["openssl", *args], cwd=directory, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60)
    if check and result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-600:])
    return result.returncode == 0


def _request(tmp, stem, subject, extensions):
    config = tmp / "request.cnf"
    config.write_text(f"[req]\nprompt=no\ndistinguished_name=dn\n[dn]\nCN={subject}\n"
                      f"[extensions]\n{extensions}\n", encoding="ascii")
    args = ["req", "-config", config.name, "-new", "-newkey", "rsa:2048", "-nodes",
            "-sha256", "-keyout", stem+".key"]
    if stem == "ca":
        args.extend(["-x509", "-days", "3650", "-extensions", "extensions", "-out", "ca.crt"])
    else:
        args.extend(["-out", "server.csr"])
    _openssl(tmp, *args)
    (tmp / (stem+".key")).chmod(0o600)


def prepare(data, ip):
    ip = str(ipaddress.IPv4Address(ip))
    if ip == "0.0.0.0":
        raise ValueError("--https requires the IP used by clients, not 0.0.0.0")
    folder = data.resolve() / "certificates"
    if folder.is_symlink():
        raise ValueError("Certificate directory must not be a symlink")
    if not folder.exists():
        # Publish a complete CA pair together, never silently replace a partial one.
        with tempfile.TemporaryDirectory(dir=data) as tmp:
            root = Path(tmp) / "certificates"
            root.mkdir(mode=0o700)
            _request(root, "ca", "CSP Lab View CA " + secrets.token_hex(6),
                     "basicConstraints=critical,CA:TRUE,pathlen:0\n"
                     "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash")
            root.rename(folder)
    folder.chmod(0o700)
    ca, key, cert, private = [folder / name for name in ("ca.crt","ca.key","server.crt","server.key")]
    if any(p.is_symlink() for p in (ca, key, cert, private)) or not ca.is_file() or not key.is_file():
        raise ValueError("Missing or unsafe certificate files. Restore the original CA pair from backup.")
    key.chmod(0o600)
    if not _openssl(folder, "x509", "-in", "ca.crt", "-checkend", "0", "-noout", check=False):
        raise ValueError("CA expired or invalid. Replace the CA and update trusted clients.")
    valid = (cert.is_file() and private.is_file()
             and _openssl(folder, "x509", "-in", "server.crt", "-checkend", "2592000", "-noout", check=False)
             and _openssl(folder, "verify", "-trusted", "ca.crt", "-purpose", "sslserver",
                          "-verify_ip", ip, "server.crt", check=False))
    if valid:
        private.chmod(0o600)
        try:
            return _context(cert, private)
        except ssl.SSLError:
            # An interrupted renewal may have published only one half of the pair.
            pass
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        sans = "IP:" + ip + (",IP:127.0.0.1" if ip != "127.0.0.1" else "") + ",DNS:localhost"
        _request(root, "server", ip, "basicConstraints=critical,CA:FALSE\n"
                 "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n"
                 "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\nsubjectAltName=" + sans)
        _openssl(root, "x509", "-req", "-in", "server.csr", "-CA", ca, "-CAkey", key,
                 "-set_serial", "0x"+secrets.token_hex(16), "-days", "365", "-sha256",
                 "-extfile", "request.cnf", "-extensions", "extensions", "-out", "server.crt")
        _openssl(root, "verify", "-trusted", ca, "-purpose", "sslserver", "-verify_ip", ip, "server.crt")
        (root / "server.key").replace(private)
        (root / "server.crt").replace(cert)
    return _context(cert, private)


def _context(cert, private):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, private)
    return context


class SecureServer(ThreadingHTTPServer):
    def __init__(self, address, handler, data, ip):
        self.data, self.ip = data.resolve(), ip
        self.context = prepare(self.data, ip)
        self.next_check = time.monotonic() + 86400
        super().__init__(address, handler)

    def service_actions(self):
        if time.monotonic() >= self.next_check:
            try:
                self.context = prepare(self.data, self.ip)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                print(f"Certificate renewal failed: {error}", flush=True)
            self.next_check = time.monotonic() + 86400

    def finish_request(self, request, client_address):
        # Handshake in the connection's worker, not the main accept loop.
        request.settimeout(20)
        try:
            stream = self.context.wrap_socket(request, server_side=True)
        except OSError:
            return
        with stream:
            super().finish_request(stream, client_address)
