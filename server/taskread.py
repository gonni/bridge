"""업무 지도용 대화 읽기 — 「여기까지 읽음」 위치 뒤에 새로 오간 글만 꺼낸다(모델은 부르지 않음).

대화 기록 파일은 도구 출력 때문에 수백 MB까지 커지지만 사람·도우미가 쓴 글은 몇만 자뿐이다. 그래서 파일마다
글이 적힌 줄의 위치 목록(글 목록)을 만들어 두고, 파일이 늘어나면 늘어난 부분만 훑는다. 읽을 때는 그 줄들만 찾아 읽는다.
  글 목록   tasks/text_index.json   {경로: {size, entry, ents: [[줄 위치, 0=사람 1=도우미, 글자 수, 시각], …]}}
  읽은 위치 board.json 노드의 analyzed.sizes {세션: 바이트} — 그 노드(와 하위)에 반영한 데까지
"""
import json
import os
import re
import threading
import time

from . import digest, sumup, taskconv, tasks

INDEX_FILE = os.path.join(tasks.STATE_DIR, "text_index.json")
KEEP_DAYS = 45               # 이보다 오래 손대지 않은 파일의 글 목록은 저장하지 않는다(필요하면 다시 만든다)
_SAY = re.compile(rb'"type":\s*"(?:user|assistant)"')
_TOOL = re.compile(rb'"type":\s*"tool_result"')
_TEXT = re.compile(rb'"type":\s*"text"')
_AUTO = ("<task-notification", "<scheduled-task", "<bash-input>", "<bash-stdout>", "[Orca:")   # 사람이 쓴 글이 아닌 것

_idx = None
_dirty = False
_lock = threading.Lock()
_file_locks = {}


def _index():
    global _idx
    if _idx is None:
        try:
            with open(INDEX_FILE, encoding="utf-8") as f:
                _idx = json.load(f)
        except (OSError, ValueError):
            _idx = {}
    return _idx


def save_index():
    global _dirty
    with _lock:
        if not _dirty:
            return
        cut = time.time() - KEEP_DAYS * 86400
        data = {p: r for p, r in _index().items() if r.get("mtime", 0) >= cut}
        _dirty = False
    tmp = INDEX_FILE + ".tmp"
    os.makedirs(tasks.STATE_DIR, exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, INDEX_FILE)


def _parse(raw):
    """(0 사람 | 1 도우미, 글, 시각) — 글이 없는 줄이면 None."""
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("isCompactSummary"):
        return None
    u = taskconv._user_text(d)
    if u is not None:
        if u.startswith(_AUTO):
            return None
        u = sumup.clean_user(u)
        return (0, u, digest._epoch(d.get("timestamp"))) if u else None
    a = taskconv._assistant_text(d)
    return (1, a, digest._epoch(d.get("timestamp"))) if a else None


def index(path, cached_only=False):
    """글 목록을 최신으로. cached_only면 만들어 둔 것이 없을 때 None(처음 훑기는 오래 걸릴 수 있어서)."""
    global _dirty
    st = os.stat(path)
    with _lock:
        rec = _index().get(path)
        flock = _file_locks.setdefault(path, threading.Lock())
    if rec and rec["size"] == st.st_size or (not rec and cached_only):
        return rec
    with flock:
        with _lock:
            rec = _index().get(path)
        if rec and rec["size"] == st.st_size:
            return rec
        if not rec or st.st_size < rec["size"]:      # 처음이거나 파일이 새로 쓰였다
            rec = {"size": 0, "mtime": 0, "entry": "", "ents": []}
        else:
            rec = dict(rec, ents=list(rec["ents"]))
        with open(path, "rb") as f:
            f.seek(rec["size"])
            off = rec["size"]
            for raw in f:
                if not raw.endswith(b"\n"):
                    break                            # 아직 다 적히지 않은 줄 — 다음에 읽는다
                pos, off = off, off + len(raw)
                if not rec["entry"] and b'"entrypoint"' in raw:
                    try:
                        rec["entry"] = json.loads(raw).get("entrypoint") or ""
                    except (ValueError, AttributeError):
                        pass
                if not _SAY.search(raw) or _TOOL.search(raw):
                    continue
                if b'"assistant"' in raw and b'"user"' not in raw and not _TEXT.search(raw):
                    continue                         # 도구 호출·생각만 있는 줄
                got = _parse(raw)
                if got:
                    rec["ents"].append([pos, got[0], len(got[1]), got[2]])
        rec["size"], rec["mtime"] = off, st.st_mtime
        with _lock:
            _index()[path] = rec
            _dirty = True
        return rec


