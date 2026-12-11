"""Bridge — 원격 웹 화면에서 Claude Code(Claude·Qwen4) 세션 여러 개를 조종하는 서버.

실행: python3 -m server.app   (launchd 작업, 127.0.0.1:8198 → 역방향 프록시(nginx 등)로 밖에 연다)
"""
import hashlib
import html as html_mod
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import archive, auth, btw, config, deep, files, kofix, gpu2, links, runner, store, qwenuse, sumup, taskapi, taskconv, tasksync, term, transcript, usage
from .runner import HUB, RATE

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
IMG_INLINE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
IMG_CONVERT = {".heic", ".heif", ".bmp", ".tif", ".tiff", ".avif"}
MODES = ("bypassPermissions", "acceptEdits", "default", "plan", "auto", "dontAsk", "readonly")

CSP_APP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
           "media-src 'self' blob:; connect-src 'self'; font-src 'self' data:; frame-src 'self'; frame-ancestors 'none'; "
           "base-uri 'none'; form-action 'self'; object-src 'none'")
CSP_FILE = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'"

_build = {"v": None, "t": 0}


def build_id():
    """화면 파일 지문 — CDN(Cloudflare 등)이 .js·.css를 오래 캐시하므로 주소에 붙인다."""
    if _build["v"] and time.time() - _build["t"] < 3:
        return _build["v"]
    h = hashlib.sha1()
    for dp, dn, fn in os.walk(config.WEB):
        for f in sorted(fn):
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            h.update(("%s:%d:%d;" % (p, st.st_size, st.st_mtime_ns)).encode())
    _build.update(v=h.hexdigest()[:10], t=time.time())
    return _build["v"]


