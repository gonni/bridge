"""MCP 서버 관리 — Bridge 세션(Claude Code)이 쓰는 MCP 서버를 화면에서 보고·더하고·고치고·시험한다.

설정의 원본은 Claude Code 자신의 것이다(Bridge는 따로 두지 않는다).
  · 모든 프로젝트(사용자 범위)  ~/.claude.json 의 mcpServers
  · 이 프로젝트만(로컬 범위)     ~/.claude.json 의 projects[<실제 경로>].mcpServers
  · 프로젝트 공유(프로젝트 범위)  <프로젝트>/.mcp.json
읽기는 파일을 직접, 고치기는 `claude mcp add-json … -`(설정은 stdin — 열쇠가 명령줄에 보이지 않게) · `claude mcp remove`로
CLI에 맡긴다(실행 중인 세션들이 같은 파일을 고치므로 직접 쓰지 않는다).

연결 시험은 Bridge가 직접 MCP로 붙어 본다 — HTTP(Streamable HTTP, JSON·SSE 답 모두)와 stdio. initialize → tools/list.
화면에 나가는 머리글·환경 변수 값은 가린다(끝 4자만). 고칠 때 가린 값을 그대로 돌려보내면 원래 값을 유지한다.
Bridge 세션은 `--strict-mcp-config` 없이 뜨므로 여기 등록한 서버를 그대로 물려받는다 — 새로 뜨는 Claude Code부터.
"""
import json
import os
import queue
import re
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request

from . import config, store

CLAUDE_JSON = os.path.join(config.HOME, ".claude.json")
CHECKS_PATH = os.path.join(config.DATA, "mcp_checks.json")
PRESETS_PATH = os.path.expanduser(os.environ.get("BRIDGE_MCP_PRESETS", "") or os.path.join(config.DATA, "mcp_presets.json"))
KEEP = "__bridge_keep__"           # 화면이 「값 그대로」로 돌려보내는 표시
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PROTO = "2025-06-18"
SCOPES = ("user", "local", "project")
TYPES = ("http", "sse", "stdio")

CHANGED = {"t": 0.0}               # 이 서버가 마지막으로 설정을 바꾼 시각(실행 중 세션에 「다시 시작 필요」 표시)
_lock = threading.Lock()
_checks = None


class Err(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


# ---------------------------------------------------------------- 읽기

def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _mask(v):
    v = str(v or "")
    if not v:
        return ""
    if v.startswith("${") and v.endswith("}"):      # 환경 변수 참조는 비밀이 아니다
        return v
    m = re.match(r"^(Bearer |Basic |Token )(.*)$", v, re.I)
    pre, body = (m.group(1), m.group(2)) if m else ("", v)
    tail = body[-4:] if len(body) >= 12 else ""
    return pre + "••••" + tail


def _public(cfg):
    """화면에 내보낼 꼴 — 값은 가리고 무엇이 들어 있는지만."""
    t = cfg.get("type") or ("stdio" if cfg.get("command") else "http")
    out = {"type": t}
    if t == "stdio":
        out["command"] = cfg.get("command") or ""
        out["args"] = list(cfg.get("args") or [])
    else:
        out["url"] = cfg.get("url") or ""
    for k in ("headers", "env"):
        d = cfg.get(k) or {}
        if isinstance(d, dict) and d:
            out[k] = {a: _mask(b) for a, b in d.items()}
    if cfg.get("oauth"):
        out["oauth"] = True
    if cfg.get("headersHelper"):
        out["headersHelper"] = True
    return out


def _projects():
    """Bridge에 등록된 프로젝트 — 로컬·프로젝트 범위를 찾을 곳."""
    out = []
    for p in store.projects():
        path = p.get("path") or ""
        if path and os.path.isdir(path):
            out.append({"id": p["id"], "name": p.get("name") or os.path.basename(path), "path": path,
                        "real": os.path.realpath(path)})
    return out


def _raw_servers():
    """(이름, 범위, 프로젝트 id, 설정) 목록 — 값은 가리지 않은 원본."""
    cj = _read_json(CLAUDE_JSON) or {}
    rows = []
    for n, c in (cj.get("mcpServers") or {}).items():
        rows.append((n, "user", None, c))
    projs = cj.get("projects") or {}
    for p in _projects():
        ent = projs.get(p["real"]) or projs.get(p["path"]) or {}
        for n, c in (ent.get("mcpServers") or {}).items():
            rows.append((n, "local", p["id"], c))
        mj = _read_json(os.path.join(p["path"], ".mcp.json")) or {}
        for n, c in (mj.get("mcpServers") or {}).items():
            rows.append((n, "project", p["id"], c))
    return rows


def _find(name, scope, pid):
    for n, s, p, c in _raw_servers():
        if n == name and s == scope and (scope == "user" or p == pid):
            return c
    return None


def _key(name, scope, pid):
    return "%s|%s|%s" % (scope, pid or "", name)


def _load_checks():
    global _checks
    if _checks is None:
        _checks = _read_json(CHECKS_PATH) or {}
    return _checks


def _save_checks():
    try:
        tmp = CHECKS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_checks or {}, f, ensure_ascii=False)
        os.replace(tmp, CHECKS_PATH)
    except OSError:
        pass


