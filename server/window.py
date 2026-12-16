"""지금 5시간 한도 창에서 어디가 많이 썼나 — 프로젝트별·대화별 순위.

  · 창 = Claude Code 가 알려 준 five_hour.resetsAt − 5시간 ~ 지금(모르면 지금 − 5시간).
  · ~/.claude/projects 아래 대화 기록(본 대화 + 서브에이전트) 중 창 안에 바뀐 파일만, 창 시작 위치를 이분 탐색으로 찾아 그 뒤만 읽는다.
    파일마다 읽은 위치를 기억해 두 번째부터는 늘어난 부분만.
  · 한도는 토큰 수가 아니라 비용에 가깝게 줄어든다 → 「무게」= (새 입력 + 캐시 쓰기×1.25 + 캐시 읽기×0.1 + 출력×5) × 모델 계수
    (haiku 0.2 · sonnet 0.6 · 그 밖 1). 정확한 계산식은 공개되지 않았으므로 순위·비중을 보는 어림값이다.
  · Claude 가 아닌 모델(Qwen4 세션)과 <synthetic> 응답은 뺀다.
"""
import glob
import json
import os
import threading
import time
from datetime import datetime

from . import config, runner, store, transcript

SPAN = 5 * 3600
MARGIN = 120
_lock = threading.Lock()
_files = {}       # path -> {"ino", "off", "from", "ids": set, "rows": [(ts, w, out, calls, model)], "cwd"}
_cache = {"t": 0, "start": 0, "v": None}


def window_start(now=None):
    now = now or time.time()
    fh = runner.RATE.get("five_hour") or {}
    r = fh.get("resetsAt")
    if r and r > now:
        return float(r) - SPAN
    return now - SPAN


def factor(model):
    m = (model or "").lower()
    if "haiku" in m:
        return 0.2
    if "sonnet" in m:
        return 0.6
    return 1.0


def weight(u, model):
    return ((u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0) * 1.25 +
            (u.get("cache_read_input_tokens") or 0) * 0.1 + (u.get("output_tokens") or 0) * 5) * factor(model)


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return None


def _line_at(f, pos, size):
    """pos 이후 처음으로 시각이 적힌 줄 → (줄 시작, 시각). 없으면 (size, None)"""
    f.seek(pos)
    if pos:
        f.readline()
    for _ in range(50):
        start = f.tell()
        line = f.readline()
        if not line:
            break
        try:
            t = _ts(json.loads(line).get("timestamp"))
        except ValueError:
            t = None
        if t:
            return start, t
    return size, None


def find_offset(path, since):
    """시각이 since 이상인 첫 줄 근처 위치(기록은 시간순으로 쌓인다고 본다)"""
    size = os.path.getsize(path)
    lo, hi = 0, size
    with open(path, "rb") as f:
        while hi - lo > 262144:
            mid = (lo + hi) // 2
            s, t = _line_at(f, mid, size)
            if t is None or t >= since:
                hi = mid
            else:
                lo = s + 1 if s < hi else mid
    return lo


def _scan(path, since):
    try:
        st = os.stat(path)
    except OSError:
        return None
    c = _files.get(path)
    if not c or c["ino"] != st.st_ino or st.st_size < c["off"] or since < c["from"] - 1:
        off = find_offset(path, since - MARGIN) if st.st_size > 262144 else 0
        c = _files[path] = {"ino": st.st_ino, "off": off, "from": since, "ids": set(), "rows": [], "cwd": ""}
        first = off > 0
    else:
        first = False
    if st.st_size > c["off"]:
        with open(path, "rb") as f:
            f.seek(c["off"])
            if first:
                c["off"] += len(f.readline())
            data = f.read(st.st_size - c["off"])
        end = data.rfind(b"\n")
        if end >= 0:
            c["off"] += end + 1
            for line in data[:end].split(b"\n"):
                if not c["cwd"] and b'"cwd"' in line[:2000]:
                    try:
                        c["cwd"] = json.loads(line).get("cwd") or ""
                    except ValueError:
                        pass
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
                model = m.get("model") or ""
                mid = m.get("id") or o.get("requestId") or o.get("uuid")
                if not u or mid in c["ids"] or not model.startswith("claude"):
                    continue
                t = _ts(o.get("timestamp"))
                if not t:
                    continue
                c["ids"].add(mid)
                c["cwd"] = c["cwd"] or o.get("cwd") or ""
                c["rows"].append((t, weight(u, model), u.get("output_tokens") or 0, model))
    c["from"] = max(c["from"], since)
    c["rows"] = [r for r in c["rows"] if r[0] >= since]
    if not c["rows"]:
        c["ids"] = set()
    return c