def audit(msg):
    try:
        with open(os.path.join(config.DATA, "logs", "audit.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024.0


class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "bridge"
    sys_version = ""

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------ 공통
    def client_ip(self):
        for h in ("CF-Connecting-IP", "X-Real-IP"):
            v = self.headers.get(h)
            if v:
                return v.strip()
        xf = self.headers.get("X-Forwarded-For")
        if xf:
            return xf.split(",")[0].strip()
        return self.client_address[0]

    def base(self):
        """nginx가 하위 경로(예: example.com/code/)로 넘길 때 알려 주는 접두사. 없으면 ''(전용 호스트·로컬)."""
        v = (self.headers.get("X-Forwarded-Prefix") or "").rstrip("/")
        return v if re.fullmatch(r"(/[A-Za-z0-9._-]+)+", v) else ""

    def https(self):
        return self.headers.get("X-Forwarded-Proto") == "https" or "https" in (self.headers.get("CF-Visitor") or "")

    def cookie(self, name):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    def authed(self):
        return auth.check_token(self.cookie(auth.COOKIE))

    def same_origin(self):
        o = self.headers.get("Origin")
        if not o:
            return True
        host = self.headers.get("Host") or ""
        return urllib.parse.urlparse(o).netloc == host

    def sec_headers(self, csp=CSP_APP):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        if csp:
            self.send_header("Content-Security-Policy", csp)

    def send_json(self, obj, code=200, headers=None, close=False):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        if close:   # 본문을 다 읽지 못한 채 답할 때 — nginx가 이 연결을 다시 쓰면 남은 본문이 다음 요청으로 읽힌다
            self.send_header("Connection", "close")
            self.close_connection = True
        self.send_header("Cache-Control", "no-store")
        self.sec_headers()
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def send_bytes(self, data, ctype, code=200, csp=CSP_APP, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.sec_headers(csp)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_file(self, path, ctype=None, download=False, csp=CSP_FILE, name=None):
        st = os.stat(path)
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            if ctype == "image/svg+xml" and not download:
                pass
            elif not download:
                ctype = "text/plain; charset=utf-8"
        rng = self.headers.get("Range")
        start, end = 0, st.st_size - 1
        code = 200
        if rng and rng.startswith("bytes="):
            try:
                a, b = rng[6:].split(",")[0].split("-")
                if a:
                    start = int(a)
                    end = int(b) if b else end
                else:
                    start = st.st_size - int(b)
                end = min(end, st.st_size - 1)
                code = 206
            except Exception:
                start, end, code = 0, st.st_size - 1, 200
        length = max(0, end - start + 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, st.st_size))
        self.send_header("Cache-Control", "private, no-store")
        fn = name or os.path.basename(path)
        disp = "attachment" if download else "inline"
        self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % (disp, urllib.parse.quote(fn)))
        self.sec_headers(None if ctype == "application/pdf" else csp)
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(262144, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    BODY_MAX = 4 * 1024 * 1024

    def body(self, limit=BODY_MAX):
        raw = getattr(self, "_raw", None)     # do_POST가 미리 다 읽어 둔다
        if raw is None:
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ApiError(413, "요청이 너무 큽니다")
            raw = self.rfile.read(n) if n else b""
        elif len(raw) > limit:
            raise ApiError(413, "요청이 너무 큽니다")
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "JSON이 아닙니다")

    # ------------------------------------------------------------ 진입
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.route_get()
        except ApiError as e:
            self.send_json({"error": e.msg}, e.code)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            traceback.print_exc()
            try:
                self.send_json({"error": "서버 오류: %s" % e}, 500)
            except Exception:
                pass

    def do_POST(self):
        # nginx가 Bridge로 가는 연결을 이어 쓴다(upstream keepalive) — 본문을 남긴 채 답하면 다음 요청이 어긋난다.
        # 그래서 첨부(흘려 받기)가 아니면 본문을 먼저 다 읽고, 다 읽지 못한 채 답할 때는 연결을 닫는다.
        self._raw = None
        path = urllib.parse.urlparse(self.path).path
        streamed = path.startswith("/api/upload")
        done = False
        try:
            if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                raise ApiError(411, "본문 길이가 필요합니다")
            if not streamed:
                n = int(self.headers.get("Content-Length") or 0)
                if n > self.BODY_MAX:
                    raise ApiError(413, "요청이 너무 큽니다")
                self._raw = self.rfile.read(n) if n else b""
                done = True
            if not self.same_origin():
                raise ApiError(403, "다른 출처의 요청입니다")
            if path not in ("/api/login",) and self.headers.get("X-Bridge") != "1":
                raise ApiError(403, "X-Bridge 머리글이 없습니다")
            self.route_post(path)
        except ApiError as e:
            self.send_json({"error": e.msg}, e.code, close=not done)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as e:
            traceback.print_exc()
            try:
                self.send_json({"error": "서버 오류: %s" % e}, 500, close=not done)
            except Exception:
                self.close_connection = True
        finally:
            self._raw = None

    # ------------------------------------------------------------ GET
    def route_get(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}

        if path in ("/", "/index.html"):
            return self.index()
        if path.startswith("/static/"):
            return self.static(path[len("/static/"):])
        if path == "/manifest.webmanifest":
            return self.static("manifest.webmanifest")
        if path == "/favicon.svg":
            return self.static("favicon.svg")
        if path == "/api/health":
            return self.send_json({"ok": True, "version": config.VERSION})
        if path == "/api/ping":   # 화면이 통신 지연을 잰다(5초마다) — 가볍게, 로그인 없이
            return self.send_json({"t": round(time.time(), 3)})
        if path == "/login":
            return self.magic_login(q.get("magic"))
        if path == "/api/me":
            return self.send_json({"authed": self.authed(), "has_password": auth.has_password(),
                                   "version": config.VERSION, "build": build_id()})

        if not self.authed():
            raise ApiError(401, "로그인이 필요합니다")

        if path == "/api/state":
            return self.send_json(self.state_payload())
        if path == "/api/archive":
            return self.send_json(archive.listing())
        if path == "/api/events":
            return self.sse(q.get("cid") or "", q.get("since"))
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/history$", path)
        if m:
            return self.history(m.group(1), q.get("before"))
        m = re.match(r"^/api/projects/(p[0-9a-f]+)/importable$", path)
        if m:
            return self.importable(m.group(1), q.get("all") == "1")
        m = re.match(r"^/api/projects/(p[0-9a-f]+)/usage$", path)
        if m:   # 프로젝트 토큰 사용량(대화 기록에서 셈, 두 번째부터는 늘어난 부분만 읽음)
            u = usage.project_usage(m.group(1))
            if not u:
                raise ApiError(404, "프로젝트가 없습니다")
            return self.send_json(u)
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/btw$", path)
        if m:   # 곁 대화(btw) 문답
            if not store.session(m.group(1)):
                raise ApiError(404, "세션이 없습니다")
            return self.send_json(btw.state(m.group(1)))
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/summary$", path)
        if m:   # 대화 흐름 요약(Qwen) — 만들어 둔 것 + 진행 중 여부
            if not store.session(m.group(1)):
                raise ApiError(404, "세션이 없습니다")
            st = sumup.state(m.group(1))
            res = sumup.public(st["result"])
            if res:
                res["path"] = taskconv.find(m.group(1))
            return self.send_json({"running": st["running"], "result": res})
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/kofix$", path)
        if m:   # 한국어 정제본(원문 지문 → 고친 글) — 기록을 다시 열 때 정제본을 보이려고
            if not store.session(m.group(1)):
                raise ApiError(404, "세션이 없습니다")
            return self.send_json({k: {"text": v["text"], "found": v.get("found"), "left": v.get("left")}
                                   for k, v in kofix.saved(m.group(1)).items()})
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/links$", path)
        if m:   # 이 대화에 나온 URL(처음 나온 시간순)
            s = store.session(m.group(1))
            if not s:
                raise ApiError(404, "세션이 없습니다")
            return self.send_json(links.session_links(s["id"], s.get("cwd")))
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/usage$", path)
        if m:
            s = store.session(m.group(1))
            if not s:
                raise ApiError(404, "세션이 없습니다")
            u = usage.session_usage(s["id"], s.get("cwd"))
            u["ctx_window"] = s.get("ctx_window") or runner.CTX_WIN.get(u["model"]) or 0
            return self.send_json(u)
        if path == "/api/claude-sessions":
            items = transcript.scan_all(limit=int(q.get("limit") or 120))
            known = set(s["id"] for s in store.sessions())
            for it in items:
                it["known"] = it["id"] in known
            return self.send_json({"items": items})
        if path == "/api/files":
            root = self.project_root(q.get("project"), q.get("sid"))
            try:
                if q.get("op") == "read":
                    return self.send_json(files.read(root, q.get("path", "")))
                return self.send_json(files.listdir(root, q.get("path", "")))
            except files.PathError as e:
                raise ApiError(400, str(e))
        if path == "/api/files/raw":
            root = self.project_root(q.get("project"), q.get("sid"))
            try:
                p = files.resolve(root, q.get("path", ""))
            except files.PathError as e:
                raise ApiError(400, str(e))
            if not os.path.isfile(p):
                raise ApiError(404, "파일이 없습니다")
            return self.send_file(p, download=q.get("dl") == "1")
        m = re.match(r"^/api/uploads/([0-9a-f-]{36})/([^/]+)$", path)
        if m:
            p = os.path.join(config.DATA, "uploads", m.group(1), urllib.parse.unquote(m.group(2)))
            if not os.path.isfile(p) or os.path.dirname(os.path.realpath(p)) != os.path.realpath(
                    os.path.join(config.DATA, "uploads", m.group(1))):
                raise ApiError(404, "파일이 없습니다")
            return self.send_file(p, download=q.get("dl") == "1")
        if path == "/api/git":
            root = self.project_root(q.get("project"), q.get("sid"))
            if q.get("op") == "diff":
                return self.send_json(files.git_diff(root, q.get("path") or None, q.get("staged") == "1"))
            return self.send_json(files.git_status(root))
        if path == "/api/search-files":
            root = self.project_root(q.get("project"), q.get("sid"))
            return self.send_json({"items": files.search(root, q.get("q", ""))})
        if path == "/api/fs/dirs":
            return self.send_json(self.dir_suggest(q.get("path", "")))
        if path == "/api/gpu2":
            return self.send_json(gpu2.status(force=q.get("force") == "1"))
        if path == "/api/gpu2/log":
            try:
                txt = gpu2.log(q.get("ref", ""), int(q.get("n") or 200))
            except Exception as e:
                txt = "기록을 가져오지 못했습니다: %s" % e
            return self.send_bytes(txt.encode("utf-8"), "text/plain; charset=utf-8")
        if path == "/api/terms":
            return self.send_json({"items": [t.info() for t in term.TERMS.values()]})
        m = re.match(r"^/api/terms/([0-9a-f]+)/ws$", path)
        if m:
            return self.term_ws(m.group(1))
        if path.startswith("/api/tasks/"):   # 업무 지도
            try:
                return self.send_json(taskapi.get(path, q))
            except taskapi.Err as e:
                raise ApiError(e.code, e.msg)
        raise ApiError(404, "없는 경로입니다")

    # ------------------------------------------------------------ POST
    def route_post(self, path):
        if path == "/api/login":
            return self.login()
        if not self.authed():
            raise ApiError(401, "로그인이 필요합니다")
        if path == "/api/logout":
            auth.drop_token(self.cookie(auth.COOKIE))
            return self.send_json({"ok": True}, headers={"Set-Cookie": self.cookie_header("", 0)})
        if path == "/api/logout-all":
            auth.drop_all()
            return self.send_json({"ok": True}, headers={"Set-Cookie": self.cookie_header("", 0)})
        if path == "/api/auth/password":
            b = self.body()
            if auth.has_password() and not auth.check_password(b.get("current") or ""):
                raise ApiError(403, "지금 비밀번호가 맞지 않습니다")
            try:
                auth.set_password(b.get("new") or "")
            except ValueError as e:
                raise ApiError(400, str(e))
            audit("password changed ip=%s" % self.client_ip())
            return self.send_json({"ok": True})
        if path == "/api/watch":
            b = self.body()
            cid, sid = b.get("cid") or "", b.get("sid")
            HUB.watch[cid] = sid
            HUB.seen[cid] = time.time()
            if sid and store.session(sid) and store.session(sid).get("unread"):
                store.update_session(sid, unread=False)
                runner.get_run(sid).publish_sess()
            return self.send_json({"ok": True, "seq": HUB.seq})
        if path == "/api/settings":
            b = self.body()
            return self.send_json({"settings": store.update_settings(**b)})
        if path == "/api/projects":
            return self.create_project(self.body())
        if path == "/api/projects/order":
            store.reorder_projects(self.body().get("order") or [])
            HUB.publish({"t": "state"})
            return self.send_json({"ok": True})
        m = re.match(r"^/api/projects/(p[0-9a-f]+)(/delete)?$", path)
        if m:
            pid = m.group(1)
            if not store.project(pid):
                raise ApiError(404, "프로젝트가 없습니다")
            if m.group(2):
                store.delete_project(pid)
            else:
                b = self.body()
                if "path" in b and b["path"]:
                    p = os.path.realpath(os.path.expanduser(b["path"]))
                    if not os.path.isdir(p):
                        raise ApiError(400, "폴더가 없습니다")
                    b["path"] = p
                store.update_project(pid, **{k: b.get(k) for k in ("name", "color", "collapsed", "defaults", "note", "path")})
            HUB.publish({"t": "state"})
            return self.send_json({"ok": True})
        if path.startswith("/api/tasks/"):   # 업무 지도
            try:
                return self.send_json(taskapi.post(path, self.body()))
            except taskapi.Err as e:
                raise ApiError(e.code, e.msg)
        if path == "/api/sessions":
            return self.create_session(self.body())
        if path == "/api/sessions/import":
            return self.import_session(self.body())
        if path.startswith("/api/upload"):
            return self.upload()
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})(?:/([a-z-]+))?$", path)
        if m:
            return self.session_action(m.group(1), m.group(2) or "update")
        if path == "/api/gpu2/approve":
            ref = self.body().get("ref")
            audit("gpu2 approve %s ip=%s" % (ref, self.client_ip()))
            try:
                return self.send_json(gpu2.approve(ref))
            except Exception as e:
                raise ApiError(502, "승인 실패: %s" % e)
        if path == "/api/gpu2/cancel":
            ref = self.body().get("ref")
            audit("gpu2 cancel %s ip=%s" % (ref, self.client_ip()))
            try:
                return self.send_json(gpu2.cancel(ref))
            except Exception as e:
                raise ApiError(502, "취소 실패: %s" % e)
        if path == "/api/terms":
            b = self.body()
            root = self.project_root(b.get("project"), b.get("sid"))
            p = store.project(b.get("project")) if b.get("project") else None
            title = b.get("title") or (p["name"] if p else os.path.basename(root))
            try:
                t = term.create(b.get("project"), root, title)
            except RuntimeError as e:
                raise ApiError(400, str(e))
            audit("term open %s cwd=%s ip=%s" % (t.id, root, self.client_ip()))
            return self.send_json(t.info())
        m = re.match(r"^/api/terms/([0-9a-f]+)/(close|rename)$", path)
        if m:
            t = term.TERMS.get(m.group(1))
            if m.group(2) == "close":
                term.close(m.group(1))
            elif t:
                t.title = (self.body().get("title") or t.title)[:60]
            return self.send_json({"ok": True})
        raise ApiError(404, "없는 경로입니다")

    # ------------------------------------------------------------ 화면 파일
    def index(self):
        with open(os.path.join(config.WEB, "index.html"), encoding="utf-8") as f:
            html = f.read().replace("__V__", build_id()).replace("__BASE__", self.base()).replace("__USER__", html_mod.escape(config.LOGIN_NAME, quote=True))
        self.send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", extra={"X-Frame-Options": "DENY"})

    def static(self, rel):
        p = os.path.realpath(os.path.join(config.WEB, rel))
        if not p.startswith(os.path.realpath(config.WEB) + os.sep) or not os.path.isfile(p):
            raise ApiError(404, "없음")
        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
        if p.endswith(".js") or p.endswith(".mjs"):
            ctype = "text/javascript; charset=utf-8"
        elif p.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        elif p.endswith(".webmanifest"):
            ctype = "application/manifest+json"
        with open(p, "rb") as f:
            data = f.read()
        self.send_bytes(data, ctype)

    # ------------------------------------------------------------ 로그인
    def cookie_header(self, tok, max_age):
        parts = ["%s=%s" % (auth.COOKIE, tok), "Path=%s/" % self.base(), "HttpOnly", "SameSite=Strict", "Max-Age=%d" % max_age]
        if self.https():
            parts.append("Secure")
        return "; ".join(parts)

    def login(self):
        ip = self.client_ip()
        blk = auth.login_blocked(ip)
        if blk:
            raise ApiError(429, blk)
        b = self.body(limit=4096)
        if not auth.has_password():
            raise ApiError(400, "아직 비밀번호가 없습니다. Mac에서 bridge passwd 로 정하거나 1회용 링크로 들어와 설정에서 정하세요")
        if not auth.check_password(b.get("password") or ""):
            auth.note_fail(ip)
            time.sleep(0.8)
            raise ApiError(403, "비밀번호가 맞지 않습니다")
        tok = auth.new_session(ip, self.headers.get("User-Agent"), "password")
        self.send_json({"ok": True}, headers={"Set-Cookie": self.cookie_header(tok, config.SESSION_DAYS * 86400)})

    def magic_login(self, tok):
        if tok and auth.use_magic(tok):
            sess = auth.new_session(self.client_ip(), self.headers.get("User-Agent"), "magic-link")
            self.send_response(302)
            self.send_header("Location", self.base() + "/")
            self.send_header("Set-Cookie", self.cookie_header(sess, config.SESSION_DAYS * 86400))
            self.send_header("Content-Length", "0")
            self.sec_headers()
            self.end_headers()
            return
        self.send_bytes(("링크가 만료되었거나 이미 쓰였습니다. <a href='%s/'>처음으로</a>" % self.base()).encode("utf-8"),
                        "text/html; charset=utf-8", 403)

    # ------------------------------------------------------------ 상태·SSE
    def state_payload(self):
        sess = []
        for s in store.sessions():
            d = runner.public_session(s["id"])
            if d:
                sess.append(d)
        return {
            "projects": store.projects(),
            "sessions": sess,
            "settings": store.settings(),
            "rate": RATE,
            "qwen": qwenuse.summary(),
            "version": config.VERSION,
            "build": build_id(),
            "has_password": auth.has_password(),
            "logins": auth.token_count(),
            "terms": [t.info() for t in term.TERMS.values()],
            "seq": HUB.seq,
            "public_url": config.PUBLIC_URL,
            "home": config.HOME,
            "link_domain": config.LINK_DOMAIN,
            "path_strip": config.PATH_STRIP,
            "archive_root": archive.ROOT,
            "gpu": {"on": bool(config.GPUQ or config.GPU_STATUS), "name": config.GPU_NAME},
            "models": runner.MODELS,
            "ctx_windows": runner.CTX_WIN,
        }

    def sse(self, cid, since):
        if not cid:
            raise ApiError(400, "cid가 없습니다")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.sec_headers()
        self.end_headers()
        self.close_connection = True
        last = int(since) if since and since.isdigit() else HUB.seq
        HUB.seen[cid] = time.time()
        w = self.wfile
        w.write(b"retry: 2000\n\n")
        w.write(("data: %s\n\n" % json.dumps({"t": "hello", "seq": HUB.seq})).encode())
        w.flush()
        try:
            while True:
                with HUB.cond:
                    HUB.cond.wait_for(lambda: HUB.seq > last, timeout=15)
                evs, last, resync = HUB.collect(cid, last)
                HUB.seen[cid] = time.time()
                out = []
                if resync:
                    out.append('data: {"t":"resync"}\n\n')
                for e in evs:
                    out.append("data: %s\n\n" % e)
                if not out:
                    out.append(": ping\n\n")
                w.write("".join(out).encode("utf-8"))
                w.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    # ------------------------------------------------------------ 프로젝트
    def project_root(self, pid, sid=None):
        if sid and not pid:
            s = store.session(sid)
            if s:
                if s.get("cwd") and os.path.isdir(s["cwd"]):
                    return s["cwd"]
                pid = s.get("project")
        p = store.project(pid) if pid else None
        if pid == "uploads" and sid and UUID_RE.match(sid):
            d = os.path.join(config.DATA, "uploads", sid)
            os.makedirs(d, exist_ok=True)
            return d
        if not p:
            raise ApiError(404, "프로젝트가 없습니다")
        return p["path"]

    def dir_suggest(self, raw):
        raw = os.path.expanduser(raw or "~/")
        base, part = (raw, "") if raw.endswith("/") else os.path.split(raw)
        base = base or "/"
        out = []
        try:
            with os.scandir(base) as it:
                for e in it:
                    if e.name.startswith(".") and not part.startswith("."):
                        continue
                    if part and not e.name.lower().startswith(part.lower()):
                        continue
                    try:
                        if e.is_dir():
                            out.append(os.path.join(base, e.name))
                    except OSError:
                        pass
        except OSError:
            pass
        out.sort(key=str.lower)
        info = None
        if os.path.isdir(raw):
            info = {"path": os.path.realpath(raw), "git": os.path.isdir(os.path.join(raw, ".git")),
                    "claude_md": os.path.isfile(os.path.join(raw, "CLAUDE.md")),
                    "sessions": len(transcript.scan_all(limit=500, cwd=os.path.realpath(raw)))}
        return {"items": out[:60], "info": info}

    def create_project(self, b):
        p = os.path.realpath(os.path.expanduser(b.get("path") or ""))
        if not b.get("path") or not os.path.isdir(p):
            raise ApiError(400, "폴더가 없습니다: %s" % (b.get("path") or ""))
        ex = store.project_for_path(p)
        if ex:
            return self.send_json(ex)
        pr = store.add_project(b.get("name") or "", p, b.get("defaults") or {})
        audit("project add %s %s" % (pr["id"], p))
        HUB.publish({"t": "state"})
        return self.send_json(pr)

    def importable(self, pid, include_known=False):
        """이 폴더의 Claude 대화. include_known(/resume 고르기) = Bridge 목록에 이미 있는 것도 known 표시와 함께."""
        p = store.project(pid)
        if not p:
            raise ApiError(404, "프로젝트가 없습니다")
        known = {s["id"]: s for s in store.sessions()}
        items = []
        for i in transcript.scan_all(limit=200, cwd=os.path.realpath(p["path"])):
            k = known.get(i["id"])
            if k and not include_known:
                continue
            if k:
                i["known"] = True
                i["bridge_title"] = k.get("title") or ""
                i["backend"] = k.get("backend") or "claude"
                i["archived"] = bool(k.get("archived"))
            items.append(i)
        return self.send_json({"items": items})

    # ------------------------------------------------------------ 세션
    def create_session(self, b):
        pid = b.get("project")
        p = store.project(pid)
        if not p:
            raise ApiError(404, "프로젝트가 없습니다")
        sid = b.get("id") or str(uuid.uuid4())
        if not UUID_RE.match(sid) or store.session(sid):
            sid = str(uuid.uuid4())
        st = store.settings()
        backend = b.get("backend") or p.get("defaults", {}).get("backend") or st.get("default_backend") or "claude"
        mode = b.get("mode") or p.get("defaults", {}).get("mode") or st.get("default_mode") or "bypassPermissions"
        if mode not in MODES:
            mode = "bypassPermissions"
        model = b.get("model") if b.get("model") is not None else (p.get("defaults", {}).get("model") or st.get("default_model") or "")
        wt = ""
        if b.get("worktree"):
            wt = re.sub(r"[^A-Za-z0-9._-]", "-", str(b.get("worktree") if b.get("worktree") is not True else "bridge-" + sid[:8]))[:40]
        s = store.add_session(sid, pid, backend, model=model if backend != "qwen" else "", mode=mode,
                              effort=b.get("effort") or "", title=(b.get("title") or "")[:120], cwd=p["path"], worktree=wt)
        audit("session new %s project=%s backend=%s ip=%s" % (sid, pid, backend, self.client_ip()))
        runner.get_run(sid).publish_sess()
        return self.send_json(runner.public_session(sid))

    def import_session(self, b):
        sid = b.get("sid") or ""
        if not UUID_RE.match(sid):
            raise ApiError(400, "세션 id가 이상합니다")
        if store.session(sid):
            return self.send_json(runner.public_session(sid))
        meta = transcript.meta_of(sid)
        if not meta:
            raise ApiError(404, "대화 기록이 없습니다")
        cwd = meta.get("cwd") or ""
        pid = b.get("project")
        if not pid:
            pr = store.project_for_path(cwd) if cwd and os.path.isdir(cwd) else None
            if not pr:
                if not cwd or not os.path.isdir(cwd):
                    raise ApiError(400, "그 대화의 작업 폴더가 없습니다: %s" % cwd)
                pr = store.add_project("", os.path.realpath(cwd))
                HUB.publish({"t": "state"})
            pid = pr["id"]
        title = meta.get("title") or meta.get("first_prompt") or ""
        st = store.settings()
        s = store.add_session(sid, pid, b.get("backend") or "claude", model="", mode=st.get("default_mode") or "bypassPermissions",
                              title=title[:120], cwd=cwd, imported=True)
        store.update_session(sid, updated=meta.get("mtime") or time.time())
        audit("session import %s" % sid)
        runner.get_run(sid).publish_sess()
        HUB.publish({"t": "state"})
        return self.send_json(runner.public_session(sid))

    def history(self, sid, before):
        s = store.session(sid)
        if not s:
            raise ApiError(404, "세션이 없습니다")
        h = transcript.history(sid, s.get("cwd"), before=before)
        r = runner.RUNS.get(sid)
        if before is None and (not r or not r.alive()):
            # 데스크톱·터미널에서 쓰던(또는 가져온) 대화도 머리줄에 맥락 크기가 보이게 기록에서 채운다
            try:
                u = usage.session_usage(sid, s.get("cwd"))
                if u["ctx"] and (u["ctx"] != s.get("ctx_tokens") or u["model"] != s.get("ctx_model")):
                    store.update_session(sid, ctx_tokens=u["ctx"], ctx_model=u["model"])
            except Exception:
                pass
        h["live"] = r.snapshot() if r else None
        h["session"] = runner.public_session(sid)
        h["elsewhere"] = bool((not r or not r.alive()) and h.get("mtime") and time.time() - h["mtime"] < 120)
        return self.send_json(h)

    def session_action(self, sid, act):
        s = store.session(sid)
        if not s:
            raise ApiError(404, "세션이 없습니다")
        r = runner.get_run(sid)
        b = self.body(limit=2 * 1024 * 1024)
        if act == "update":
            upd = {}
            if "title" in b:
                upd["title"] = str(b["title"])[:120]
            if "pinned" in b:
                upd["pinned"] = bool(b["pinned"])
            if "note" in b:
                upd["note"] = str(b["note"] or "")[:20000]
            if "archived" in b and bool(b["archived"]) != bool(s.get("archived")):
                # 보관 = 대화 기록을 SSD 보관 폴더로 옮김(server/archive.py), 꺼내기 = 원래 자리로
                try:
                    if b["archived"]:
                        archive.archive(sid)
                        audit("session archive %s → %s" % (sid, (store.session(sid).get("archive") or {}).get("path", "(목록만)")))
                    else:
                        archive.restore(sid)
                        audit("session restore %s" % sid)
                except archive.ArchiveError as e:
                    raise ApiError(409, str(e))
                s = store.session(sid)
            if "project" in b and store.project(b["project"]):
                upd["project"] = b["project"]
            if "mode" in b and b["mode"] in MODES:
                upd["mode"] = b["mode"]
                was_ro = (s.get("mode") == runner.READONLY)
                if was_ro != (b["mode"] == runner.READONLY):
                    upd["ro_lifted"] = was_ro      # 푼 경우만 — 다음 메시지에 「풀렸습니다」를 붙임
                try:
                    r.set_mode(b["mode"])       # 지금 턴에도 바로(검토만 = dontAsk)
                    if was_ro != (b["mode"] == runner.READONLY) and r.alive():
                        # 거부 목록·덧붙인 지시는 띄울 때만 들어간다 → 쉬고 있으면 바로, 돌고 있으면 턴이 끝난 뒤 내림
                        if r.state == "idle" and not r.unechoed:
                            r.stop("권한 방식 바뀜 — 다음 메시지에서 새 방식으로 다시 시작")
                        else:
                            r.relaunch = True
                except Exception:
                    pass
            if "model" in b and s.get("backend") != "qwen":
                upd["model"] = b["model"] or ""
                try:
                    r.set_model(b["model"] or "")
                except Exception:
                    pass
            if "effort" in b:
                upd["effort"] = b["effort"] or ""
                if r.alive() and r.state == "idle":
                    r.stop("생각 세기 바꿈 — 다음 메시지에서 다시 시작")
            if "backend" in b and b["backend"] in ("claude", "qwen") and not s.get("started"):
                upd["backend"] = b["backend"]
                if b["backend"] == "qwen":
                    upd["model"] = ""
            store.update_session(sid, **upd)
            r.publish_sess()
            return self.send_json(runner.public_session(sid))
        if act == "btw":   # 곁 질문 — 본 작업을 멈추지 않음
            text = (b.get("text") or "").strip()
            if not text:
                raise ApiError(400, "물을 내용이 없습니다")
            try:
                item = btw.ask(sid, text[:20000])
            except RuntimeError as e:
                raise ApiError(409, str(e))
            audit("btw %s chars=%d ip=%s" % (sid, len(text), self.client_ip()))
            return self.send_json({"ok": True, "item": item})
        if act == "kofix":   # 한국어 정제 — Qwen 답에 섞인 한자·가나 등을 한국어로(server/kofix.py)
            text = b.get("text") or ""
            if not text or len(text) > 200000:
                raise ApiError(400, "정제할 글이 없습니다")
            if not kofix.count(text):
                return self.send_json({"text": text, "found": 0, "left": 0, "key": kofix.key(text), "mapping": {}})
            try:
                res = kofix.fix_and_save(sid, text)
            except Exception as e:
                raise ApiError(502, "Qwen4 호출 실패: %s" % e)
            audit("kofix %s found=%s left=%s ip=%s" % (sid, res.get("found"), res.get("left"), self.client_ip()))
            return self.send_json(res)
        if act == "summary":   # 대화 흐름 요약 시작(server/sumup.py, gpu2 Qwen4)
            audit("summary %s ip=%s" % (sid, self.client_ip()))
            return self.send_json({"running": sumup.start(sid, s.get("title") or "")})
        if act == "btw-cancel":
            return self.send_json({"ok": btw.cancel(sid)})
        if act == "btw-clear":
            btw.clear(sid)
            return self.send_json({"ok": True})
        if act == "send":
            text = (b.get("text") or "").rstrip()
            atts = b.get("attachments") or []
            if not text and not atts:
                raise ApiError(400, "보낼 내용이 없습니다")
            if s.get("handoff") and b.get("force") is not True and transcript.recently_written(sid, s.get("cwd"), 120) \
                    and not r.alive():
                raise ApiError(409, "데스크톱/터미널에서 방금까지 쓰던 대화입니다. 그쪽을 멈춘 뒤 보내거나 '그래도 보내기'를 누르세요")
            if s.get("archive"):            # 보관된 세션에 이어 쓰기 — 먼저 원래 자리로 꺼낸다
                try:
                    archive.restore(sid)
                    audit("session restore %s (보내기)" % sid)
                except archive.ArchiveError as e:
                    raise ApiError(409, "보관 폴더에서 꺼내지 못했습니다 — " + str(e))
                s = store.session(sid)
                r.publish_sess()
            content = self.build_content(sid, text, atts)
            if not s.get("title"):
                store.update_session(sid, title=(text.splitlines()[0] if text else "첨부 파일")[:80])
            store.update_session(sid, updated=time.time(), handoff=None)
            if s.get("project"):
                store.bump_activity(s["project"])
            lv = deep.level(s)
            tag = ""
            if not text.lstrip().startswith("/"):
                if s.get("mode") == runner.READONLY:
                    # 「검토만」: 메시지마다 짧게 다시 알린다(Qwen이 덧붙인 시스템 지시를 놓칠 때가 있음). 화면은 꼬리표를 떼고 딱지로 보인다
                    tag = runner.READONLY_TAG
                elif s.get("ro_lifted"):
                    tag = runner.READONLY_OFF_TAG
                    store.update_session(sid, ro_lifted=False)
            if tag:
                for blk in content:
                    if blk.get("type") == "text":
                        blk["text"] = tag + blk["text"]
                        break
            try:
                if lv == "ultra" and not text.lstrip().startswith("/"):
                    deep.ultra_send(r, content)        # 갈래 분석 뒤 보냄(스레드) — review_due는 보낼 때 켬
                else:
                    if lv and not text.lstrip().startswith("/"):
                        store.update_session(sid, review_due=True)
                    r.send_user(content)
            except RuntimeError as e:
                raise ApiError(409, str(e))
            except Exception as e:
                raise ApiError(500, "세션 시작 실패: %s" % e)
            audit("send %s chars=%d atts=%d ip=%s" % (sid, len(text), len(atts), self.client_ip()))
            return self.send_json({"ok": True})
        if act == "interrupt":
            deep.cancel(sid)
            store.update_session(sid, review_due=False)
            r.interrupt()
            return self.send_json({"ok": True})
        if act == "stop":
            r.stop("사용자가 끔")
            return self.send_json({"ok": True})
        if act == "kill":
            r.kill()
            return self.send_json({"ok": True})
        if act == "read":
            store.update_session(sid, unread=False)
            r.publish_sess()
            return self.send_json({"ok": True})
        if act == "respond":
            rid = b.get("rid")
            beh = b.get("behavior")
            info = r.pending.get(rid)
            if not info:
                raise ApiError(409, "이미 처리됐거나 사라진 요청입니다")
            perms = None
            upd_input = None
            if info["kind"] == "question" and beh == "allow":
                upd_input = dict(info["input"])
                upd_input["answers"] = b.get("answers") or {}
            if info["kind"] == "tool" and beh == "allow" and b.get("always"):
                perms = []
                for sg in info.get("suggestions") or []:
                    sg = dict(sg)
                    sg["destination"] = "session"
                    perms.append(sg)
            try:
                r.respond(rid, beh, updated_input=upd_input, message=b.get("message") or "", permissions=perms,
                          interrupt=bool(b.get("interrupt")))
            except KeyError as e:
                raise ApiError(409, str(e))
            if info["kind"] == "plan" and beh == "allow" and b.get("mode") in MODES:
                try:
                    r.set_mode(b["mode"])
                    store.update_session(sid, mode=b["mode"])
                    r.publish_sess()
                except Exception:
                    pass
            audit("respond %s %s %s %s" % (sid, info["kind"], info["tool"], beh))
            return self.send_json({"ok": True})
        if act == "delete":
            if r.alive():
                r.stop("목록에서 지움")
            store.delete_session(sid)
            HUB.publish({"t": "state"})
            audit("session delete %s (대화 기록은 남김)" % sid)
            return self.send_json({"ok": True})
        if act == "handoff":
            return self.handoff(s, r, b)
        raise ApiError(404, "없는 동작입니다")

    def handoff(self, s, r, b):
        if r.state == "busy" and not b.get("force"):
            raise ApiError(409, "작업 중입니다. 끝나거나 중단한 뒤에 넘기세요")
        if s.get("backend") == "qwen":
            raise ApiError(400, "Qwen4 세션은 데스크톱 앱으로 넘길 수 없습니다(터미널 명령을 쓰세요)")
        if r.alive():
            r.stop("데스크톱으로 넘김")
            for _ in range(40):
                if not r.alive():
                    break
                time.sleep(0.15)
        cwd = s.get("cwd") or (store.project(s["project"]) or {}).get("path") or config.HOME
        env = runner.backend_env("claude")
        try:
            p = subprocess.run([config.CLAUDE_BIN, "--desktop", "--resume", s["id"]], cwd=cwd, env=env,
                               capture_output=True, timeout=25, stdin=subprocess.DEVNULL)
            out = (p.stdout + p.stderr).decode("utf-8", "replace")[-1500:]
            ok = p.returncode == 0
        except subprocess.TimeoutExpired:
            ok, out = True, "(25초 안에 끝나지 않음 — 데스크톱 앱이 열렸는지 확인하세요)"
        store.update_session(s["id"], handoff={"to": "desktop", "ts": time.time(), "ok": ok})
        r.publish_sess()
        audit("handoff desktop %s ok=%s" % (s["id"], ok))
        return self.send_json({"ok": ok, "output": out})

    # ------------------------------------------------------------ 첨부
    def upload(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        sid = q.get("sid") or ""
        if not UUID_RE.match(sid):
            raise ApiError(400, "세션 id가 이상합니다")
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            raise ApiError(411, "본문 길이가 필요합니다")
        if n > config.UPLOAD_MAX:
            raise ApiError(413, "파일이 너무 큽니다(최대 %s)" % human(config.UPLOAD_MAX))
        name = urllib.parse.unquote(self.headers.get("X-Filename") or q.get("name") or "file")
        name = os.path.basename(name).replace("\0", "")
        name = re.sub(r"[/\\:]", "_", name).strip() or "file"
        if name.startswith("."):
            name = "_" + name
        d = os.path.join(config.DATA, "uploads", sid)
        os.makedirs(d, exist_ok=True)
        stamp = time.strftime("%m%d-%H%M%S")
        base = "%s-%s" % (stamp, name[-120:])
        dest = os.path.join(d, base)
        i = 1
        while os.path.exists(dest):
            root, ext = os.path.splitext(base)
            dest = os.path.join(d, "%s-%d%s" % (root, i, ext))
            i += 1
        left = n
        with open(dest + ".part", "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left > 0:
            os.remove(dest + ".part")
            raise ApiError(400, "올리기가 중간에 끊겼습니다")
        os.replace(dest + ".part", dest)
        mime = self.headers.get("X-Mime") or mimetypes.guess_type(dest)[0] or "application/octet-stream"
        ext = os.path.splitext(dest)[1].lower()
        kind = "image" if ext in IMG_INLINE or ext in IMG_CONVERT or ext == ".svg" else \
            "pdf" if ext == ".pdf" else "file"
        audit("upload %s %s %d" % (sid, os.path.basename(dest), n))
        return self.send_json({"name": name, "file": os.path.basename(dest), "path": dest, "size": n, "mime": mime,
                               "kind": kind, "url": "/api/uploads/%s/%s" % (sid, urllib.parse.quote(os.path.basename(dest)))})

    def build_content(self, sid, text, atts):
        updir = os.path.realpath(os.path.join(config.DATA, "uploads", sid))
        images, notes = [], []
        for a in atts[:30]:
            p = os.path.realpath(os.path.join(updir, os.path.basename(a.get("file") or "")))
            if not p.startswith(updir + os.sep) or not os.path.isfile(p):
                continue
            size = os.path.getsize(p)
            ext = os.path.splitext(p)[1].lower()
            mime = mimetypes.guess_type(p)[0] or "application/octet-stream"
            notes.append("- %s (%s, %s)" % (p, mime, human(size)))
            if len(images) >= 12:
                continue
            if ext in IMG_INLINE or ext in IMG_CONVERT:
                inline = self.inline_image(p, ext, size)
                if inline:
                    images.append(transcript.image_block_from_file(*inline))
        if notes:
            text = (text + "\n\n" if text else "") + "<attachments>\n사용자가 웹 화면에서 첨부한 파일입니다(필요하면 Read 도구로 여세요).\n" \
                + "\n".join(notes) + "\n</attachments>"
        return images + [{"type": "text", "text": text}]

    def inline_image(self, p, ext, size):
        """API 한도(5MB·8000px) 안으로 — 크거나 HEIC 등이면 macOS sips 로 JPEG 축소본을 만든다."""
        if ext in IMG_INLINE and size <= config.INLINE_IMAGE_MAX and ext != ".gif":
            try:
                out = subprocess.run(["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", p],
                                     capture_output=True, timeout=10).stdout.decode()
                dims = [int(x) for x in re.findall(r"pixel(?:Width|Height): (\d+)", out)]
                if dims and max(dims) <= 7800:
                    return p, IMG_INLINE[ext]
            except Exception:
                return p, IMG_INLINE[ext]
        if ext == ".gif" and size <= config.INLINE_IMAGE_MAX:
            return p, "image/gif"
        small = p + ".inline.jpg"
        try:
            subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "85", "-Z", "2400", p,
                            "--out", small], capture_output=True, timeout=30, check=True)
            if os.path.getsize(small) <= config.INLINE_IMAGE_MAX:
                return small, "image/jpeg"
        except Exception:
            pass
        return None

    # ------------------------------------------------------------ 터미널(WebSocket)
    def term_ws(self, tid):
        t = term.TERMS.get(tid)
        if not t:
            raise ApiError(404, "터미널이 없습니다")
        if self.headers.get("Upgrade", "").lower() != "websocket" or not self.same_origin():
            raise ApiError(400, "WebSocket 요청이 아닙니다")
        term.handshake(self)
        self.close_connection = True
        ws = term.WS(self.rfile, self.wfile)
        t.attach(ws)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # 기본 5 — 화면을 열 때 자산 요청 10여 개가 Cloudflare→nginx→Docker를 거쳐 한꺼번에 오면 넘쳐 연결 거부(502)가 났다(12-07)
    request_queue_size = 128


