"""업무 지도용 대화 기록 읽기(~/.claude/projects/<폴더>/<세션>.jsonl) — Qwen에 넘길 본문·세션 고르기 목록.

기록 파일은 수백 MB까지 커지므로 앞쪽(시작 폴더·첫 요청)과 뒤쪽(제목·마지막 시각)만 읽고,
(크기, 수정 시각)이 같으면 캐시를 쓴다. 본문은 뒤에서부터 필요한 만큼만 읽는다.
"""
import glob
import json
import os
import re
import threading

from . import config

ROOT = config.CLAUDE_PROJECTS
CACHE_FILE = None  # 서버가 정해 준다
_cache = {}
_lock = threading.Lock()

# 임시 폴더에서 돈 세션(시험·스크래치)은 기본 목록에서 뺀다
TEMP_PAT = re.compile(r"^-(private-|var-folders|Users-[^-]+-Library-Application-Support-Claude-scratch)|^ssh-")
TAG_PAT = re.compile(r"<(system-reminder|command-[a-z-]+|local-command-[a-z-]+|session-mentions|bridge-session-refs|ide_[a-z_]+)>.*?</\1>", re.S)


def set_cache_file(path):
    global CACHE_FILE
    CACHE_FILE = path
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        with _lock:
            _cache.update({k: tuple(v) for k, v in data.items()})
    except (OSError, ValueError):
        pass


def save_cache():
    if not CACHE_FILE:
        return
    with _lock:
        data = dict(_cache)
    tmp = CACHE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, CACHE_FILE)


def clean_text(s):
    s = TAG_PAT.sub("", s or "")
    return s.strip()


def _iter_lines(path, start, end):
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(end - start)
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # 잘린 첫 줄
    for raw in lines:
        if not raw.strip():
            continue
        try:
            yield json.loads(raw)
        except ValueError:
            continue