def presets():
    d = _read_json(PRESETS_PATH)
    return [p for p in (d if isinstance(d, list) else []) if isinstance(p, dict) and p.get("name")]


def seen():
    """실행 중인(또는 이번 서버가 띄웠던) 세션이 init에서 알려 준 MCP 연결 상태 — 계정 커넥터·플러그인 서버도 여기서 보인다."""
    from . import runner
    agg = {}
    for sid, r in list(runner.RUNS.items()):
        init = getattr(r, "init", None) or {}
        for m in init.get("mcp_servers") or []:
            n = m.get("name")
            if not n:
                continue
            a = agg.setdefault(n, {"name": n, "status": {}, "sessions": 0, "live": 0})
            st = m.get("status") or "?"
            a["status"][st] = a["status"].get(st, 0) + 1
            a["sessions"] += 1
            if r.alive():
                a["live"] += 1
    return sorted(agg.values(), key=lambda x: x["name"].lower())


def live_sessions():
    """실행 중인 Claude Code — 마지막 설정 변경보다 먼저 떴으면 다시 시작해야 새 설정을 쓴다."""
    from . import runner
    out = []
    for sid, r in list(runner.RUNS.items()):
        if not r.alive():
            continue
        s = store.session(sid) or {}
        out.append({"sid": sid, "title": s.get("title") or sid[:8], "state": r.state,
                    "stale": (getattr(r, "started_at", 0) or 0) < CHANGED["t"]})
    return out


def listing():
    checks = _load_checks()
    projs = {p["id"]: p for p in _projects()}
    items = []
    for n, s, pid, c in _raw_servers():
        it = {"name": n, "scope": s, "pid": pid, **_public(c)}
        if pid:
            it["project"] = projs.get(pid, {}).get("name")
        ck = checks.get(_key(n, s, pid))
        if ck:
            it["check"] = ck
        items.append(it)
    have = {(i["name"], i["scope"]) for i in items}
    pre = []
    for p in presets():
        q = {k: p.get(k) for k in ("name", "label", "desc", "type", "url", "command", "args", "header", "header_prefix",
                                   "key_hint", "key_url", "doc_url") if p.get(k) is not None}
        q["installed"] = any(n == p["name"] for n, _ in have)
        pre.append(q)
    return {"servers": items, "presets": pre, "seen": seen(), "live": live_sessions(), "changed": CHANGED["t"],
            "projects": [{"id": p["id"], "name": p["name"], "path": p["path"]} for p in projs.values()],
            "claude_json": CLAUDE_JSON}


# ---------------------------------------------------------------- 고치기(CLI)

