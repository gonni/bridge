"""개발 서버 중계 — Mac에서 띄운 개발 서버(localhost:5173 같은 것)를 밖의 브라우저로 열어 본다.

  · 화면이 /api/relay-token?port=N 으로 열쇠를 받고 /l/<열쇠>/<경로> 로 연다. 열쇠가 권한이다(추측 불가, 6시간, 다시 쓰면 늘어남,
    서버가 다시 뜨면 사라짐) — 로그인 없이 다른 기기에서도 열린다.
  · 페이지가 절대 경로(/src/main.ts · /api/x · /assets/a.css)를 부르면 Bridge 의 같은 주소로 온다. 이 응답에는
    `Referrer-Policy: same-origin` 을 붙이므로 그 요청에 Referer(/l/<열쇠>/…)가 따라온다 — Bridge 화면 자신은 Referer 를 보내지
    않으므로(no-referrer) 겹치지 않는다. Referer 가 열쇠 없는 주소(절대 경로로 받은 CSS 등)면 마지막으로 연 중계 쿠키로 찾는다.
    주소창 이동(문서 요청)은 /l/<열쇠>/… 로 돌려보낸다.
  · 웹소켓(HMR 등)은 연결째 이어 준다.
  · 같은 출처로 돈다(sandbox 아님) — 쿠키·저장소를 쓰는 앱도 그대로 돌게. 대신 그 페이지의 스크립트는 로그인된 브라우저에서
    Bridge API 를 부를 수 있다. 자기 개발 서버만 열 것(설명은 docs/architecture).
"""
import http.client
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse

from . import i18n

TTL = 6 * 3600
COOKIE = "bridge_relay"
_tokens = {}
_lock = threading.Lock()
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding",
       "upgrade", "content-length"}
DROP_RESP = HOP | {"x-frame-options", "referrer-policy", "strict-transport-security"}
KEY_RE = re.compile(r"/l/([A-Za-z0-9_-]{20,})(/|$)")


class Denied(Exception):
    pass


def grant(port, host="127.0.0.1"):
    port = int(port)
    if not 1 <= port <= 65535:
        raise Denied("포트 번호가 이상합니다")
    now = time.time()
    with _lock:
        for k in [k for k, v in _tokens.items() if v["exp"] < now]:
            _tokens.pop(k)
        for k, v in _tokens.items():
            if v["port"] == port and v["host"] == host:
                v["exp"] = now + TTL
                return k
        k = secrets.token_urlsafe(18)
        _tokens[k] = {"port": port, "host": host, "exp": now + TTL}
        return k


def target(key):
    with _lock:
        v = _tokens.get(key)
        if not v or v["exp"] < time.time():
            return None
        v["exp"] = time.time() + TTL
        return v["host"], v["port"]


def key_from_referer(ref):
    m = KEY_RE.search(urllib.parse.urlparse(ref or "").path)
    return m.group(1) if m else None


def listening(exclude=()):
    """이 Mac에서 듣고 있는 TCP 포트(개발 서버 후보) — [{port, cmd, pid, cwd}]"""
    try:
        out = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpcn"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    rows, pid, cmd = {}, None, ""
    for line in out.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        elif line.startswith("c"):
            cmd = line[1:]
        elif line.startswith("n"):
            addr = line[1:]
            host, _, port = addr.rpartition(":")
            if not port.isdigit():
                continue
            port = int(port)
            if port in exclude or port in rows:
                continue
            if host not in ("*", "127.0.0.1", "[::1]", "localhost", "[::]", "0.0.0.0"):
                continue
            rows[port] = {"port": port, "cmd": cmd, "pid": pid, "host": host}
    skip = {"rapportd", "ControlCenter", "sharingd", "launchd", "AirPlayXPCHelper", "identityservicesd", "WiFiAgent",
            "CrossEXService", "MagicLine4NX", "veraport", "raonk", "Google Chrome", "Antigravity", "Antigravity Helper",
            "language_server"}
    items = [r for r in sorted(rows.values(), key=lambda r: r["port"]) if r["cmd"] not in skip and r["port"] >= 1024]
    cwd = {}
    if items:     # 작업 폴더(어느 프로젝트의 서버인지) — 한 번에
        try:
            out = subprocess.run(["lsof", "-nP", "-a", "-d", "cwd", "-p", ",".join(str(r["pid"]) for r in items), "-Fpn"],
                                 capture_output=True, text=True, timeout=5).stdout
            pid = None
            for line in out.splitlines():
                if line.startswith("p"):
                    pid = int(line[1:])
                elif line.startswith("n") and pid:
                    cwd[pid] = line[1:]
        except Exception:
            pass
    for r in items:
        r["cwd"] = cwd.get(r["pid"], "")
        if r["cmd"] == "com.docker.backend":      # 컨테이너가 연 포트 — 작업 폴더는 의미 없음, 목록 뒤로
            r["cmd"], r["cwd"] = "docker", ""
    items.sort(key=lambda r: (r["cmd"] == "docker", r["port"]))
    return items


