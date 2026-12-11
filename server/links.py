"""세션 대화에 나온 URL 모음 — 오른쪽 판 「링크」 탭.

대화 기록(jsonl)을 처음부터 읽어 URL을 처음 나온 시간순으로 모은다(같은 URL은 하나로, 나온 횟수·출처를 더함).
출처: user(사용자) · claude(Claude 답) · call(도구 호출 입력 — WebFetch 주소, Bash 명령 등) · tool(도구 결과).
생각(thinking)과 시스템이 끼워 넣은 글(<system-reminder>, isMeta 줄)은 뺀다.
파일마다 읽은 위치를 기억해 늘어난 부분만 읽는다(usage.py와 같은 방식).
"""
import json
import os
import re
import threading
from datetime import datetime

from . import transcript

_lock = threading.Lock()
_files = {}   # path -> {"ino", "off", "urls": {url: entry}, "order": [url], "tools": {tool_use_id: name}}

URL_RE = re.compile(r"https?://[^\s<>\"'`\\\]\[{}|^]+", re.I)
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
TRAIL = ".,;:!?*_~)」』）》〉'\"…"
# 로그인 토큰·키 같은 비밀 값은 화면에 내보내지 않는다(값을 「…」로 바꿔 같은 주소로 묶임)
SECRET_RE = re.compile(r"([?&#](?:magic|token|access_token|id_token|key|api_key|apikey|secret|password|passwd|pw|sig|signature|code|auth)=)[^&#\s]*", re.I)
MAX_URLS = 3000


def _clean(u):
    # 마크다운 굵게(**)·짝 없는 여는 괄호 뒤는 URL이 아니다(「https://x/**(12-07」 같은 것)
    u = u.split("**")[0]
    i = u.find("(")
    if i > 0 and ")" not in u[i:]:
        u = u[:i]
    # 끝의 문장 부호·마크다운 찌꺼기 떼기. 괄호는 짝이 맞으면 남긴다(위키 주소 등)
    while u and u[-1] in TRAIL:
        if u[-1] == ")" and u.count("(") >= u.count(")"):
            break
        u = u[:-1]
    u = SECRET_RE.sub(lambda m: m.group(1) + "…", u)
    if "$" in u or "%s" in u or "%(" in u or u.endswith(("://", "://localhost:")) or len(u) < 11:
        return None
    return u


def _ts(o):
    t = o.get("timestamp")
    if not t:
        return 0
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def _snip(text, i, n=70):
    a = max(0, i - n)
    s = text[a:i + n * 2].replace("\n", " ")
    return ("…" if a else "") + s.strip()


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def _take(c, text, src, ts, label=""):
    if not text or "http" not in text:
        return
    for m in URL_RE.finditer(text):
        u = _clean(m.group(0))
        if not u:
            continue
        e = c["urls"].get(u)
        if e is None:
            if len(c["order"]) >= MAX_URLS:
                continue
            e = c["urls"][u] = {"url": u, "first": ts, "last": ts, "count": 0, "src": [], "snip": SECRET_RE.sub(lambda x: x.group(1) + "…", _snip(text, m.start())),
                                "first_src": src, "tool": label}
            c["order"].append(u)
        e["count"] += 1
        e["last"] = max(e["last"], ts)
        if src not in e["src"]:
            e["src"].append(src)


def _scan(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    with _lock:
        c = _files.get(path)
        if not c or c["ino"] != st.st_ino or st.st_size < c["off"]:
            c = _files[path] = {"ino": st.st_ino, "off": 0, "urls": {}, "order": [], "tools": {}}
        if st.st_size == c["off"]:
            return c
        with open(path, "rb") as f:
            f.seek(c["off"])
            data = f.read(st.st_size - c["off"])
        end = data.rfind(b"\n")
        if end < 0:
            return c
        c["off"] += end + 1
        for line in data[:end].split(b"\n"):
            if b"http" not in line and b'"tool_use"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            t = o.get("type")
            if t not in ("user", "assistant") or o.get("isMeta"):
                continue
            ts = _ts(o)
            content = (o.get("message") or {}).get("content")
            if isinstance(content, str):
                if t == "user":
                    _take(c, REMINDER_RE.sub("", content), "user", ts)
                continue
            for b in content or []:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text":
                    txt = b.get("text") or ""
                    if t == "user":
                        txt = REMINDER_RE.sub("", txt)
                        if txt.startswith("<"):   # 명령 출력·로컬 명령 감싸개 등
                            continue
                    _take(c, txt, "claude" if t == "assistant" else "user", ts)
                elif bt == "tool_use":
                    name = b.get("name") or ""
                    c["tools"][b.get("id")] = name
                    for s in _strings(b.get("input") or {}):
                        _take(c, s, "call", ts, name)
                elif bt == "tool_result":
                    name = c["tools"].get(b.get("tool_use_id"), "")
                    for s in _strings(b.get("content")):
                        _take(c, REMINDER_RE.sub("", s), "tool", ts, name)
        return c


def session_links(sid, cwd=None):
    path = transcript.find(sid, cwd)
    if not path:
        return {"items": [], "found": False}
    c = _scan(path)
    if not c:
        return {"items": [], "found": False}
    items = [dict(c["urls"][u]) for u in c["order"]]
    items.sort(key=lambda e: e["first"])
    return {"items": items, "found": True, "capped": len(c["order"]) >= MAX_URLS}
