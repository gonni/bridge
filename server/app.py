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

from . import i18n
from . import decide
from . import setup as envsetup
from . import archive, auth, autopick, btw, checkpoint, codexuse, config, deep, digest, fatigue, engines, llmroute, llmstate, mcpman, persona, planreview, preview, files, kofix, gpu2, links, projinfo, push, qsum, relay, runner, sched, sessref, store, qwenuse, sumup, taskapi, taskconv, tasksync, term, tidy, transcript, usage, window
from .runner import HUB, RATE

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
IMG_INLINE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
IMG_CONVERT = {".heic", ".heif", ".bmp", ".tif", ".tiff", ".avif"}
MODES = ("bypassPermissions", "acceptEdits", "default", "plan", "auto", "dontAsk", "readonly")

CSP_APP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
           "media-src 'self' blob:; connect-src 'self'; font-src 'self' data:; frame-src 'self'; frame-ancestors 'none'; "
           "base-uri 'none'; form-action 'self'; object-src 'none'")
IMG_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")   # 기록 그림을 그 종류로 내주는 것(그 밖은 내려받기로)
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


def setup_watch():
    """터미널에서 `bridge config set …` 으로 바꾼 환경 설정을 돌고 있는 서버가 따라간다(3초마다 파일 시각만 본다)."""
    n = 0
    while True:
        time.sleep(3)
        n += 1
        if n % 20 == 0:   # 1분마다: CLI 를 새 판으로 올렸으면(자동 업데이트) 모델 목록을 다시 받는다 — 새 모델이 고르기 칸에 바로
            try:
                runner.refresh_models_if_cli_changed()
            except Exception:
                traceback.print_exc()
        try:
            if config.reload_if_changed():
                audit("setup reloaded (file changed)")
                gpu2.reset()
                llmstate.kick()
                HUB.publish({"t": "setup"})
        except Exception:
            traceback.print_exc()


def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024.0