def _clean_env():
    from . import runner
    env = runner.base_env()          # CLAUDE*·MCP_* 를 뺀 로그인 환경 — 세션 안 표시가 있으면 CLI가 stdin 읽기를 거절한다
    env["HOME"] = config.HOME
    return env


def _cli(args, stdin=None, cwd=None):
    try:
        r = subprocess.run([config.CLAUDE_BIN, "mcp", *args], input=stdin, capture_output=True, text=True, timeout=40,
                           cwd=cwd or config.HOME, env=_clean_env())
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Err(500, "claude mcp 실행 실패: %s" % e)
    msg = (r.stdout + "\n" + r.stderr).strip()
    return r.returncode, msg


def _cwd_for(scope, pid):
    if scope == "user":
        return config.HOME
    p = next((x for x in _projects() if x["id"] == pid), None)
    if not p:
        raise Err(400, "프로젝트를 골라 주세요")
    return p["path"]


def _merge(new, old):
    """화면이 보낸 설정 + 가린 값(KEEP) 되살리기 + 화면이 모르는 칸(oauth 등) 유지."""
    t = new.get("type") or "http"
    if t not in TYPES:
        raise Err(400, "종류는 http · sse · stdio 중 하나입니다")
    out = {"type": t}
    if t == "stdio":
        cmd = (new.get("command") or "").strip()
        if not cmd:
            raise Err(400, "실행할 명령이 필요합니다")
        out["command"] = cmd
        out["args"] = [str(a) for a in (new.get("args") or []) if str(a) != ""]
    else:
        url = (new.get("url") or "").strip()
        if not re.match(r"^https?://", url):
            raise Err(400, "주소는 http:// 또는 https:// 로 시작해야 합니다")
        out["url"] = url
    for k in (("env",) if t == "stdio" else ("headers",)):
        d = {}
        olds = (old or {}).get(k) or {}
        for a, b in (new.get(k) or {}).items():
            a = str(a).strip()
            if not a:
                continue
            if b == KEEP:
                if a not in olds:
                    raise Err(400, "%s 값이 비었습니다" % a)
                d[a] = olds[a]
            else:
                d[a] = str(b)
        if d:
            out[k] = d
    if old and (old.get("type") or "http") == t:
        for k, v in old.items():           # oauth·headersHelper·timeout 같은 칸은 그대로
            if k not in out and k not in ("headers", "env", "args", "url", "command"):
                out[k] = v
    return out


def save(b):
    name = (b.get("name") or "").strip()
    scope = b.get("scope") or "user"
    pid = b.get("pid") if scope != "user" else None
    if not NAME_RE.match(name):
        raise Err(400, "이름은 영문·숫자·_·- 로 64자까지입니다")
    if scope not in SCOPES:
        raise Err(400, "범위가 올바르지 않습니다")
    orig = b.get("orig") or None            # 고치기: 원래 {name, scope, pid}
    with _lock:
        old = _find(orig["name"], orig["scope"], orig.get("pid")) if orig else None
        if orig and old is None:
            raise Err(404, "고칠 서버가 없습니다(다른 곳에서 지웠을 수 있습니다)")
        if not orig and _find(name, scope, pid) is not None:
            raise Err(409, "같은 범위에 「%s」가 이미 있습니다" % name)
        cfg = _merge(b.get("config") or {}, old)
        cwd = _cwd_for(scope, pid)
        same = orig and orig["name"] == name and orig["scope"] == scope and (scope == "user" or orig.get("pid") == pid)
        if orig:
            if not same and _find(name, scope, pid) is not None:
                raise Err(409, "같은 범위에 「%s」가 이미 있습니다" % name)
            rc, msg = _cli(["remove", "-s", orig["scope"], orig["name"]], cwd=_cwd_for(orig["scope"], orig.get("pid")))
            if rc:
                raise Err(500, "원래 설정을 지우지 못했습니다: %s" % msg)
        rc, msg = _cli(["add-json", "-s", scope, name, "-"], stdin=json.dumps(cfg), cwd=cwd)
        if rc:
            if orig:   # 되돌리기
                _cli(["add-json", "-s", orig["scope"], orig["name"], "-"], stdin=json.dumps(old),
                     cwd=_cwd_for(orig["scope"], orig.get("pid")))
            raise Err(500, "저장 실패: %s" % msg)
        ck = _load_checks()
        if orig:
            ck.pop(_key(orig["name"], orig["scope"], orig.get("pid")), None)
        ck.pop(_key(name, scope, pid), None)
        _save_checks()
        CHANGED["t"] = time.time()
    return {"ok": True, "note": msg}