def _user_text(d):
    """사람이 실제로 입력한 글이면 돌려주고, 도구 결과·자동 주입이면 None."""
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta"):
        return None
    msg = d.get("message") or {}
    c = msg.get("content")
    if isinstance(c, str):
        t = c
    elif isinstance(c, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            return None
        t = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    else:
        return None
    t = clean_text(t)
    if not t or t.startswith("Caveat:") or t.startswith("[Request interrupted"):
        return None
    return t


def _assistant_text(d):
    if d.get("type") != "assistant" or d.get("isSidechain"):
        return None
    c = (d.get("message") or {}).get("content")
    if not isinstance(c, list):
        return None
    t = "\n".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text").strip()
    return t or None


def _meta(path):
    st = os.stat(path)
    key = path
    with _lock:
        hit = _cache.get(key)
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime:
        return hit[2]
    size = st.st_size
    head_end = min(size, 768 * 1024)
    tail_start = max(0, size - 1024 * 1024)
    m = {"cwd": None, "first": None, "started": None, "title": None, "last_prompt": None,
         "last_t": None, "turns_hint": 0}
    for d in _iter_lines(path, 0, head_end):
        if not m["cwd"] and d.get("cwd"):
            m["cwd"] = d["cwd"]
        if not m["started"] and d.get("timestamp"):
            m["started"] = d["timestamp"]
        if not m["first"]:
            t = _user_text(d)
            if t:
                m["first"] = t[:400]
        if m["cwd"] and m["first"] and m["started"]:
            break
    for d in _iter_lines(path, tail_start, size):
        t = d.get("type")
        if t == "custom-title" and d.get("customTitle"):
            m["title"] = d["customTitle"]
        elif t == "agent-name" and d.get("agentName") and not m["title"]:
            m["title"] = d["agentName"]
        elif t == "last-prompt" and d.get("lastPrompt"):
            m["last_prompt"] = d["lastPrompt"][:300]
        if d.get("timestamp"):
            m["last_t"] = d["timestamp"]
        if t == "user" and _user_text(d):
            m["turns_hint"] += 1
    if not m["title"]:
        m["title"] = (m["first"] or "(빈 대화)").split("\n")[0][:80]
    with _lock:
        _cache[key] = (st.st_size, st.st_mtime, m)
    return m


def _session_files(project_dir=None):
    pat = os.path.join(ROOT, project_dir or "*", "*.jsonl")
    return glob.glob(pat)


def session_info(path):
    st = os.stat(path)
    m = _meta(path)
    return {
        "id": os.path.basename(path)[:-6],
        "project": os.path.basename(os.path.dirname(path)),
        "cwd": m["cwd"], "title": m["title"], "first": m["first"], "last_prompt": m["last_prompt"],
        "started": m["started"], "last_t": m["last_t"], "mtime": st.st_mtime, "size": st.st_size,
    }


def list_sessions(project_dir=None, include_temp=False, limit=200, query=None):
    files = _session_files(project_dir)
    if not include_temp and not project_dir:
        files = [p for p in files if not TEMP_PAT.search(os.path.basename(os.path.dirname(p)))]
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    out = []
    q = (query or "").strip().lower()
    for p in files:
        try:
            info = session_info(p)
        except OSError:
            continue
        if q and q not in " ".join(str(info.get(k) or "") for k in ("title", "first", "last_prompt", "cwd", "id")).lower():
            continue
        out.append(info)
        if len(out) >= limit:
            break
    return out


def list_projects(include_temp=False):
    out = []
    for d in sorted(os.listdir(ROOT)):
        full = os.path.join(ROOT, d)
        if not os.path.isdir(full) or (not include_temp and TEMP_PAT.search(d)):
            continue
        files = glob.glob(os.path.join(full, "*.jsonl"))
        if not files:
            continue
        newest = max(files, key=os.path.getmtime)
        cwd = None
        try:
            cwd = _meta(newest)["cwd"]
        except OSError:
            pass
        out.append({"dir": d, "cwd": cwd or ("/" + d.lstrip("-").replace("-", "/")), "sessions": len(files),
                    "mtime": os.path.getmtime(newest)})
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def find(sid):
    hits = glob.glob(os.path.join(ROOT, "*", sid + ".jsonl"))
    if hits:
        return hits[0]
    from . import archive
    return archive.located(sid)


def sessions_for_cwd(cwd, limit=50):
    """이 폴더(또는 그 아래)에서 돈 세션."""
    cwd = os.path.realpath(cwd).rstrip("/")
    out = []
    for p in list_projects(include_temp=True):
        pc = (p["cwd"] or "").rstrip("/")
        if pc == cwd or pc.startswith(cwd + "/"):
            out.extend(list_sessions(p["dir"], limit=limit))
    out.sort(key=lambda s: s["mtime"], reverse=True)
    return out[:limit]


def transcript(sid, max_chars=40000, since_size=0, read_mb=12):
    """사람·Claude의 글만 시간 순으로. 뒤에서부터 max_chars까지.
    since_size가 있으면 그 지점 뒤 내용에 「새」 표시."""
    path = find(sid)
    if not path:
        return None
    size = os.path.getsize(path)
    start = max(0, size - read_mb * 1024 * 1024)
    msgs = []
    offset = start
    with open(path, "rb") as f:
        f.seek(start)
        if start:
            offset += len(f.readline())
        for raw in f:
            pos = offset
            offset += len(raw)
            if not raw.strip():
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            t = _user_text(d)
            role = "user"
            if t is None:
                t = _assistant_text(d)
                role = "assistant"
            if not t:
                continue
            new = bool(since_size) and pos >= since_size
            if msgs and msgs[-1]["role"] == role == "assistant" and msgs[-1]["new"] == new:
                msgs[-1]["text"] += "\n" + t
                continue
            msgs.append({"role": role, "text": t, "t": d.get("timestamp"), "new": new})
    total, keep = 0, []
    for m in reversed(msgs):
        total += len(m["text"])
        if total > max_chars and keep:
            break
        keep.append(m)
    keep.reverse()
    return {"id": sid, "size": size, "truncated": start > 0 or len(keep) < len(msgs), "messages": keep,
            "info": session_info(path)}


def first_prompt(sid):
    path = find(sid)
    return _meta(path)["first"] if path else None