class ApiError(Exception):
    def __init__(self, code, msg, why=None):
        super().__init__(msg)
        self.code = code
        self.msg = msg
        self.why = why   # 화면이 비교에 쓰는 언어와 무관한 표식(오류 글은 화면 언어로 바뀜)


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
        if isinstance(obj, dict) and isinstance(obj.get("error"), str):
            obj = dict(obj, error=i18n.tr(obj["error"]))     # 화면이 영어면 오류 글도 영어로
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

    def send_bytes(self, data, ctype, code=200, csp=CSP_APP, extra=None, cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.sec_headers(csp)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_file(self, path, ctype=None, download=False, csp=CSP_FILE, name=None, as_is=False, extra=None):
        st = os.stat(path)
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        if as_is:      # 미리 보기(/p/) — 종류를 바꾸지 않고 그대로
            pass
        elif ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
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
        if not as_is:
            self.send_header("X-Frame-Options", "SAMEORIGIN")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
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
            if self.relay_route():
                return
            self.route_get()
        except ApiError as e:
            self.send_json(dict({"error": e.msg}, **({"why": e.why} if e.why else {})), e.code)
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
        streamed = path.startswith("/api/upload") or path == "/api/files/put"
        done = False
        try:
            if self.relay_route():     # 개발 서버 중계(server/relay.py) — 본문은 중계가 읽는다
                return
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
            self.send_json(dict({"error": e.msg}, **({"why": e.why} if e.why else {})), e.code, close=not done)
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

    def do_OTHER(self):
        """PUT·DELETE·PATCH·OPTIONS — 개발 서버 중계에만 쓴다"""
        try:
            if not self.relay_route():
                self.send_json({"error": "지원하지 않는 방식입니다"}, 405, close=True)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.close_connection = True

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_OTHER

    # ------------------------------------------------------------ 개발 서버 중계
    RELAY_PATH = re.compile(r"^/l/([A-Za-z0-9_-]{20,})(/.*)?$")

    def relay_route(self):
        """이 요청이 중계 몫이면 처리하고 True.
        /l/<열쇠>/… 는 바로. 그 밖의 주소는 중계 페이지가 부른 것(같은 호스트 Referer 가 있음 — Bridge 화면은 Referer 를
        보내지 않는다)이거나 그 페이지의 웹소켓(중계 쿠키)일 때만."""
        u = urllib.parse.urlparse(self.path)
        m = self.RELAY_PATH.match(u.path)
        if m:
            key, rest = m.group(1), m.group(2)
            if rest is None:
                self.redirect("%s/l/%s/%s" % (self.base(), key, ("?" + u.query) if u.query else ""))
                return True
            return self.relay(key, rest + (("?" + u.query) if u.query else ""))
        ref = self.headers.get("Referer") or ""
        ws = (self.headers.get("Upgrade") or "").lower() == "websocket" and not u.path.startswith("/api/terms/")
        if not ref and not ws:
            return False
        if ref and urllib.parse.urlparse(ref).netloc != (self.headers.get("Host") or ""):
            return False
        key = relay.key_from_referer(ref) or self.cookie(relay.COOKIE)
        if not key or not relay.target(key):
            return False
        path = u.path[len(self.base()):] if self.base() and u.path.startswith(self.base() + "/") else u.path
        path += ("?" + u.query) if u.query else ""
        if self.command == "GET" and self.headers.get("Sec-Fetch-Mode") == "navigate":
            self.redirect("%s/l/%s%s" % (self.base(), key, path))   # 주소창이 /l/<열쇠>/ 아래에 머물게
            return True
        return self.relay(key, path)

    def relay(self, key, path):
        try:
            relay.proxy(self, key, path, self.base())
        except relay.Denied as e:
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(min(n, self.BODY_MAX))
            self.send_bytes(i18n.tr(str(e)).encode("utf-8"), "text/plain; charset=utf-8", 404, csp=None)
        return True

    def redirect(self, loc):
        self.send_response(302)
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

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
            if q.get("v") == "1" and self.authed():
                push.seen_visible()      # 화면을 보고 있는 탭이 있으면 앱 푸시를 보내지 않는다
            return self.send_json({"t": round(time.time(), 3)})
        if path == "/sw.js":      # 앱 푸시용 서비스 워커(범위 = Bridge 주소 전체)
            return self.static("sw.js")
        if path == "/api/push/pull":   # 서비스 워커가 깨어나 알림 내용을 가져감 — 구독 주소(추측 불가)가 열쇠
            return self.send_json({"items": push.pull(q.get("ep") or "")})
        if path == "/login":
            return self.magic_login(q.get("magic"))
        if path == "/api/me":
            return self.send_json({"authed": self.authed(), "has_password": auth.has_password(),
                                   "version": config.VERSION, "build": build_id()})

        if path.startswith("/p/"):   # HTML 미리 보기(server/preview.py) — 쿠키가 아니라 주소의 열쇠가 권한
            return self.preview_file(path[3:])

        if not self.authed():
            raise ApiError(401, "로그인이 필요합니다")

        if path == "/api/preview-token":
            root = self.project_root(q.get("project"), q.get("sid"))
            if q.get("project") == "fs" or "dir" in q:   # Mac 전체 뿌리에서는 그 파일의 폴더만 열쇠로
                try:
                    root = files.resolve(root, q.get("dir") or "")
                except files.PathError as e:
                    raise ApiError(400, str(e))
                if root == "/":
                    raise ApiError(400, "맨 위 폴더는 열 수 없습니다")
            return self.send_json({"token": preview.grant(root)})
        if path == "/api/usage/window":    # 지금 5시간 한도 창에서 많이 쓴 프로젝트·대화(server/window.py)
            return self.send_json(window.get())
        if path == "/api/push/key":
            return self.send_json({"key": push.public_key(), "subs": push.public_list()})
        if path == "/api/relay/ports":     # 이 Mac에서 듣고 있는 포트(개발 서버 후보)
            items = relay.listening(exclude={config.PORT})
            if config.USAGE_KNOWN_ONLY:   # 시연·공유 화면: Bridge 프로젝트 폴더에서 띄운 서버만
                roots = [os.path.realpath(p["path"]).rstrip(os.sep) + os.sep for p in store.projects()]
                items = [x for x in items if x.get("cwd") and any((os.path.realpath(x["cwd"]) + os.sep).startswith(r) for r in roots)]
            return self.send_json({"items": items, "self": config.PORT})
        if path == "/api/relay-token":
            try:
                port = int(q.get("port") or 0)
                if port == config.PORT:
                    raise relay.Denied("Bridge 자신은 중계하지 않습니다")
                key = relay.grant(port)
            except (ValueError, relay.Denied) as e:
                raise ApiError(400, str(e))
            audit("relay grant port=%d ip=%s" % (port, self.client_ip()))
            return self.send_json({"token": key, "url": "%s/l/%s/" % (self.base(), key), "ttl": relay.TTL})
        if path == "/api/filelinks":
            root = self.project_root(q.get("project"), q.get("sid"))
            try:
                p = files.resolve(root, q.get("path", ""))
            except files.PathError as e:
                raise ApiError(400, str(e))
            return self.send_json({"items": preview.file_links(p)})
        if path == "/api/files/zip":
            return self.zip_dir(q)
        if path == "/api/state":
            return self.send_json(self.state_payload())
        if path == "/api/sched":   # 예약 지시(한도 초기화 뒤·정한 시각에 세션에 보낼 메시지 — server/sched.py)
            return self.send_json({"items": sched.view(q.get("all") == "1"), "reset": sched.reset_target(),
                                   "resume_text": sched.resume_text(), "keep": sched.KEEP_DONE})
        if path == "/api/fatigue":  # 작업자 피로도(server/fatigue.py) — 아래 줄 에너지 막대·별칭 색, 모델은 부르지 않음
            return self.send_json(fatigue.view())
        if path == "/api/archive":
            return self.send_json(archive.listing())
        if path == "/api/digest":   # 오늘의 진행 현황(server/digest.py) — 만들어 둔 것 + 새 내용 표시, 모델은 부르지 않음
            return self.send_json(digest.view(q.get("range") or "today"))
        if path == "/api/persona":  # 업무 페르소나(server/persona.py) — 수치 통계 + 만들어 둔 모델, 모델은 부르지 않음
            return self.send_json(i18n.deep(persona.view(), {"label", "left", "right", "name", "entry", "kind_ko", "error", "api_off"}))
        if path == "/api/mcp":      # MCP 서버 관리(server/mcpman.py) — Claude Code 설정 읽기(값은 가림) + 지난 연결 시험 결과
            return self.send_json(mcpman.listing())
        if path == "/api/events":
            return self.sse(q.get("cid") or "", q.get("since"))
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/history$", path)
        if m:
            return self.history(m.group(1), q.get("before"))
        m = re.match(r"^/api/projects/(p[0-9a-f]+)/importable$", path)
        if m:
            return self.importable(m.group(1), q.get("all") == "1")
        m = re.match(r"^/api/projects/(p[0-9a-f]+)/info$", path)
        if m:   # 프로젝트 창: 할 일·기획 문서·메모·만든 문서·주소(server/projinfo.py)
            r = projinfo.info(m.group(1), self.base())
            if not r:
                raise ApiError(404, "프로젝트가 없습니다")
            return self.send_json(r)
        m = re.match(r"^/api/projects/(p[0-9a-f]+)/usage$", path)
        if m:   # 프로젝트 토큰 사용량(대화 기록에서 셈, 두 번째부터는 늘어난 부분만 읽음)
            u = usage.project_usage(m.group(1))
            if not u:
                raise ApiError(404, "프로젝트가 없습니다")
            return self.send_json(u)
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/checkpoints$", path)
        if m:
            return self.send_json({"items": checkpoint.items(m.group(1))})
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/checkpoints/([0-9a-f]{12})$", path)    # 되돌리면 바뀔 것 미리 보기
        if m:
            try:
                return self.send_json(checkpoint.preview(m.group(1), m.group(2)))
            except checkpoint.Fail as e:
                raise ApiError(409, str(e))
        m = re.match(r"^/api/sessions/([0-9a-f-]{36})/img/([0-9a-f]{24})$", path)
        if m:   # 기록 속 그림(기록 응답에는 열쇠만 — 내용 지문이라 바뀌지 않으므로 브라우저가 오래 캐시)
            s = store.session(m.group(1))
            hit = s and transcript.image(m.group(1), m.group(2), s.get("cwd"))
            if not hit:
                raise ApiError(404, "그림이 없습니다")
            mt = hit[0] if hit[0] in IMG_TYPES else "application/octet-stream"
            return self.send_bytes(hit[1], mt, csp=CSP_FILE, cache="private, max-age=31536000, immutable")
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
            u["ctx_window"] = (runner.public_session(s["id"]) or {}).get("ctx_window") or runner.CTX_WIN.get(u["model"]) or 0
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
                if q.get("op") == "stat":   # 미리 보기 자동 새로 고침 — 이 파일과 그 폴더 아래에서 가장 최근에 바뀐 시각
                    p = files.resolve(root, q.get("path", ""))
                    if not os.path.isfile(p):
                        raise ApiError(404, "파일이 없습니다")
                    return self.send_json({"mtime": os.stat(p).st_mtime, "tree": preview.latest_mtime(p)})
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
        if path == "/api/setup":       # 환경 설정(쓸 모델·보조 모델·GPU) — 열쇠 값은 나가지 않는다
            return self.send_json(i18n.deep(envsetup.view(), {"why"}))
        if path == "/api/gpu2/log":
            try:
                txt = gpu2.log(q.get("ref", ""), int(q.get("n") or 200))
            except Exception as e:
                txt = i18n.tr("기록을 가져오지 못했습니다: %s" % e)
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
        if path == "/api/plans" or path.startswith("/api/plans/"):   # 기획서(HTML) 목록·검토 결과(server/planreview.py) — 모델은 부르지 않음
            try:
                return self.send_json(planreview.get(path, q))
            except planreview.Err as e:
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
            ws = store.session(sid) if sid else None
            if ws:
                ws["seen"] = time.time()            # 자동 보관(server/tidy.py)이 보는 「마지막으로 연 때」
                store.save()
            if ws and ws.get("unread"):
                store.update_session(sid, unread=False)
                runner.get_run(sid).publish_sess()
            return self.send_json({"ok": True, "seq": HUB.seq})
        if path == "/api/activity":     # 사용자가 화면을 만졌다(키보드·마우스·터치 — 시각만) → 피로도
            fatigue.mark(self.body().get("ago"))
            return self.send_json(fatigue.view())
        if path == "/api/usage/rate/refresh":   # Claude 한도를 지금 확인(Haiku 에 한 단어 — runner.probe_rate)
            ok, why = runner.probe_rate()
            if not ok:
                raise ApiError(502, why)
            return self.send_json({"ok": True, "rate": RATE})
        if path == "/api/setup":
            b = self.body()
            try:
                changed = envsetup.save(b.get("values") if isinstance(b.get("values"), dict) else None,
                                        b.get("secrets") if isinstance(b.get("secrets"), dict) else None)
            except envsetup.Bad as e:
                raise ApiError(400, str(e))
            audit("setup %s ip=%s" % (",".join(changed) or "-", self.client_ip()))      # 무엇을 바꿨는지만(값은 남기지 않는다)
            gpu2.reset()
            HUB.publish({"t": "setup"})                                                # 열려 있는 화면이 상태를 다시 읽는다
            return self.send_json(i18n.deep(envsetup.view(), {"why"}))
        if path == "/api/setup/check":
            try:
                return self.send_json(i18n.deep(envsetup.check(str(self.body().get("what") or "")), {"msg"}))
            except envsetup.Bad as e:
                raise ApiError(400, str(e))
        if path == "/api/settings":
            b = self.body()
            if "lang" in b and b["lang"] not in ("ko", "en"):
                b.pop("lang")
            if "auto_archive_days" in b:
                try:
                    b["auto_archive_days"] = max(0, min(365, float(b["auto_archive_days"] or 0)))
                except (TypeError, ValueError):
                    b.pop("auto_archive_days")
            if "llm_routes" in b:
                b["llm_routes"] = llmroute.clean(b["llm_routes"])
            if "plan_personas" in b:
                b["plan_personas"] = planreview.clean_personas(b["plan_personas"])
            if "project_view" in b and b["project_view"] not in ("all", "group"):
                b.pop("project_view")
            if "instance_name" in b:
                b["instance_name"] = re.sub(r"\s+", " ", str(b["instance_name"] or "")).strip()[:40]
            if "project_groups" in b:   # [{id, name, collapsed}] — 순서가 화면 순서
                gs, seen = [], set()
                for g in b["project_groups"] if isinstance(b["project_groups"], list) else []:
                    if not isinstance(g, dict):
                        continue
                    gid, name = str(g.get("id") or "")[:40], str(g.get("name") or "").strip()[:60]
                    if gid and name and gid not in seen:
                        seen.add(gid)
                        gs.append({"id": gid, "name": name, "collapsed": bool(g.get("collapsed"))})
                b["project_groups"] = gs[:100]
            res = {"settings": store.update_settings(**b)}
            if {"project_groups", "project_view", "instance_name"} & set(b):
                HUB.publish({"t": "state"})   # 다른 창(휴대폰 등)도 그룹·별칭을 바로 따라오게
            if "llm_routes" in b:
                res["llm_routes"] = llmroute.view()
                HUB.publish({"t": "llm", "llm": llmstate.status(), "routes": res["llm_routes"]})
            return self.send_json(res)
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
                kw = {k: b.get(k) for k in ("name", "color", "collapsed", "defaults", "note", "path", "archived")}
                kw.update(projinfo.clean_fields(b))   # 그룹·할 일·추가 개발 예정·기획 문서·고정 주소(12-23)
                store.update_project(pid, **kw)
                if "archived" in b:
                    audit("project %s %s" % ("archive" if b["archived"] else "unarchive", pid))
            HUB.publish({"t": "state"})
            return self.send_json({"ok": True})
        if path.startswith("/api/mcp/"):   # MCP 서버 관리 — save · remove · probe · probe-all · apply
            b = self.body()
            fn = {"/api/mcp/save": mcpman.save, "/api/mcp/remove": mcpman.remove, "/api/mcp/probe": mcpman.probe,
                  "/api/mcp/probe-all": lambda b: mcpman.probe_all(bool(b.get("only_http"))),
                  "/api/mcp/apply": lambda b: mcpman.apply_sessions()}.get(path)
            if not fn:
                raise ApiError(404, "없는 경로입니다")
            try:
                r = fn(b)
            except mcpman.Err as e:
                raise ApiError(e.code, e.msg)
            if path in ("/api/mcp/save", "/api/mcp/remove", "/api/mcp/probe-all", "/api/mcp/apply"):
                HUB.publish({"t": "mcp"})
            return self.send_json(r)
        if path == "/api/persona":  # 업무 페르소나 분석 — Qwen4만(새로 늘어난 글만 읽음, fresh면 처음부터)
            run, started = persona.start(bool(self.body().get("fresh")))
            return self.send_json({"running": run, "started": started})
        if path == "/api/digest":   # 오늘의 진행 현황 새로 고침 — engine: auto(Qwen4 → 안 되면 Claude) · qwen · claude
            b = self.body()
            run, started = digest.start(b.get("range") or "today", b.get("engine") or "auto", b.get("sid"), bool(b.get("fresh")))
            return self.send_json({"running": run, "started": started})
        if path.startswith("/api/tasks/"):   # 업무 지도
            try:
                return self.send_json(taskapi.post(path, self.body()))
            except taskapi.Err as e:
                raise ApiError(e.code, e.msg)
        if path.startswith("/api/plans/"):   # 기획서 페르소나 검토 시작·지우기
            try:
                return self.send_json(planreview.post(path, self.body()))
            except planreview.Err as e:
                raise ApiError(e.code, e.msg)
        if path == "/api/qsum":    # 긴 질의를 줄인 글(server/qsum.py, 로컬 모델)
            text = (self.body().get("text") or "").strip()
            if not text:
                raise ApiError(400, "글이 없습니다")
            hit = qsum.cached(text)
            if hit or self.body().get("cached_only"):
                return self.send_json({"summary": hit})
            try:
                return self.send_json({"summary": qsum.summarize(text)})
            except Exception as e:
                raise ApiError(503, "요약을 만들지 못했습니다(로컬 모델): %s" % e)
        if path == "/api/push/subscribe":
            b = self.body()
            try:
                sid = push.subscribe(b.get("sub"), b.get("label") or "")
            except ValueError as e:
                raise ApiError(400, str(e))
            audit("push subscribe %s ip=%s" % (sid, self.client_ip()))
            return self.send_json({"ok": True, "id": sid})
        if path == "/api/push/unsubscribe":
            b = self.body()
            push.unsubscribe(b.get("endpoint"), b.get("id"))
            return self.send_json({"ok": True})
        if path == "/api/push/test":
            n = push.notify(i18n.tr("Bridge 시험 알림"), i18n.tr("이 기기에서 알림이 보이면 설정이 끝난 것입니다"), url="#/", tag="test", force=True)
            return self.send_json({"ok": True, "sent": n})
        if path == "/api/files/put":
            return self.put_file()
        if path == "/api/filelinks":
            b = self.body()
            root = self.project_root(b.get("project"), b.get("sid"))
            try:
                p = files.resolve(root, b.get("path", ""))
                tok, exp = preview.grant_file(p, b.get("ttl") or "1d")
            except (files.PathError, preview.Denied) as e:
                raise ApiError(400, str(e))
            audit("filelink %s ttl=%s ip=%s" % (p, b.get("ttl"), self.client_ip()))
            return self.send_json({"token": tok, "exp": exp,
                                   "url": "%s/p/%s/%s" % (self.base(), tok, urllib.parse.quote(os.path.basename(p)))})
        if path == "/api/filelinks/revoke":
            return self.send_json({"ok": preview.revoke_file(self.body().get("token") or "")})
        if path == "/api/sched":   # 예약 만들기: {sid, text, when: reset|at, at}
            b = self.body()
            try:
                x = sched.add(str(b.get("sid") or ""), str(b.get("text") or ""), str(b.get("when") or "reset"), b.get("at"),
                              pick=b.get("pick") if isinstance(b.get("pick"), bool) else None)
            except ValueError as e:
                raise ApiError(400, str(e))
            audit("sched add %s %s %s ip=%s" % (x["id"], x["sid"], x["when"], self.client_ip()))
            return self.send_json({"ok": True, "item": x})
        if path == "/api/sched/clear":
            sched.clear_done()
            return self.send_json({"ok": True})
        m = re.match(r"^/api/sched/([0-9a-f]{12})/(update|cancel|fire)$", path)
        if m:
            iid, act = m.groups()
            b = self.body()
            try:
                if act == "cancel":
                    if not sched.cancel(iid):
                        raise ApiError(409, "이미 끝났거나 없는 예약입니다")
                elif act == "fire":
                    sched.fire_now(iid)
                else:
                    sched.update(iid, text=b.get("text") if "text" in b else None, when=b.get("when"), at=b.get("at"),
                                 pick=b.get("pick") if isinstance(b.get("pick"), bool) else None)
            except ValueError as e:
                raise ApiError(409, str(e))
            audit("sched %s %s ip=%s" % (act, iid, self.client_ip()))
            return self.send_json({"ok": True, "items": sched.view()})
        if path == "/api/sessions":
            return self.create_session(self.body())
        if path == "/api/sessions/import":
            return self.import_session(self.body())
        if path == "/api/upload/part":
            return self.upload_part()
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
        html = i18n.page(html)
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

    def preview_file(self, rest):
        tok, _, rel = urllib.parse.urlparse(rest).path.partition("/")
        try:
            p = preview.resolve(tok, urllib.parse.unquote(rel))
        except preview.Denied as e:
            return self.send_bytes(i18n.tr(str(e)).encode("utf-8"), "text/plain; charset=utf-8", 404, csp=preview.CSP)
        ct = preview.ctype(p)
        if urllib.parse.urlparse(self.path).query == "dl=1":
            return self.send_file(p, download=True)
        cors = {"Access-Control-Allow-Origin": "*"}     # 이름 없는 출처(sandbox)에서 모듈·fetch 로 같은 폴더 파일을 읽게
        if ct.startswith("text/html"):
            locate = "rv=1" in urllib.parse.urlparse(self.path).query.split("&")   # 기획서 읽기 화면 — 글자리 찾기를 끼운다
            return self.send_bytes(preview.html_bytes(p, locate), ct, csp=preview.CSP, extra=cors)
        return self.send_file(p, ctype=ct, csp=preview.CSP, as_is=True, extra=cors)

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
        self.send_bytes(i18n.tr("링크가 만료되었거나 이미 쓰였습니다. <a href='%s/'>처음으로</a>" % self.base()).encode("utf-8"),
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
            "llm": llmstate.status(),       # 로컬 모델들이 지금 살아 있나(server/llmstate.py)
            "llm_routes": llmroute.view(),  # 기능마다 어느 모델로 뒷일을 하나(server/llmroute.py)
            "codex": codexuse.summary(),
            "sched": sched.view(),          # 예약 지시(server/sched.py)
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
            "gpu": {"on": config.GPU_MODE != "off", "name": config.GPU_NAME, "mode": config.GPU_MODE},
            "models": engines.claude_models(runner.MODELS),
            "helper": engines.helper(),
            "engines": i18n.deep(engines.catalog(), {"why"}),
            # 모델마다의 맥락 한도: CLI 가 알려 준 값 < 관문이 알려 준 값 < 설정(BRIDGE_QWEN_CTX)
            "ctx_windows": {**runner.CTX_WIN, **{m: qwenuse.ctx_window(m) for m, _l in config.QWEN_MODELS if qwenuse.ctx_window(m)},
                            **config.QWEN_CTX},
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
        if pid == "fs":     # 프로젝트 밖 파일 — Mac 전체(로그인한 사람은 터미널도 여는 같은 권한)
            return "/"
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
            if ex.get("archived"):          # 보관된 프로젝트의 폴더를 다시 추가 = 꺼내기
                ex = store.update_project(ex["id"], archived=False)
                HUB.publish({"t": "state"})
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
        if not engines.known(backend):
            backend = "claude"
        # 기본값에서 물려받은 모델이 이 엔진의 것이 아니면 비운다(= 그 엔진의 기본 모델)
        s = store.add_session(sid, pid, backend, model=engines.clean_model(backend, model or ""), mode=mode,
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
        s = store.add_session(sid, pid, b.get("backend") if engines.known(b.get("backend")) else "claude", model="", mode=st.get("default_mode") or "bypassPermissions",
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
        h["cps"] = checkpoint.items(sid)      # 되돌릴 지점(server/checkpoint.py)
        h["session"] = runner.public_session(sid)
        h["elsewhere"] = bool((not r or not r.alive()) and h.get("mtime") and time.time() - h["mtime"] < 120
                               and not (store.session(sid) or {}).get("rewound"))      # 방금 되돌리느라 Bridge 가 멈춘 것
        return self.send_json(h)

    def session_action(self, sid, act):
        s = store.session(sid)
        if not s:
            raise ApiError(404, "세션이 없습니다")
        r = runner.get_run(sid)
        b = self.body(limit=2 * 1024 * 1024)
        if act == "update":
            upd = {}
            if b.get("title_auto"):          # 제목을 다시 자동으로 — 지금 한 번 짓고(뒤에서), 그 뒤로는 자동 갱신이 켜져 있을 때 정리가 맡는다
                ok, why, _ = llmroute.available("titles")
                if not ok:
                    raise ApiError(503, why)
                upd["title_by"], upd["title_at"] = "auto", None
            elif "title" in b:
                upd["title"] = str(b["title"])[:120]
                upd["title_by"], upd["title_at"] = ("user", s.get("title_at")) if upd["title"].strip() else ("auto", None)
            if "pinned" in b:
                upd["pinned"] = bool(b["pinned"])
            if "note" in b:
                upd["note"] = str(b["note"] or "")[:20000]
            if "archived" in b and bool(b["archived"]) != bool(s.get("archived")):
                # 보관 = 대화 기록을 SSD 보관 폴더로 옮김(server/archive.py), 꺼내기 = 원래 자리로
                try:
                    if b["archived"] and b.get("light"):      # 목록만 보관 영역으로(기록 파일은 그대로)
                        if r.state in ("busy", "starting"):
                            raise archive.ArchiveError("작업 중인 세션은 보관할 수 없습니다")
                        upd["archived"], upd["auto_archived"] = True, None
                    elif b["archived"]:
                        archive.archive(sid)
                        audit("session archive %s → %s" % (sid, (store.session(sid).get("archive") or {}).get("path", "(목록만)")))
                    else:
                        archive.restore(sid)
                        upd["auto_archived"], upd["seen"] = None, time.time()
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
                            r.relaunch, r.relaunch_why = True, ""
                except Exception:
                    pass
            again = ""                # 띄울 때만 들어가는 값이 바뀜 → 쉬고 있으면 바로, 돌고 있으면 턴이 끝난 뒤 내리고 다음 메시지에서 다시 띄움
            if "backend" in b and engines.known(b["backend"]) and not s.get("started") and b["backend"] != (s.get("backend") or "claude"):
                upd["backend"] = b["backend"]
                upd["model"] = ""     # 모델 목록이 엔진마다 다르다 — 같은 요청에 model 이 있으면 아래에서 다시 정한다
            be = upd.get("backend") or s.get("backend") or "claude"
            if "model" in b:
                new = engines.clean_model(be, b["model"] or "")
                if new != (s.get("model") or "") or "backend" in upd:
                    upd["model"] = new
                    if engines.kind(be) == "gateway":      # 관문 모델은 환경 변수로 넘긴다
                        again = "모델 바꿈 — 다음 메시지에서 다시 시작"
                    else:
                        try:
                            r.set_model(new)
                        except Exception:
                            pass
            if "effort" in b and (b["effort"] or "") != (s.get("effort") or ""):
                upd["effort"] = b["effort"] or ""
                again = "생각 세기 바꿈 — 다음 메시지에서 다시 시작"
            if again and r.alive():
                if r.state == "idle" and not r.unechoed:
                    r.stop(again)
                else:
                    r.relaunch, r.relaunch_why = True, again
            store.update_session(sid, **upd)
            r.publish_sess()
            if b.get("title_auto"):
                tidy.retitle_now(sid)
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
                raise ApiError(502, "로컬 모델 호출 실패: %s" % e)
            audit("kofix %s found=%s left=%s ip=%s" % (sid, res.get("found"), res.get("left"), self.client_ip()))
            return self.send_json(res)
        if act == "decide":    # 결정 도우미: 마지막 답 → 정할 것을 객관식으로(server/decide.py, 보조 모델). 대화에는 아무것도 넣지 않는다
            if runner.activity_of(sid) == "busy":
                raise ApiError(409, "턴이 도는 중입니다 — 답이 끝난 뒤에 쓸 수 있습니다")
            try:
                return self.send_json(decide.make(sid, s.get("cwd"), fresh=bool(self.body().get("fresh"))))
            except decide.NoAnswer as e:
                raise ApiError(404, str(e))
            except config.HelperOff as e:
                raise ApiError(503, str(e), why="helper_off")
            except Exception as e:
                raise ApiError(503, "결정 항목을 만들지 못했습니다(자동 정리 모델): %s" % e)
        if act == "decide-persona":   # 결정 도우미의 질문마다 「내 페르소나라면」 고를 것·직접 쓸 답(server/decide.py, Qwen 전용)
            try:
                return self.send_json(decide.persona_pick(sid, s.get("cwd"), fresh=bool(self.body().get("fresh"))))
            except decide.NoPersona as e:
                raise ApiError(409, str(e), why="no_persona")
            except decide.NoAnswer as e:
                raise ApiError(404, str(e))
            except decide.QwenOff as e:
                raise ApiError(503, str(e), why="qwen_off")
            except Exception as e:
                raise ApiError(503, "페르소나 예측을 만들지 못했습니다(Qwen): %s" % e)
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
            autopick.disarm(sid, "직접 메시지를 보내 자동 선택을 껐습니다")
            refs = deliver(sid, text, lambda t: self.build_content(sid, t, atts))
            audit("send %s chars=%d atts=%d refs=%d ip=%s" % (sid, len(text), len(atts), len(refs), self.client_ip()))
            return self.send_json({"ok": True, "refs": refs})
        if act in ("interrupt", "stop", "kill"):
            autopick.disarm(sid, "직접 멈춰 자동 선택을 껐습니다")
        if act == "autopick-off":
            autopick.disarm(sid, "직접 껐습니다")
            return self.send_json({"ok": True})
        if act == "checkpoint":        # 지금을 되돌릴 지점으로 저장(커밋 + 대화 위치)
            if r.pending or runner.activity_of(sid) == "busy":
                raise ApiError(409, "턴이 도는 중입니다 — 끝난 뒤에 저장하세요")
            try:
                x = checkpoint.create(sid, "manual", note=str(b.get("note") or "")[:200])
            except checkpoint.Fail as e:
                raise ApiError(409, str(e))
            audit("checkpoint %s %s commit=%s ip=%s" % (sid, x["id"], x["code"]["commit"][:9], self.client_ip()))
            return self.send_json({"ok": True, "item": x})
        if act == "rewind":            # {cp, what: both|chat|code, force}
            autopick.disarm(sid, "앞 지점으로 되돌려 자동 선택을 껐습니다")
            for x in sched.pending_for(sid):
                if x.get("auto"):
                    sched.cancel(x["id"])
            try:
                res = checkpoint.rewind(sid, str(b.get("cp") or ""), str(b.get("what") or "both"), bool(b.get("force")))
            except checkpoint.Fail as e:
                raise ApiError(409, str(e))
            audit("rewind %s cp=%s what=%s undo=%s code=%s ip=%s" % (sid, b.get("cp"), b.get("what"), res["undo"], res["code"], self.client_ip()))
            return self.send_json(dict(res, ok=True))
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
            sched.drop_session(sid)
            checkpoint.drop(sid)
            HUB.publish({"t": "state"})
            audit("session delete %s (대화 기록은 남김)" % sid)
            return self.send_json({"ok": True})
        if act == "handoff":
            return self.handoff(s, r, b)
        raise ApiError(404, "없는 동작입니다")

    def handoff(self, s, r, b):
        if r.state == "busy" and not b.get("force"):
            raise ApiError(409, "작업 중입니다. 끝나거나 중단한 뒤에 넘기세요")
        if transcript.rewind_args(s["id"], s.get("cwd")):       # 데스크톱 앱은 되돌린 지점을 모른다 — 되돌리기 전 대화로 열린다
            raise ApiError(409, "앞 지점으로 되돌린 대화입니다. 여기서 메시지를 하나 보낸 뒤에 넘기세요")
        if not engines.is_claude(s):
            raise ApiError(400, "Claude 세션만 데스크톱 앱으로 넘길 수 있습니다(터미널 명령을 쓰세요)")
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
    # 큰 파일은 화면이 조각으로 나눠 보낸다(util.js sendFile) — Cloudflare가 요청 하나를 100MB에서 끊는다(413).
    # 조각은 DATA/parts/<id> 에 이어 붙이고, 마지막에 본문 없이 up=<id>&size=<전체> 로 본래 주소(/api/upload · /api/files/put)를 부른다.
    PART_KEEP = 6 * 3600        # 끊긴 채 남은 조각을 지울 때까지(초)

    @staticmethod
    def part_path(up):
        if not re.match(r"^[0-9a-f]{32}$", up or ""):
            raise ApiError(400, "올리기 id가 이상합니다")
        return os.path.join(config.DATA, "parts", up)

    def upload_part(self):
        """조각 하나를 off 자리부터 쓴다. 끊겨서 다시 보낸 조각이면 그 자리까지 잘라 내고 다시 쓴다."""
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        p = self.part_path(q.get("up"))
        n = int(self.headers.get("Content-Length") or 0)
        off = int(q.get("off") or 0)
        if n <= 0 or off < 0:
            raise ApiError(411, "본문 길이가 필요합니다")
        if off + n > config.UPLOAD_MAX:
            raise ApiError(413, "파일이 너무 큽니다(최대 %s)" % human(config.UPLOAD_MAX))
        d = os.path.dirname(p)
        os.makedirs(d, exist_ok=True)
        if off == 0:
            for x in os.scandir(d):
                try:
                    if time.time() - x.stat().st_mtime > self.PART_KEEP:
                        os.remove(x.path)
                except OSError:
                    pass
        elif not os.path.exists(p) or os.path.getsize(p) < off:
            raise ApiError(400, "올리기가 중간에 끊겼습니다")
        left = n
        with open(p, "r+b" if off else "wb") as f:
            f.truncate(off)
            f.seek(off)
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left > 0:
            raise ApiError(400, "올리기가 중간에 끊겼습니다")
        return self.send_json({"ok": True, "size": off + n})

    def upload_src(self, q):
        """올린 내용을 읽을 곳 → (파일 객체, 길이, 조각 파일 경로 또는 None)"""
        if not q.get("up"):
            return self.rfile, int(self.headers.get("Content-Length") or 0), None
        p = self.part_path(q["up"])
        if not os.path.isfile(p) or os.path.getsize(p) != int(q.get("size") or -1):
            raise ApiError(400, "올리기가 중간에 끊겼습니다")
        return open(p, "rb"), os.path.getsize(p), p

    def upload(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        sid = q.get("sid") or ""
        if not UUID_RE.match(sid):
            raise ApiError(400, "세션 id가 이상합니다")
        src, n, part = self.upload_src(q)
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
                chunk = src.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left > 0:
            os.remove(dest + ".part")
            raise ApiError(400, "올리기가 중간에 끊겼습니다")
        os.replace(dest + ".part", dest)
        if part:
            src.close()
            os.remove(part)
        mime = self.headers.get("X-Mime") or mimetypes.guess_type(dest)[0] or "application/octet-stream"
        ext = os.path.splitext(dest)[1].lower()
        kind = "image" if ext in IMG_INLINE or ext in IMG_CONVERT or ext == ".svg" else \
            "pdf" if ext == ".pdf" else "file"
        audit("upload %s %s %d" % (sid, os.path.basename(dest), n))
        return self.send_json({"name": name, "file": os.path.basename(dest), "path": dest, "size": n, "mime": mime,
                               "kind": kind, "url": "/api/uploads/%s/%s" % (sid, urllib.parse.quote(os.path.basename(dest)))})

    # ------------------------------------------------------------ 파일 탭: 폴더 내려받기 · 올리기
    ZIP_MAX_FILES = 50000
    ZIP_MAX_BYTES = 4 * 1024 ** 3

    def zip_dir(self, q):
        """폴더를 zip 으로 — 기본은 .git·node_modules·가상 환경 등(files.SKIP_DIRS)을 뺀다(all=1 이면 모두)"""
        import zipfile
        root = self.project_root(q.get("project"), q.get("sid"))
        try:
            d = files.resolve(root, q.get("path", ""))
        except files.PathError as e:
            raise ApiError(400, str(e))
        if not os.path.isdir(d):
            raise ApiError(404, "폴더가 없습니다")
        if d == "/":
            raise ApiError(400, "맨 위 폴더는 묶을 수 없습니다")
        skip = set() if q.get("all") == "1" else files.SKIP_DIRS
        todo, total = [], 0
        for dp, dn, fn in os.walk(d):
            dn[:] = sorted(x for x in dn if x not in skip and not os.path.islink(os.path.join(dp, x)))
            for f in sorted(fn):
                if f == ".DS_Store":
                    continue
                fp = os.path.join(dp, f)
                try:
                    st = os.lstat(fp)
                except OSError:
                    continue
                if not os.path.isfile(fp) or os.path.islink(fp):
                    continue
                todo.append(fp)
                total += st.st_size
                if len(todo) > self.ZIP_MAX_FILES or total > self.ZIP_MAX_BYTES:
                    raise ApiError(413, "너무 큽니다(파일 %d개·%s 넘음) — 더 작은 폴더를 고르세요" % (
                        self.ZIP_MAX_FILES, human(self.ZIP_MAX_BYTES)))
        name = os.path.basename(d.rstrip("/")) or "folder"
        tmpdir = os.path.join(config.DATA, "tmp")
        os.makedirs(tmpdir, exist_ok=True)
        out = os.path.join(tmpdir, "zip-%s.zip" % secrets.token_hex(6))
        try:
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=5, allowZip64=True) as z:
                for fp in todo:
                    arc = os.path.join(name, os.path.relpath(fp, d))
                    try:
                        ext = os.path.splitext(fp)[1].lower()
                        packed = ext in (".zip", ".gz", ".tgz", ".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".mp3",
                                         ".glb", ".7z", ".xz", ".bz2", ".woff2", ".pdf")
                        z.write(fp, arc, compress_type=zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED)
                    except OSError:
                        continue
            audit("zip %s files=%d ip=%s" % (d, len(todo), self.client_ip()))
            self.send_file(out, ctype="application/zip", download=True, name=name + ".zip")
        finally:
            try:
                os.remove(out)
            except OSError:
                pass

    def put_file(self):
        """파일 탭에 끌어 놓은 파일 하나 — 본문을 흘려 받아 그 폴더(name 에 하위 폴더 포함 가능)에 쓴다.
        이미 있으면 409(overwrite=1 이면 덮어씀)."""
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        src, n, part = self.upload_src(q)
        if n < 0:
            raise ApiError(411, "본문 길이가 필요합니다")
        if n > config.UPLOAD_MAX:
            raise ApiError(413, "파일이 너무 큽니다(최대 %s)" % human(config.UPLOAD_MAX))
        root = self.project_root(q.get("project"), q.get("sid"))
        parts = [x for x in (q.get("name") or "").replace("\\", "/").split("/") if x not in ("", ".")]
        if not parts or any(x == ".." or "\0" in x for x in parts):
            raise ApiError(400, "파일 이름이 이상합니다")
        rel = "/".join([x for x in (q.get("path") or "").split("/") if x] + parts)
        try:
            dest = files.resolve(root, rel)
            files.resolve(root, os.path.dirname(rel))
        except files.PathError as e:
            raise ApiError(400, str(e))
        if os.path.isdir(dest):
            raise ApiError(409, "같은 이름의 폴더가 있습니다")
        if os.path.exists(dest) and q.get("overwrite") != "1":
            raise ApiError(409, "이미 있습니다", "exists")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".bridge-part"
        left = n
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = src.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left > 0:
                raise ApiError(400, "올리기가 중간에 끊겼습니다")
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        if part:
            src.close()
            os.remove(part)
        audit("put %s %d ip=%s" % (dest, n, self.client_ip()))
        return self.send_json({"ok": True, "path": os.path.relpath(dest, os.path.realpath(root)), "size": n})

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


def deliver(sid, text, build=None):
    """세션에 메시지 하나를 보낸다 — 화면의 「보내기」와 예약 지시(server/sched.py)가 함께 쓴다.
    보관된 대화는 꺼내고, @세션 참조를 펼치고, 검토만 꼬리표·심층/울트라를 붙여 보낸다. build(글) → 내용 블록(첨부 포함). → 참조 목록"""
    s = store.session(sid)
    if not s:
        raise ApiError(404, "세션이 없습니다")
    r = runner.get_run(sid)
    if s.get("archive"):            # 보관된 세션에 이어 쓰기 — 먼저 원래 자리로 꺼낸다
        try:
            archive.restore(sid)
            audit("session restore %s (보내기)" % sid)
        except archive.ArchiveError as e:
            raise ApiError(409, "보관 폴더에서 꺼내지 못했습니다 — " + str(e))
        s = store.session(sid)
        r.publish_sess()
    elif s.get("archived"):         # 목록만 보관된 대화에 이어 쓰기 — 다시 활성 목록으로
        store.update_session(sid, archived=False, auto_archived=None)
    if s.get("project") and (store.project(s["project"]) or {}).get("archived"):   # 보관된 프로젝트의 대화에 이어 쓰면 프로젝트도 꺼낸다
        store.update_project(s["project"], archived=False)
        HUB.publish({"t": "state"})
    refs_block, refs = ("", []) if text.lstrip().startswith("/") else sessref.expand(text, sid)   # @세션(…) → 참고 자료
    content = build(text + refs_block) if build else [{"type": "text", "text": text + refs_block}]
    if not s.get("title"):
        store.update_session(sid, title=(text.splitlines()[0] if text else "첨부 파일")[:80], title_by="auto")
    store.update_session(sid, updated=time.time(), handoff=None)
    lv = deep.level(s)
    tag = ""
    if not text.lstrip().startswith("/"):
        if s.get("mode") == runner.READONLY:
            # 「검토만」: 메시지마다 짧게 다시 알린다(Qwen이 덧붙인 시스템 지시를 놓칠 때가 있음). 화면은 꼬리표를 떼고 딱지로 보인다
            tag = runner.READONLY_TAG
        elif s.get("ro_lifted"):
            tag = runner.READONLY_OFF_TAG
            store.update_session(sid, ro_lifted=False)
        tag = checkpoint.tag(sid) + tag          # 앞 지점으로 되돌린 뒤 첫 메시지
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
    return refs


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # 기본 5 — 화면을 열 때 자산 요청 10여 개가 Cloudflare→nginx→Docker를 거쳐 한꺼번에 오면 넘쳐 연결 거부(502)가 났다(12-07)
    request_queue_size = 128


def rate_warm():
    """서버가 뜰 때 Claude 한도 값이 없거나 초기화 시각이 지났으면 한 번 확인한다 — 한도는 Claude 가 응답할 때만 알 수 있어,
    Bridge 에서 Claude 세션을 아직 안 돌린 Mac(데스크톱 앱·터미널에서만 쓴 경우)은 아래 칸이 비어 있다.
    Claude 엔진이 켜져 있고 로그인돼 있을 때만, Haiku 에 한 단어를 보낸다. BRIDGE_RATE_PROBE=off 로 끈다."""
    if config.CLAUDE_OFF or os.environ.get("BRIDGE_RATE_PROBE", "").lower() in ("off", "0", "no", "false"):
        return
    time.sleep(8)                       # 로그인 셸 환경(base_env)이 준비될 틈
    if runner.rate_stale() and engines.claude_login(wait=True):
        ok, why = runner.probe_rate()
        print("Claude 한도 확인: %s" % ("됨" if ok else why), flush=True)


def main():
    config.ensure_dirs()
    store.load()
    runner.reap_orphans()
    threading.Thread(target=store.flusher, daemon=True).start()
    threading.Thread(target=setup_watch, daemon=True).start()
    threading.Thread(target=runner.reaper, daemon=True).start()
    threading.Thread(target=runner.base_env, daemon=True).start()   # 로그인 셸 환경을 미리 받아 둠
    threading.Thread(target=runner.refresh_models_if_stale, daemon=True).start()
    threading.Thread(target=gpu2.sampler, daemon=True).start()
    runner.load_rate()
    threading.Thread(target=rate_warm, daemon=True).start()        # Claude 한도 값이 없거나 지났으면 한 번 확인
    sched.PUBLISH = HUB.publish      # 예약 지시: 한도 초기화 감지 → 정한 세션에 메시지(server/sched.py)
    sched.DELIVER = lambda sid, text: deliver(sid, text)
    sched.NOTIFY = lambda title, body, sid: push.notify(title, body, url="#/s/%s" % sid, tag=sid + "sched")
    runner.LIMIT_HOOK = sched.on_limit
    checkpoint.PUBLISH = HUB.publish
    autopick.PUBLISH, autopick.DELIVER = HUB.publish, sched.DELIVER      # 이어 하다가 골라야 할 때 페르소나가 대신(server/autopick.py)
    autopick.NOTIFY = lambda title, body, sid: push.notify(title, body, url="#/s/%s" % sid, tag=sid + "pick")
    threading.Thread(target=autopick.loop, daemon=True).start()
    threading.Thread(target=sched.loop, daemon=True).start()
    threading.Thread(target=qwenuse.sampler, args=(lambda q: HUB.publish({"t": "qwen", "qwen": q}),), daemon=True).start()
    threading.Thread(target=codexuse.sampler, args=(lambda c: HUB.publish({"t": "codex", "codex": c}),), daemon=True).start()
    tasksync.PUBLISH = HUB.publish   # 업무 지도: 대화 → Qwen 자동 배치·동기화
    sumup.PUBLISH = HUB.publish      # 대화 흐름 요약(Qwen) 진행
    digest.PUBLISH = HUB.publish     # 오늘의 진행 현황 진행
    threading.Thread(target=digest.warm, daemon=True).start()   # 대화 파일 목록 미리 만들기
    persona.PUBLISH = HUB.publish    # 업무 페르소나 진행
    planreview.PUBLISH = HUB.publish   # 기획서 페르소나 검토 진행
    tidy.PUBLISH = HUB.publish       # 제목 자동 짓기 · 오래 안 본 대화 자동 보관
    tidy.PUBLISH_SESS = lambda sid: HUB.publish({"t": "sess", "sid": sid, "sess": runner.public_session(sid), "quiet": True})
    tidy.ACTIVE = runner.activity_of
    llmstate.PUBLISH = lambda ev: HUB.publish(dict(ev, routes=llmroute.view()))   # 로컬 모델 꺼짐·켜짐 → 상태 표시줄 · 기능별 쉼
    threading.Thread(target=llmstate.loop, daemon=True).start()
    threading.Thread(target=tidy.loop, daemon=True).start()
    threading.Thread(target=window.warm, daemon=True).start()   # 5시간 창 사용처 미리 셈
    HUB.hooks.append(lambda ev: autopick.quiet(ev) or push.on_event(ev, lambda pid: (store.project(pid) or {}).get("name", "")))   # 앱 푸시
    threading.Thread(target=persona.warm, daemon=True).start()  # 대화 파일에서 수치 미리 뽑기(모델 없음)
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