def remove(b):
    name, scope = b.get("name") or "", b.get("scope") or "user"
    pid = b.get("pid") if scope != "user" else None
    with _lock:
        if _find(name, scope, pid) is None:
            raise Err(404, "없는 서버입니다")
        rc, msg = _cli(["remove", "-s", scope, name], cwd=_cwd_for(scope, pid))
        if rc:
            raise Err(500, "지우지 못했습니다: %s" % msg)
        _load_checks().pop(_key(name, scope, pid), None)
        _save_checks()
        CHANGED["t"] = time.time()
    return {"ok": True}


def apply_sessions():
    """설정 변경 전에 뜬 Claude Code를 내린다 — 쉬는 것은 바로, 일하는 것은 이번 턴이 끝나면. 다음 메시지에서 새 설정으로 뜬다."""
    from . import runner
    now, later = 0, 0
    for sid, r in list(runner.RUNS.items()):
        if not r.alive() or (getattr(r, "started_at", 0) or 0) >= CHANGED["t"]:
            continue
        if r.state == "idle" and not r.pending and not r.unechoed:
            r.stop("MCP 설정 바뀜 — 다음 메시지에서 새 설정으로 다시 시작")
            now += 1
        else:
            r.relaunch = True
            r.relaunch_why = "MCP 설정 바뀜 — 다음 메시지에서 새 설정으로 다시 시작"
            later += 1
    return {"now": now, "later": later}


# ---------------------------------------------------------------- 연결 시험

def _expand(s, env):
    """Claude Code처럼 ${VAR} · ${VAR:-기본값} 을 푼다."""
    def rep(m):
        v = env.get(m.group(1))
        return v if v else (m.group(3) or "")
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:-([^}]*))?\}", rep, str(s))


def _req(method, rid=None, params=None):
    o = {"jsonrpc": "2.0", "method": method}
    if rid is not None:
        o["id"] = rid
    if params is not None:
        o["params"] = params
    return o


INIT_PARAMS = {"protocolVersion": PROTO, "capabilities": {}, "clientInfo": {"name": "bridge-mcp-check", "version": config.VERSION}}