def rewrite_location(loc, key, base, port):
    if not loc:
        return loc
    u = urllib.parse.urlparse(loc)
    if u.scheme and u.netloc:
        if u.hostname not in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or (u.port or 80) != port:
            return loc
        loc = urllib.parse.urlunparse(("", "", u.path or "/", u.params, u.query, u.fragment))
    if loc.startswith("/") and not loc.startswith("//") and not KEY_RE.match(loc):
        return "%s/l/%s%s" % (base, key, loc)
    return loc


def proxy(h, key, path, base):
    """요청 하나를 개발 서버로 넘기고 응답을 그대로 돌려준다. h = BaseHTTPRequestHandler"""
    t = target(key)
    if not t:
        raise Denied("중계 열쇠가 만료됐습니다 — Bridge 화면에서 다시 여세요")
    host, port = t
    if (h.headers.get("Upgrade") or "").lower() == "websocket":
        return _tunnel(h, host, port, path)
    n = int(h.headers.get("Content-Length") or 0)
    body = h.rfile.read(n) if n else None
    hdr = {}
    for k, v in h.headers.items():
        lk = k.lower()
        if lk in HOP or lk in ("host", "cookie", "x-forwarded-prefix", "accept-encoding") or lk.startswith("cf-"):
            continue
        if lk == "referer":
            v = _strip_ref(v, key, port)
        if lk == "origin":
            v = "http://localhost:%d" % port
        hdr[k] = v
    hdr["Host"] = "localhost:%d" % port
    ck = [c for c in (h.headers.get_all("Cookie") or [])]
    ck = "; ".join(x.strip() for c in ck for x in c.split(";") if x.strip() and not x.strip().startswith("bridge"))
    if ck:
        hdr["Cookie"] = ck
    try:
        conn = http.client.HTTPConnection(host, port, timeout=120)
        conn.request(h.command, path, body=body, headers=hdr)
        r = conn.getresponse()
    except (ConnectionRefusedError, socket.timeout, OSError) as e:
        msg = i18n.tr("localhost:%d 에 닿지 않습니다 — 개발 서버가 꺼졌거나 다른 포트입니다(%s)" % (port, e)).encode()
        h.send_response(502)
        h.send_header("Content-Type", "text/plain; charset=utf-8")
        h.send_header("Content-Length", str(len(msg)))
        h.end_headers()
        h.wfile.write(msg)
        return
    h.send_response(r.status, r.reason)
    for k, v in r.getheaders():
        lk = k.lower()
        if lk in DROP_RESP:
            continue
        if lk == "location":
            v = rewrite_location(v, key, base, port)
        if lk == "set-cookie" and v.strip().lower().startswith("bridge"):
            continue
        if lk == "content-security-policy":
            v = re.sub(r"frame-ancestors[^;]*;?", "", v)
        h.send_header(k, v)
    h.send_header("Referrer-Policy", "same-origin")
    h.send_header("Set-Cookie", "%s=%s; Path=%s/; HttpOnly; SameSite=Lax; Max-Age=%d" % (COOKIE, key, base, TTL))
    length = r.getheader("Content-Length")
    chunked = length is None and h.command != "HEAD" and r.status not in (204, 304)
    if length is not None:
        h.send_header("Content-Length", length)
    elif chunked:
        h.send_header("Transfer-Encoding", "chunked")
    h.end_headers()
    if h.command == "HEAD" or r.status in (204, 304):
        conn.close()
        return
    try:
        while True:
            chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
            if not chunk:
                break
            if chunked:
                h.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
            else:
                h.wfile.write(chunk)
            h.wfile.flush()
        if chunked:
            h.wfile.write(b"0\r\n\r\n")
    finally:
        conn.close()


def _strip_ref(ref, key, port):
    u = urllib.parse.urlparse(ref)
    p = u.path
    m = KEY_RE.search(p)
    if m:
        p = p[m.end() - 1:] if m.group(2) else "/"
    return "http://localhost:%d%s" % (port, p)


def _tunnel(h, host, port, path):
    """웹소켓: 요청 머리를 그대로 보내고 양쪽을 이어 붙인다"""
    try:
        up = socket.create_connection((host, port), timeout=10)
    except OSError:
        h.send_error(502)
        return
    lines = ["%s %s HTTP/1.1" % (h.command, path)]
    for k, v in h.headers.items():
        lk = k.lower()
        if lk in ("host", "cookie", "x-forwarded-prefix") or lk.startswith("cf-"):
            continue
        if lk == "origin":
            v = "http://localhost:%d" % port
        lines.append("%s: %s" % (k, v))
    lines.insert(1, "Host: localhost:%d" % port)
    up.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    up.settimeout(None)
    h.close_connection = True
    down = h.connection
    h.wfile.flush()

    def pump(a, b):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    t = threading.Thread(target=pump, args=(up, down), daemon=True)
    t.start()
    buffered = h.rfile.peek(0) if hasattr(h.rfile, "peek") else b""
    if buffered:
        up.sendall(h.rfile.read(len(buffered)))
    pump(down, up)
    t.join(5)
    up.close()