def main():
    config.ensure_dirs()
    store.load()
    runner.reap_orphans()
    threading.Thread(target=store.flusher, daemon=True).start()
    threading.Thread(target=runner.reaper, daemon=True).start()
    threading.Thread(target=runner.base_env, daemon=True).start()   # 로그인 셸 환경을 미리 받아 둠
    threading.Thread(target=runner.refresh_models_if_stale, daemon=True).start()
    threading.Thread(target=gpu2.sampler, daemon=True).start()
    runner.load_rate()
    threading.Thread(target=qwenuse.sampler, args=(lambda q: HUB.publish({"t": "qwen", "qwen": q}),), daemon=True).start()
    tasksync.PUBLISH = HUB.publish   # 업무 지도: 대화 → Qwen 자동 배치·동기화
    sumup.PUBLISH = HUB.publish      # 대화 흐름 요약(Qwen) 진행
    tasksync.start()   # gpu2 사용률 1시간 기록(시간 띠)   # 모델·effort 고르기 목록(CLI가 알려 줌)
    srv = Server((config.HOST, config.PORT), H)

    def bye(*_):
        print("stopping…", flush=True)
        runner.stop_all()
        term.close_all()
        store.save(force=True)
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    print("bridge %s on http://%s:%d data=%s" % (config.VERSION, config.HOST, config.PORT, config.DATA), flush=True)
    srv.serve_forever()
    time.sleep(1.5)


if __name__ == "__main__":
    main()