class _Http:
    def __init__(self, url, headers, timeout):
        self.url, self.headers, self.timeout = url, headers, timeout
        self.sid = None
        self.ver = None

    def call(self, obj):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.headers}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        if self.ver:
            h["MCP-Protocol-Version"] = self.ver
        rq = urllib.request.Request(self.url, data=json.dumps(obj).encode(), headers=h, method="POST")
        try:
            r = urllib.request.urlopen(rq, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            body = e.read(4000).decode("utf-8", "replace")
            msg = body
            try:
                j = json.loads(body)
                msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else (j.get("error") or j.get("message") or body)
            except ValueError:
                pass
            hint = ""
            if e.code == 401:
                hint = "OAuth 인증이 필요한 서버입니다 — 터미널에서 claude 를 열고 /mcp 로 인증하세요" if "oauth" in (e.headers.get("WWW-Authenticate") or "").lower() or "resource_metadata" in (e.headers.get("WWW-Authenticate") or "") else "인증 실패 — 열쇠(머리글)를 확인하세요"
            raise RuntimeError("HTTP %d%s%s" % (e.code, (" · " + str(msg)[:300]) if msg else "", (" · " + hint) if hint else ""))
        except urllib.error.URLError as e:
            raise RuntimeError("연결 실패: %s" % (e.reason,))
        sid = r.headers.get("Mcp-Session-Id")
        if sid:
            self.sid = sid
        if "id" not in obj:
            r.read()
            return None
        ct = r.headers.get("Content-Type") or ""
        if "text/event-stream" in ct:
            data = []
            for raw in r:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("data:"):
                    data.append(line[5:].lstrip())
                elif line == "" and data:
                    try:
                        o = json.loads("\n".join(data))
                    except ValueError:
                        o = None
                    data = []
                    if isinstance(o, dict) and o.get("id") == obj["id"]:
                        r.close()
                        return o
            raise RuntimeError("SSE 흐름이 답 없이 끝났습니다")
        body = r.read(8_000_000)
        try:
            o = json.loads(body)
        except ValueError:
            raise RuntimeError("JSON이 아닌 답: %s" % body[:200].decode("utf-8", "replace"))
        if isinstance(o, list):
            o = next((x for x in o if x.get("id") == obj["id"]), {})
        return o

    def close(self):
        if self.sid:
            try:
                h = {**self.headers, "Mcp-Session-Id": self.sid}
                urllib.request.urlopen(urllib.request.Request(self.url, headers=h, method="DELETE"), timeout=3).read()
            except Exception:
                pass


class _Stdio:
    def __init__(self, cmd, args, env, cwd, timeout):
        self.timeout = timeout
        self.err = []
        try:
            self.p = subprocess.Popen([cmd, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      env=env, cwd=cwd, start_new_session=True)
        except OSError as e:
            raise RuntimeError("실행 실패: %s" % e)
        self.q = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self):
        for raw in self.p.stdout:
            self.q.put(raw)
        self.q.put(None)

    def _read_err(self):
        for raw in self.p.stderr:
            self.err.append(raw.decode("utf-8", "replace").rstrip())
            del self.err[:-20]

    def call(self, obj):
        try:
            self.p.stdin.write((json.dumps(obj) + "\n").encode())
            self.p.stdin.flush()
        except (BrokenPipeError, OSError):
            raise RuntimeError("서버가 끝났습니다" + self._tail())
        if "id" not in obj:
            return None
        end = time.time() + self.timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise RuntimeError("%d초 안에 답이 없습니다%s" % (self.timeout, self._tail()))
            try:
                raw = self.q.get(timeout=left)
            except queue.Empty:
                continue
            if raw is None:
                time.sleep(0.2)
                raise RuntimeError("서버가 끝났습니다(종료 코드 %s)%s" % (self.p.poll(), self._tail()))
            try:
                o = json.loads(raw)
            except ValueError:
                continue                  # 표준 출력에 섞인 잡글
            if isinstance(o, dict) and o.get("id") == obj["id"] and ("result" in o or "error" in o):
                return o

    def _tail(self):
        t = [x for x in self.err if x.strip()][-3:]
        return (" · " + " | ".join(t)[:400]) if t else ""

    def close(self):
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            self.p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.p.pid, sig)
                    self.p.wait(timeout=2)
                    break
                except Exception:
                    pass


def _tool_row(t):
    sch = t.get("inputSchema") or {}
    props = list((sch.get("properties") or {}).keys())
    req = set(sch.get("required") or [])
    ann = t.get("annotations") or {}
    return {"name": t.get("name"), "title": t.get("title") or ann.get("title") or "",
            "desc": (t.get("description") or "")[:600],
            "ro": bool(ann.get("readOnlyHint")), "destructive": bool(ann.get("destructiveHint")),
            "params": [p + ("" if p in req else "?") for p in props][:20]}


