"""Claude Code 대화 기록(~/.claude/projects/<인코딩된 cwd>/<세션 id>.jsonl) 읽기.

- 화면에 보여 줄 메시지는 이 파일이 원본이다 — 데스크톱 앱·터미널에서 이어 쓴 내용도 그대로 보인다.
- 되감기·갈래가 있을 수 있어 마지막 잎에서 parentUuid 를 거슬러 올라가 지금 갈래만 고른다.
- 큰 파일(10MB+)도 있어 (경로, 크기, 수정 시각)으로 파싱 결과를 캐시한다.
"""
import base64
import glob
import hashlib
import json
import os
import threading
import time

from . import config

_path_cache = {}
_parse_cache = {}
_lock = threading.Lock()

TEXT_MAX = 60_000          # 도구 결과 한 개를 화면으로 보낼 때 최대 글자 수
IMG_INLINE_MAX = 600_000   # base64 길이 — 넘으면 자리 표시만


def encode_cwd(path):
    return "".join(c if c.isalnum() else "-" for c in path)


def find(sid, cwd_hint=None):
    p = _path_cache.get(sid)
    if p and os.path.exists(p):
        return p
    if cwd_hint:
        cand = os.path.join(config.CLAUDE_PROJECTS, encode_cwd(cwd_hint), sid + ".jsonl")
        if os.path.exists(cand):
            _path_cache[sid] = cand
            return cand
    hits = glob.glob(os.path.join(config.CLAUDE_PROJECTS, "*", sid + ".jsonl"))
    if hits:
        hits.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        _path_cache[sid] = hits[0]
        return hits[0]
    from . import archive                 # 보관된 세션 — SSD 보관 폴더(꺼내기 전까지 읽기만)
    return archive.located(sid)


# ---------- 블록 정규화(실시간 스트림과 공유) ----------

def _clip(s, n=TEXT_MAX):
    if isinstance(s, str) and len(s) > n:
        return s[:n] + "\n…(%d자 더 있음 — 잘림)" % (len(s) - n), True
    return s, False