def new_since(rec, pos):
    """읽은 위치 뒤의 글: {turns: 새 질의 수, chars: 글자 수, last: 마지막 글 시각}"""
    ents = [e for e in rec["ents"] if e[0] >= pos]
    return {"turns": sum(1 for e in ents if e[1] == 0), "chars": sum(e[2] for e in ents), "last": ents[-1][3] if ents else 0}


def turns(path, pos=0):
    """읽은 위치 뒤에 오간 턴 [{t, q, a: [글]}]. 앞 턴의 답이 이어진 것이면 첫 항목의 q는 None이고 prev_q에 그 질의가 있다."""
    rec = index(path)
    out, before = [], None
    with open(path, "rb") as f:
        for off, who, _n, ep in rec["ents"]:
            if off < pos:
                if who == 0:
                    before = off
                continue
            f.seek(off)
            got = _parse(f.readline())
            if not got:
                continue
            if who == 0:
                out.append({"t": ep, "q": got[1], "a": []})
                continue
            if not out:
                out.append({"t": ep, "q": None, "a": []})
            out[-1]["a"].append(got[1])
        if out and out[0]["q"] is None and before is not None:
            f.seek(before)
            got = _parse(f.readline())
            if got:
                out[0]["prev_q"] = got[1]
    return out, rec["size"]


# ---------------------------------------------------------------- 노드의 읽은 위치

def positions(board, nid):
    """이 노드와 하위 노드에 반영해 둔 위치 {세션: 바이트} — 여러 곳에 있으면 가장 뒤."""
    out = {}
    for x in [nid] + tasks.descendants(board, nid):
        for sid, sz in ((board["nodes"][x].get("analyzed") or {}).get("sizes") or {}).items():
            out[sid] = max(out.get(sid, 0), sz or 0)
    return out


def linked(board, nid):
    """이 노드와 하위 노드에 연결된 세션(순서 유지, 겹침 없음)."""
    out = []
    for x in [nid] + tasks.descendants(board, nid):
        out.extend(board["nodes"][x].get("sessions") or [])
    return list(dict.fromkeys(out))


def mark(nid, sizes, src):
    """여기까지 읽음 — 노드 자신과, 그 세션이 연결된 하위 노드에도 적어 같은 글을 두 번 읽지 않게 한다."""
    board = tasks.load()
    if nid not in board["nodes"]:
        return
    ops = [{"op": "analyzed", "id": nid, "sizes": sizes}]
    for x in tasks.descendants(board, nid):
        mine = {s: sizes[s] for s in board["nodes"][x].get("sessions") or [] if s in sizes}
        if mine:
            ops.append({"op": "analyzed", "id": x, "sizes": mine})
    tasks.apply(ops, src=src)


def repair():
    """한 번만: 예전에는 동기화할 때마다 그때 읽은 대화(최대 4개)의 위치만 남기고 나머지를 지웠다.
    위치가 사라진 대화는 그 노드를 마지막으로 읽은 때까지 읽은 것으로 되살린다 — 안 그러면 옛 대화를 처음부터 다시 읽는다."""
    board = tasks.load()
    if board.get("reads_v", 0) >= 2:
        return 0
    fill = {}
    for nid, n in board["nodes"].items():
        an = n.get("analyzed") or {}
        if not an.get("t"):
            continue
        t = time.mktime(time.strptime(an["t"], "%Y-%m-%dT%H:%M:%S"))
        for sid in n.get("sessions") or []:
            if sid in (an.get("sizes") or {}):
                continue
            path = taskconv.find(sid)
            if not path:
                continue
            if os.path.getmtime(path) <= t:
                fill.setdefault(nid, {})[sid] = os.path.getsize(path)
                continue
            rec = index(path)
            later = [e[0] for e in rec["ents"] if e[3] > t]
            fill.setdefault(nid, {})[sid] = later[0] if later else rec["size"]
    return tasks.fill_positions(fill)


def warm():
    """서버가 뜰 때 한 번: 위치 되살리기 + 연결된 대화의 글 목록 미리 만들기."""
    n = repair()
    if n:
        print("업무 지도: 읽은 위치 %d개를 되살림" % n, flush=True)
    board = tasks.load()
    for sid in tasks.session_index(board):
        path = taskconv.find(sid)
        if path:
            try:
                index(path)
            except OSError:
                pass
    save_index()