def _sid_of(path):
    if os.path.basename(os.path.dirname(path)) == "subagents":
        return os.path.basename(os.path.dirname(os.path.dirname(path))), True
    return os.path.basename(path)[:-len(".jsonl")], False


def compute(now=None):
    now = now or time.time()
    since = window_start(now)
    root = config.CLAUDE_PROJECTS
    paths = glob.glob(os.path.join(root, "*", "*.jsonl")) + glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl"))
    by_folder = {transcript.encode_cwd(p["path"]): p for p in store.projects() if p.get("path")}
    sess, proj, total = {}, {}, 0.0
    with _lock:
        live = set()
        for path in paths:
            try:
                if os.path.getmtime(path) < since:
                    continue
            except OSError:
                continue
            live.add(path)
            c = _scan(path, since)
            if not c or not c["rows"]:
                continue
            sid, sub = _sid_of(path)
            folder = os.path.basename(os.path.dirname(path if not sub else os.path.dirname(os.path.dirname(path))))
            w = sum(r[1] for r in c["rows"])
            total += w
            s = sess.setdefault(sid, {"sid": sid, "w": 0.0, "out": 0, "calls": 0, "sub_w": 0.0, "folder": folder,
                                      "cwd": c["cwd"], "models": {}, "last": 0})
            s["w"] += w
            s["out"] += sum(r[2] for r in c["rows"])
            s["calls"] += len(c["rows"])
            s["last"] = max(s["last"], max(r[0] for r in c["rows"]))
            if sub:
                s["sub_w"] += w
            for r in c["rows"]:
                s["models"][r[3]] = s["models"].get(r[3], 0) + r[1]
            if not s["cwd"]:
                s["cwd"] = c["cwd"]
        for k in [k for k in _files if k not in live]:
            _files.pop(k)
    drop = []
    for s in sess.values():
        bs = store.session(s["sid"])
        p = None
        if bs and bs.get("project"):
            p = store.project(bs["project"])
        if not p:
            p = by_folder.get(s["folder"])
        if not p and config.USAGE_KNOWN_ONLY:   # Bridge 프로젝트 밖 대화는 빼고(합계에서도)
            drop.append(s["sid"])
            continue
        s["known"] = bool(bs)
        s["title"] = (bs or {}).get("title") or ""
        s["archived"] = bool((bs or {}).get("archived"))
        s["pid"] = p["id"] if p else ""
        s["project"] = p["name"] if p else (os.path.basename((s["cwd"] or "").rstrip("/")) or s["folder"])
        s["model"] = max(s["models"], key=s["models"].get) if s["models"] else ""
        del s["models"]
        key = s["pid"] or "dir:" + (s["cwd"] or s["folder"])
        pr = proj.setdefault(key, {"key": key, "pid": s["pid"], "name": s["project"], "path": (p or {}).get("path") or s["cwd"],
                                   "w": 0.0, "n": 0})
        pr["w"] += s["w"]
        pr["n"] += 1
    for sid in drop:
        total -= sess.pop(sid)["w"]
    util = ((runner.RATE.get("five_hour") or {}).get("utilization"))
    for d in list(sess.values()) + list(proj.values()):
        d["pct"] = round(100.0 * d["w"] / total, 1) if total else 0
        d["limit_pt"] = round(d["pct"] * util, 1) if util is not None else None   # 한도에서 차지한 몫(어림, %p)
        d["w"] = round(d["w"])
    for s in sess.values():
        s["sub_w"] = round(s["sub_w"])
    srt = lambda xs: sorted(xs, key=lambda d: -d["w"])
    return {"start": since, "now": now, "end": since + SPAN, "total_w": round(total), "utilization": util,
            "projects": srt(proj.values())[:8], "sessions": srt(sess.values())[:10], "n_sessions": len(sess)}


def get(max_age=60):
    now = time.time()
    if _cache["v"] and now - _cache["t"] < max_age and abs(window_start(now) - _cache["start"]) < 5:
        return _cache["v"]
    v = compute(now)
    _cache.update(t=now, start=v["start"], v=v)
    return v


def warm():
    """2분마다 미리 셈 — 처음 계산(큰 기록 이분 탐색)이 화면 요청을 붙잡지 않게"""
    time.sleep(20)
    while True:
        try:
            get(0)
        except Exception as e:
            print("window warm", type(e).__name__, e, flush=True)
        time.sleep(120)