def norm_image(src, sink=None):
    """sink(dict)를 주면 base64 그림을 본문에 넣지 않고 sink 에 맡긴 뒤 열쇠(ref)만 돌려준다 —
    기록(history) 응답이 장당 수백 KB 의 base64 로 부풀지 않게. 화면은 /api/sessions/<sid>/img/<ref> 로 따로 받는다."""
    if not isinstance(src, dict):
        return {"type": "image", "omitted": True}
    if src.get("type") == "base64":
        data = src.get("data") or ""
        mt = src.get("media_type") or "image/png"
        if sink is not None and data:
            key = hashlib.sha1(data.encode("ascii", "replace")).hexdigest()[:24]
            sink[key] = (mt, data)
            return {"type": "image", "ref": key, "media_type": mt, "bytes": len(data) * 3 // 4}
        if len(data) > IMG_INLINE_MAX:
            return {"type": "image", "omitted": True, "media_type": mt, "bytes": len(data) * 3 // 4}
        return {"type": "image", "src": "data:%s;base64,%s" % (mt, data)}
    if src.get("type") == "url":
        return {"type": "image", "url": src.get("url")}
    return {"type": "image", "omitted": True}


def norm_blocks(content, sink=None):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    out = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        t = b.get("type")
        if t == "text":
            out.append({"type": "text", "text": b.get("text", "")})
        elif t in ("thinking", "redacted_thinking"):
            out.append({"type": "thinking", "text": b.get("thinking", "") or ""})
        elif t == "tool_use" or t == "server_tool_use":
            out.append({"type": "tool_use", "id": b.get("id"), "name": b.get("name"), "input": b.get("input") or {}})
        elif t == "tool_result" or (isinstance(t, str) and t.endswith("_tool_result")):
            c = b.get("content")
            parts = []
            if isinstance(c, str):
                txt, cut = _clip(c)
                parts.append({"type": "text", "text": txt})
            elif isinstance(c, list):
                for x in c:
                    if not isinstance(x, dict):
                        continue
                    if x.get("type") == "text":
                        txt, cut = _clip(x.get("text", ""))
                        parts.append({"type": "text", "text": txt})
                    elif x.get("type") == "image":
                        parts.append(norm_image(x.get("source"), sink))
                    else:
                        parts.append({"type": "text", "text": "[%s]" % x.get("type")})
            out.append({"type": "tool_result", "tool_use_id": b.get("tool_use_id"), "content": parts,
                        "is_error": bool(b.get("is_error"))})
        elif t == "image":
            out.append(norm_image(b.get("source"), sink))
        elif t == "document":
            src = b.get("source") or {}
            out.append({"type": "document", "title": b.get("title") or src.get("media_type") or "문서"})
        else:
            out.append({"type": "other", "kind": t})
    return out


def classify_user_text(blocks):
    """슬래시 명령·명령 출력 같은 특별한 사용자 메시지를 가린다."""
    if len(blocks) == 1 and blocks[0].get("type") == "text":
        t = blocks[0]["text"].lstrip()
        if t.startswith("<command-name>") or t.startswith("<command-message>"):
            return "command"
        if t.startswith("<local-command-stdout>") or t.startswith("<local-command-stderr>"):
            return "command_output"
        if t.startswith("[Request interrupted"):
            return "interrupted"
    return None


def norm_entry(o, sink=None):
    """기록 한 줄(또는 스트림의 user/assistant 메시지) → 화면 메시지. 보여 줄 것이 없으면 None.
    sink: norm_image 참고(기록 읽기 때만 — 실시간 스트림은 그대로 data: 주소)."""
    t = o.get("type")
    if o.get("isSidechain"):
        return None
    if t in ("user", "assistant"):
        if o.get("isMeta"):
            return None
        m = o.get("message") or {}
        blocks = norm_blocks(m.get("content"), sink)
        if not blocks:
            return None
        msg = {
            "uuid": o.get("uuid"),
            "role": t,
            "ts": o.get("timestamp"),
            "blocks": blocks,
            "ptu": o.get("parent_tool_use_id"),
        }
        if t == "assistant":
            msg["model"] = m.get("model")
            msg["mid"] = m.get("id")
        else:
            if o.get("isCompactSummary"):
                msg["kind"] = "compact_summary"
            else:
                k = classify_user_text(blocks)
                if k:
                    msg["kind"] = k
        return msg
    if t == "system":
        st = o.get("subtype")
        if st == "compact_boundary":
            return {"uuid": o.get("uuid"), "role": "system", "kind": "compact", "ts": o.get("timestamp"),
                    "blocks": [{"type": "text", "text": "대화가 요약(압축)되었습니다"}]}
        if st in ("api_error", "error"):
            txt = o.get("content") or o.get("error") or "API 오류"
            return {"uuid": o.get("uuid"), "role": "system", "kind": "error", "ts": o.get("timestamp"),
                    "blocks": [{"type": "text", "text": str(txt)[:2000]}]}
        if st == "local_command":
            return {"uuid": o.get("uuid"), "role": "system", "kind": "command_output", "ts": o.get("timestamp"),
                    "blocks": [{"type": "text", "text": str(o.get("content") or "")[:TEXT_MAX]}]}
    return None


# ---------- 파일 읽기 ----------

def _parse(path):
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime)
    with _lock:
        c = _parse_cache.get(path)
        if c and c[0] == key:
            return c[1]
    entries = {}
    order = []
    meta = {"title": "", "agent_name": "", "last_prompt": "", "cwd": "", "first_prompt": "", "cost": None}
    leaf = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            t = o.get("type")
            if t == "custom-title":
                meta["title"] = o.get("customTitle") or meta["title"]
            elif t == "agent-name":
                meta["agent_name"] = o.get("agentName") or meta["agent_name"]
            elif t == "last-prompt":
                meta["last_prompt"] = o.get("lastPrompt") or meta["last_prompt"]
            elif t == "cost-state":
                meta["cost"] = o.get("totalCostUSD")
            u = o.get("uuid")
            if not u or t not in ("user", "assistant", "system", "attachment"):
                continue
            if not meta["cwd"] and o.get("cwd"):
                meta["cwd"] = o["cwd"]
            if o.get("isSidechain"):
                continue
            entries[u] = o
            order.append(u)
            if t in ("user", "assistant", "system"):
                leaf = u
    chain = []
    seen = set()
    cur = leaf
    while cur and cur in entries and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        e = entries[cur]
        cur = e.get("parentUuid") or e.get("logicalParentUuid")
    chain.reverse()
    msgs = []
    imgs = {}
    for u in chain:
        m = norm_entry(entries[u], imgs)
        if m:
            msgs.append(m)
    for m in msgs:
        if m["role"] == "user" and not m.get("kind") and any(b["type"] == "text" for b in m["blocks"]):
            if not any(b["type"] == "tool_result" for b in m["blocks"]):
                meta["first_prompt"] = next(b["text"] for b in m["blocks"] if b["type"] == "text")[:300]
                break
    res = (msgs, meta, imgs)
    with _lock:
        _parse_cache[path] = (key, res)
        if len(_parse_cache) > 40:
            for k in list(_parse_cache.keys())[:10]:
                _parse_cache.pop(k, None)
    return res


def history(sid, cwd_hint=None, before=None, limit=250):
    path = find(sid, cwd_hint)
    if not path:
        return {"messages": [], "has_more": False, "start": 0, "found": False}
    msgs, meta, _ = _parse(path)
    end = len(msgs) if before is None else max(0, min(int(before), len(msgs)))
    start = max(0, end - limit)
    # 도구 호출과 결과가 쪼개지지 않게: 첫 메시지가 tool_result 뿐이면 한 칸 더 앞에서 시작
    while start > 0 and msgs[start]["role"] == "user" and all(b["type"] == "tool_result" for b in msgs[start]["blocks"]):
        start -= 1
    return {"messages": msgs[start:end], "has_more": start > 0, "start": start, "found": True,
            "meta": meta, "mtime": os.path.getmtime(path)}


def image(sid, key, cwd_hint=None):
    """기록 속 그림 하나 → (media_type, bytes). 없으면 None. 파싱 결과(캐시)에서 찾는다."""
    path = find(sid, cwd_hint)
    if not path:
        return None
    hit = _parse(path)[2].get(key)
    if not hit:
        return None
    try:
        return hit[0], base64.b64decode(hit[1])
    except (ValueError, TypeError):
        return None


def meta_of(sid, cwd_hint=None):
    path = find(sid, cwd_hint)
    if not path:
        return None
    _, meta, _ = _parse(path)
    d = dict(meta)
    d["mtime"] = os.path.getmtime(path)
    d["size"] = os.path.getsize(path)
    d["path"] = path
    return d


def _quick_meta(path):
    """목록용 — 머리·꼬리만 읽는다."""
    meta = {"cwd": "", "title": "", "last_prompt": "", "first_prompt": ""}
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(200_000)
        if size > 400_000:
            f.seek(size - 200_000)
            tail = f.read()
        else:
            tail = b""
    for chunk in (head, tail):
        for line in chunk.decode("utf-8", "replace").splitlines():
            if not line.startswith("{"):
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            t = o.get("type")
            if not meta["cwd"] and o.get("cwd"):
                meta["cwd"] = o["cwd"]
            if t == "custom-title" and o.get("customTitle"):
                meta["title"] = o["customTitle"]
            elif t == "agent-name" and o.get("agentName") and not meta["title"]:
                meta["title"] = o["agentName"]
            elif t == "last-prompt" and o.get("lastPrompt"):
                meta["last_prompt"] = o["lastPrompt"]
            elif t == "user" and not meta["first_prompt"] and not o.get("isMeta") and not o.get("isSidechain"):
                c = (o.get("message") or {}).get("content")
                if isinstance(c, str):
                    meta["first_prompt"] = c[:200]
                elif isinstance(c, list):
                    for b in c:
                        if isinstance(b, dict) and b.get("type") == "text" and not b.get("text", "").startswith("<"):
                            meta["first_prompt"] = b["text"][:200]
                            break
    return meta


def scan_all(limit=150, cwd=None):
    """~/.claude/projects 의 모든 대화(하위 에이전트 제외)를 최근 순으로."""
    pat = os.path.join(config.CLAUDE_PROJECTS, encode_cwd(cwd) if cwd else "*", "*.jsonl")
    files = []
    for p in glob.glob(pat):
        try:
            files.append((os.path.getmtime(p), p))
        except OSError:
            pass
    files.sort(reverse=True)
    out = []
    for mt, p in files[:limit]:
        sid = os.path.basename(p)[:-6]
        if len(sid) != 36:
            continue
        try:
            m = _quick_meta(p)
        except Exception:
            continue
        if not (m["first_prompt"] or m["last_prompt"] or m["title"]):
            continue
        _path_cache[sid] = p
        out.append({"id": sid, "mtime": mt, "size": os.path.getsize(p), **m})
    return out


def recently_written(sid, cwd_hint=None, within=90):
    p = find(sid, cwd_hint)
    if not p:
        return False
    return time.time() - os.path.getmtime(p) < within


def image_block_from_file(path, media_type):
    with open(path, "rb") as f:
        data = base64.b64encode(f.read()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}
