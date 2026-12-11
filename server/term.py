"""웹 터미널 — 프로젝트 폴더에서 로그인 셸(zsh -l)을 pty로 띄우고 WebSocket으로 잇는다.

브라우저를 닫아도 셸은 남는다(tmux처럼) — 다시 열면 최근 출력(300KB)을 먼저 보내고 이어서 붙는다.
"""
import base64
import fcntl
import hashlib
import json
import os
import pty
import signal
import struct
import termios
import threading
import time
import uuid
import warnings

from . import runner

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
KEEP = 300_000

# ---------------------------------------------------------------- WebSocket(표준 라이브러리만)


def handshake(handler):
    key = handler.headers.get("Sec-WebSocket-Key", "")
    accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept)
    handler.end_headers()
    handler.wfile.flush()


class WS:
    def __init__(self, rfile, wfile):
        self.r = rfile
        self.w = wfile
        self.lock = threading.Lock()
        self.closed = False

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.r.read(n - len(buf))
            if not chunk:
                raise EOFError
            buf += chunk
        return buf

    def recv(self):
        """(opcode, bytes) 또는 닫히면 None."""
        msg = b""
        op0 = None
        while True:
            try:
                b1, b2 = self._read(2)
            except EOFError:
                return None
            fin = b1 & 0x80
            op = b1 & 0x0F
            masked = b2 & 0x80
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            if ln > 4 * 1024 * 1024:
                return None
            mask = self._read(4) if masked else b"\0\0\0\0"
            data = bytearray(self._read(ln))
            for i in range(len(data)):
                data[i] ^= mask[i % 4]
            data = bytes(data)
            if op == 0x8:
                self.send(b"", 0x8)
                return None
            if op == 0x9:
                self.send(data, 0xA)
                continue
            if op == 0xA:
                continue
            if op != 0:
                op0 = op
            msg += data
            if fin:
                return op0, msg

    def send(self, data, opcode=0x2):
        if self.closed:
            return False
        if isinstance(data, str):
            data = data.encode("utf-8")
        hdr = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            hdr += bytes([n])
        elif n < 65536:
            hdr += bytes([126]) + struct.pack(">H", n)
        else:
            hdr += bytes([127]) + struct.pack(">Q", n)
        try:
            with self.lock:
                self.w.write(hdr + data)
                self.w.flush()
            return True
        except Exception:
            self.closed = True
            return False


# ---------------------------------------------------------------- 터미널


class Term:
    def __init__(self, project_id, cwd, title):
        self.id = uuid.uuid4().hex[:10]
        self.project = project_id
        self.cwd = cwd
        self.title = title
        self.created = time.time()
        self.buf = bytearray()
        self.clients = set()
        self.lock = threading.Lock()
        self.exited = None
        env = runner.base_env()
        env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor", "BRIDGE_TERMINAL": "1",
                    "LANG": env.get("LANG", "ko_KR.UTF-8")})
        shell = env.get("SHELL") or "/bin/zsh"
        argv = [shell, "-l"]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            pid, fd = pty.fork()
        if pid == 0:  # 자식: 바로 exec
            try:
                os.chdir(cwd)
                os.execve(shell, argv, env)
            finally:
                os._exit(127)
        self.pid = pid
        self.fd = fd
        self.resize(120, 32)
        threading.Thread(target=self._pump, daemon=True).start()

    def info(self):
        return {"id": self.id, "project": self.project, "cwd": self.cwd, "title": self.title,
                "created": self.created, "exited": self.exited, "clients": len(self.clients)}

    def _pump(self):
        while True:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                break
            with self.lock:
                self.buf += data
                if len(self.buf) > KEEP:
                    del self.buf[: len(self.buf) - KEEP]
                cl = list(self.clients)
            for ws in cl:
                if not ws.send(data):
                    self.clients.discard(ws)
        try:
            _, st = os.waitpid(self.pid, 0)
            code = os.waitstatus_to_exitcode(st)
        except Exception:
            code = -1
        self.exited = {"code": code, "ts": time.time()}
        msg = json.dumps({"t": "exit", "code": code})
        for ws in list(self.clients):
            ws.send(msg, 0x1)
        try:
            os.close(self.fd)
        except OSError:
            pass

    def write(self, data):
        if self.exited:
            return
        if isinstance(data, str):
            data = data.encode("utf-8")
        os.write(self.fd, data)

    def resize(self, cols, rows):
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", int(rows), int(cols), 0, 0))
        except Exception:
            pass

    def close(self):
        if not self.exited:
            try:
                os.killpg(os.getpgid(self.pid), signal.SIGHUP)
            except Exception:
                try:
                    os.kill(self.pid, signal.SIGHUP)
                except Exception:
                    pass

    def attach(self, ws):
        with self.lock:
            snap = bytes(self.buf)
            self.clients.add(ws)
        if snap:
            ws.send(snap)
        if self.exited:
            ws.send(json.dumps({"t": "exit", "code": self.exited["code"]}), 0x1)
        try:
            while True:
                m = ws.recv()
                if m is None:
                    break
                op, data = m
                if op == 0x2:
                    self.write(data)
                    continue
                try:
                    o = json.loads(data.decode("utf-8"))
                except Exception:
                    continue
                if "i" in o:
                    self.write(o["i"])
                elif "r" in o:
                    c, r = o["r"]
                    self.resize(max(20, min(500, int(c))), max(5, min(200, int(r))))
        finally:
            self.clients.discard(ws)
            ws.closed = True


TERMS = {}


def create(project_id, cwd, title):
    if len([t for t in TERMS.values() if not t.exited]) >= 12:
        raise RuntimeError("터미널이 너무 많습니다(12개). 쓰지 않는 것을 닫아 주세요")
    t = Term(project_id, cwd, title)
    TERMS[t.id] = t
    return t


def close(tid):
    t = TERMS.pop(tid, None)
    if t:
        t.close()


def close_all():
    for t in list(TERMS.values()):
        t.close()