def probe_cfg(cfg, cwd=None, timeout=20):
    """설정 하나로 직접 붙어 본다 → {ok, ms, server, version, tools, instructions, error}."""
    t0 = time.time()
    env = _clean_env()
    typ = cfg.get("type") or ("stdio" if cfg.get("command") else "http")
    out = {"ok": False, "t": round(t0)}
    conn = None
    try:
        if typ == "stdio":
            senv = dict(env)
            for k, v in (cfg.get("env") or {}).items():
                senv[k] = _expand(v, env)
            conn = _Stdio(_expand(cfg.get("command") or "", env), [_expand(a, env) for a in cfg.get("args") or []],
                          senv, cwd or config.HOME, timeout)
        elif typ == "http":
            conn = _Http(_expand(cfg.get("url") or "", env), {k: _expand(v, env) for k, v in (cfg.get("headers") or {}).items()}, timeout)
        else:
            raise RuntimeError("%s 방식은 Bridge의 연결 시험을 지원하지 않습니다 — 세션을 열어 「세션에서 본 상태」로 확인하세요" % typ)
        r = conn.call(_req("initialize", 1, INIT_PARAMS))
        if not r or "error" in r:
            raise RuntimeError("initialize 실패: %s" % ((r or {}).get("error") or {}).get("message", r))
        res = r.get("result") or {}
        if isinstance(conn, _Http):
            conn.ver = res.get("protocolVersion") or PROTO
        info = res.get("serverInfo") or {}
        out.update(server=info.get("title") or info.get("name") or "", version=info.get("version") or "",
                   proto=res.get("protocolVersion") or "", instructions=(res.get("instructions") or "")[:3000])
        conn.call(_req("notifications/initialized"))
        tools, cursor, n = [], None, 2
        while True:                      # capabilities에 tools를 안 적는 서버도 있어 늘 물어본다
            r = conn.call(_req("tools/list", n, {"cursor": cursor} if cursor else {}))
            n += 1
            if not r or "error" in r:
                if not tools and (res.get("capabilities") or {}).get("tools") is not None:
                    raise RuntimeError("tools/list 실패: %s" % ((r or {}).get("error") or {}).get("message", r))
                break
            tr = r.get("result") or {}
            tools += [_tool_row(t) for t in tr.get("tools") or []]
            cursor = tr.get("nextCursor")
            if not cursor or n > 30:
                break
        out.update(ok=True, tools=tools)
    except Exception as e:
        out["error"] = str(e)[:800]
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    out["ms"] = int((time.time() - t0) * 1000)
    return out


def probe(b):
    """등록된 서버(이름·범위) 또는 아직 저장하지 않은 설정(config + orig)을 시험한다."""
    if b.get("config"):
        orig = b.get("orig") or {}
        old = _find(orig.get("name"), orig.get("scope"), orig.get("pid")) if orig else None
        cfg = _merge(b["config"], old)
        scope = b.get("scope") or "user"
        cwd = _cwd_for(scope, b.get("pid")) if scope != "user" and b.get("pid") else config.HOME
        return probe_cfg(cfg, cwd)
    name, scope = b.get("name") or "", b.get("scope") or "user"
    pid = b.get("pid") if scope != "user" else None
    cfg = _find(name, scope, pid)
    if cfg is None:
        raise Err(404, "없는 서버입니다")
    res = probe_cfg(cfg, _cwd_for(scope, pid))
    with _lock:
        _load_checks()[_key(name, scope, pid)] = res
        _save_checks()
    return res


def probe_all(only_http=False):
    out = {}
    rows = [r for r in _raw_servers() if not only_http or (r[3].get("type") or ("stdio" if r[3].get("command") else "http")) == "http"]
    ths = []

    def one(n, s, pid, c):
        try:
            out[_key(n, s, pid)] = probe_cfg(c, _cwd_for(s, pid))
        except Exception as e:
            out[_key(n, s, pid)] = {"ok": False, "error": str(e), "t": round(time.time())}
    for r in rows:
        th = threading.Thread(target=one, args=r, daemon=True)
        th.start()
        ths.append(th)
    for th in ths:
        th.join(40)
    with _lock:
        _load_checks().update(out)
        _save_checks()
    return {"checked": len(out)}
