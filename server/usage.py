"""토큰 사용량 — Claude Code 대화 기록(jsonl)의 응답마다 붙은 usage를 더한다.

- 한 응답(message.id)이 블록마다 여러 줄로 쓰이지만 usage는 같다 → message.id로 한 번만 센다.
- 서브에이전트 기록(<sid>/subagents/agent-*.jsonl)도 따로 더한다(같은 요금·같은 한도를 쓴다).
- 파일마다 (읽은 위치, 합계)를 기억해 두고 늘어난 부분만 읽는다 — 큰 기록(수십 MB)도 두 번째부터는 바로 나온다.
- 입력은 세 갈래: 새 입력(input_tokens) · 캐시 쓰기(cache_creation) · 캐시 읽기(cache_read). 맥락 크기 = 그 셋의 합(마지막 응답 기준).
"""
import glob
import json
import os
import threading

from . import config, runner, store, transcript

_lock = threading.Lock()
_files = {}   # path -> {"ino", "off", "ids": set, "tot": {...}, "models": {model: {...}}, "ctx", "model", "last"}
KEYS = ("input", "cache_write", "cache_read", "output", "calls")


def _zero():
    return {k: 0 for k in KEYS}


def _add(a, b):
    for k in KEYS:
        a[k] += b.get(k, 0)
    return a


def _scan(path):
    """파일 하나의 합계(늘어난 부분만 읽음). 없으면 None."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    with _lock:
        c = _files.get(path)
        if not c or c["ino"] != st.st_ino or st.st_size < c["off"]:
            c = _files[path] = {"ino": st.st_ino, "off": 0, "ids": set(), "tot": _zero(), "models": {},
                                "ctx": 0, "model": "", "last": 0}
        if st.st_size == c["off"]:
            return c
        try:
            with open(path, "rb") as f:
                f.seek(c["off"])
                data = f.read(st.st_size - c["off"])
        except OSError:
            return c
        end = data.rfind(b"\n")
        if end < 0:
            return c
        c["off"] += end + 1
        for line in data[:end].split(b"\n"):
            if b'"usage"' not in line or b'"assistant"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("type") != "assistant":
                continue
            m = o.get("message") or {}
            u = m.get("usage") or {}
            mid = m.get("id") or o.get("requestId") or o.get("uuid")
            if not u or mid in c["ids"]:
                continue
            c["ids"].add(mid)
            model = m.get("model") or "?"
            if model == "<synthetic>":
                continue
            one = {"input": u.get("input_tokens") or 0, "cache_write": u.get("cache_creation_input_tokens") or 0,
                   "cache_read": u.get("cache_read_input_tokens") or 0, "output": u.get("output_tokens") or 0, "calls": 1}
            _add(c["tot"], one)
            _add(c["models"].setdefault(model, _zero()), one)
            if not o.get("isSidechain"):
                ctx = one["input"] + one["cache_write"] + one["cache_read"]
                if ctx:
                    c["ctx"], c["model"] = ctx, model
            c["last"] = max(c["last"], st.st_mtime)
        return c


def _merge(dst, c):
    _add(dst["tot"], c["tot"])
    for m, v in c["models"].items():
        _add(dst["models"].setdefault(m, _zero()), v)


def _blank():
    return {"tot": _zero(), "models": {}, "sub": _zero()}


def session_usage(sid, cwd=None):
    """세션 하나: 본 대화 + 서브에이전트. ctx = 마지막 응답의 맥락 크기."""
    out = _blank()
    out.update(ctx=0, model="", found=False)
    path = transcript.find(sid, cwd)
    if not path:
        return out
    c = _scan(path)
    if c:
        out["found"] = True
        _merge(out, c)
        out["ctx"], out["model"] = c["ctx"], c["model"]
    for sp in glob.glob(os.path.join(path[:-len(".jsonl")], "subagents", "*.jsonl")):
        sc = _scan(sp)
        if sc:
            _merge(out, sc)
            _add(out["sub"], sc["tot"])
    return out


def project_usage(pid):
    """프로젝트(폴더) 하나: Bridge 목록의 세션별 + 같은 폴더에서 Bridge 밖에서 쓴 대화 합계."""
    p = store.project(pid)
    if not p:
        return None
    total = _blank()
    rows = []
    known = set()
    for s in store.sessions():
        if s.get("project") != pid:
            continue
        u = session_usage(s["id"], s.get("cwd") or p["path"])
        known.add(s["id"])
        _merge(total, u)
        _add(total["sub"], u["sub"])
        rows.append({"id": s["id"], "title": s.get("title") or "", "backend": s.get("backend") or "claude",
                     "archived": bool(s.get("archived")), "updated": s.get("updated") or 0,
                     "ctx": u["ctx"] or s.get("ctx_tokens") or 0,
                     "ctx_window": (runner.public_session(s["id"]) or {}).get("ctx_window") or runner.CTX_WIN.get(u["model"]) or 0,
                     "model": u["model"], "tot": u["tot"], "sub": u["sub"], "found": u["found"]})
    rows.sort(key=lambda r: -(r["updated"] or 0))
    outside = _blank()
    outside["n"] = 0
    folder = os.path.join(config.CLAUDE_PROJECTS, transcript.encode_cwd(p["path"]))
    for f in glob.glob(os.path.join(folder, "*.jsonl")):
        sid = os.path.basename(f)[:-len(".jsonl")]
        if sid in known:
            continue
        u = session_usage(sid, p["path"])
        if u["tot"]["calls"]:
            outside["n"] += 1
            _merge(outside, u)
            _add(outside["sub"], u["sub"])
    grand = _blank()
    _merge(grand, total)
    _merge(grand, outside)
    _add(grand["sub"], total["sub"])
    _add(grand["sub"], outside["sub"])
    return {"project": {"id": pid, "name": p.get("name"), "path": p.get("path")},
            "bridge": total, "outside": outside, "all": grand, "sessions": rows}
