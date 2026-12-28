"""업무 지도 저장소 — 노드 트리 + 형제 사이 연결선, JSON 파일 하나(~/bridge-data/tasks/board.json).

Bridge 서버(화면·자동 동기화)와 명령줄 도구(tb)가 같은 파일을 함께 쓴다. 쓰기는 fcntl 잠금 안에서
「읽기 → 바꾸기 → 임시 파일 → 이름 바꾸기」로 하고, 바꾸기 직전 판을 snap/에 남겨 되돌릴 수 있다.

노드:  id, parent(None = 맨 위 업무), title, detail, status, tags, projects, sessions,
       log[{t, text, src}], order, created, updated, analyzed{t, sizes{sid: 바이트}},
       flow{t, skip[sid]} — 「현행화」로 대화를 골라 맞춘 업무(뒤로는 새로 오간 글만 이어서 반영), skip = 고르지 않은 대화
연결선: {from, to} — 같은 부모 아래 형제끼리만. from이 끝나야 to를 시작한다(순차).
       선이 없는 형제끼리는 병렬로 본다.
"""
import fcntl
import json
import os
import random
import re
import string
import time
from contextlib import contextmanager

from . import config

STATE_DIR = os.environ.get("TASKBOARD_STATE") or os.path.join(config.DATA, "tasks")
BOARD = os.path.join(STATE_DIR, "board.json")
LOCK = os.path.join(STATE_DIR, "board.lock")
HISTORY = os.path.join(STATE_DIR, "history.jsonl")
SNAP_DIR = os.path.join(STATE_DIR, "snap")
SNAP_KEEP = 300

STATUSES = ("todo", "doing", "blocked", "done", "drop")
STATUS_KO = {"todo": "대기", "doing": "진행", "blocked": "막힘", "done": "완료", "drop": "보류"}
# 사람이 한국어로 적어도 받아 준다
STATUS_ALIAS = {v: k for k, v in STATUS_KO.items()}
STATUS_ALIAS.update({"취소": "drop", "중단": "drop", "대기중": "todo", "진행중": "doing", "끝": "done"})

NODE_FIELDS = ("title", "detail", "status", "tags", "due")


class OpError(Exception):
    pass


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# 자동 동기화 설정(화면 「업무 지도」 머리줄에서 바꾼다)
DEFAULT_SETTINGS = {
    "auto_place": True,     # Bridge 새 대화의 첫 턴 뒤 Qwen이 업무 자리를 정함(연결·새 업무·무시)
    "auto_sync": True,      # 업무에 연결된 대화의 턴이 끝나면 Qwen이 진행 상황을 반영
    "auto_apply": True,     # 끄면 변경안만 만들고 사람이 골라 적용
    "auto_build": True,     # 업무를 새로 등록하면 Qwen이 하위 그래프를 짬
    "min_interval": 180,    # 같은 노드 동기화 사이 최소 간격(초)
}


def _empty():
    return {"version": 1, "rev": 0, "nodes": {}, "edges": [], "settings": dict(DEFAULT_SETTINGS)}


def _ensure_dirs():
    os.makedirs(SNAP_DIR, exist_ok=True)


@contextmanager
def _locked():
    _ensure_dirs()
    with open(LOCK, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def load():
    try:
        with open(BOARD, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return _empty()


def board_mtime():
    try:
        return os.stat(BOARD).st_mtime
    except FileNotFoundError:
        return 0.0


def _write(board):
    tmp = BOARD + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(board, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, BOARD)


def _snapshot(board):
    path = os.path.join(SNAP_DIR, "%06d.json" % board["rev"])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(board, f, ensure_ascii=False)
    snaps = sorted(os.listdir(SNAP_DIR))
    for old in snaps[:-SNAP_KEEP]:
        try:
            os.remove(os.path.join(SNAP_DIR, old))
        except OSError:
            pass


def _history(entry):
    with open(HISTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def norm_status(s):
    if s is None:
        return None
    s = str(s).strip()
    s = STATUS_ALIAS.get(s, s).lower()
    if s not in STATUSES:
        raise OpError("상태는 %s 중 하나: %r" % ("/".join(STATUSES), s))
    return s


_ID_RE = re.compile(r"[^0-9A-Za-z가-힣_\-]+")


def _new_id(board, want=None):
    if want:
        base = _ID_RE.sub("-", str(want)).strip("-")[:40] or None
        if base:
            cand, n = base, 2
            while cand in board["nodes"]:
                cand = "%s-%d" % (base, n)
                n += 1
            return cand
    while True:
        cand = "n" + "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(5))
        if cand not in board["nodes"]:
            return cand


def children(board, pid):
    kids = [n for n in board["nodes"].values() if n.get("parent") == pid]
    kids.sort(key=lambda n: (n.get("order", 0), n.get("created", "")))
    return kids


def descendants(board, nid):
    out, stack = [], [nid]
    while stack:
        cur = stack.pop()
        for k in children(board, cur):
            out.append(k["id"])
            stack.append(k["id"])
    return out


def ancestors(board, nid):
    out = []
    cur = board["nodes"].get(nid, {}).get("parent")
    while cur:
        out.append(cur)
        cur = board["nodes"].get(cur, {}).get("parent")
    return out


def _would_cycle(board, a, b):
    """a → b를 더하면 순환이 생기는가(b에서 a로 이미 갈 수 있는가)."""
    nxt = {}
    for e in board["edges"]:
        nxt.setdefault(e["from"], []).append(e["to"])
    seen, stack = set(), [b]
    while stack:
        cur = stack.pop()
        if cur == a:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(nxt.get(cur, []))
    return False


def _list(v):
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return [x for x in v if x not in (None, "")]
    return [v]


class _Ctx:
    def __init__(self, board, src):
        self.board = board
        self.src = src
        self.refs = {}
        self.changed = []

    def rid(self, x, must=True):
        if x is None:
            return None
        x = self.refs.get(x, x)
        if must and x not in self.board["nodes"]:
            raise OpError("없는 노드: %r" % x)
        return x


def _touch(n):
    n["updated"] = now()


def _add_edge(ctx, a, b):
    bd = ctx.board
    if a == b:
        raise OpError("자기 자신에게 연결할 수 없음: %s" % a)
    na, nb = bd["nodes"][a], bd["nodes"][b]
    if na.get("parent") != nb.get("parent"):
        raise OpError("연결선은 같은 부모 아래 형제끼리만: %s(%s) → %s(%s)"
                      % (a, na.get("parent"), b, nb.get("parent")))
    if any(e["from"] == a and e["to"] == b for e in bd["edges"]):
        return
    if _would_cycle(bd, a, b):
        raise OpError("순환이 생김: %s → %s" % (a, b))
    bd["edges"].append({"from": a, "to": b})


def _apply_one(ctx, op):
    bd = ctx.board
    kind = op.get("op")
    if kind == "add":
        parent = ctx.rid(op.get("parent")) if op.get("parent") else None
        title = (op.get("title") or "").strip()
        if not title:
            raise OpError("add: title 필요")
        nid = _new_id(bd, op.get("id"))
        sibs = children(bd, parent)
        node = {
            "id": nid, "parent": parent, "title": title,
            "detail": op.get("detail") or "",
            "status": norm_status(op.get("status")) or "todo",
            "tags": _list(op.get("tags")),
            "due": op.get("due") or "",
            "projects": _list(op.get("projects")),
            "sessions": _list(op.get("sessions")),
            "log": [],
            "order": (max([s.get("order", 0) for s in sibs]) + 1) if sibs else 0,
            "created": now(), "updated": now(),
        }
        bd["nodes"][nid] = node
        for key in ("ref", "id"):
            if op.get(key):
                ctx.refs[op[key]] = nid
        for a in _list(op.get("after")):
            _add_edge(ctx, ctx.rid(a), nid)
        for b in _list(op.get("before")):
            _add_edge(ctx, nid, ctx.rid(b))
        if op.get("note"):
            node["log"].append({"t": now(), "text": op["note"], "src": ctx.src})
        ctx.changed.append(nid)
        return nid

    nid = ctx.rid(op.get("id")) if kind not in ("edge", "unedge", "settings") else None
    node = bd["nodes"].get(nid) if nid else None

    if kind in ("update", "status"):
        for f in NODE_FIELDS:
            if f in op and op[f] is not None:
                if f == "status":
                    old = node.get("status")
                    node["status"] = norm_status(op["status"])
                    if old != node["status"]:
                        node["log"].append({"t": now(), "src": ctx.src,
                                            "text": "상태 %s → %s%s" % (STATUS_KO.get(old, old), STATUS_KO[node["status"]],
                                                                       (": " + op["note"]) if op.get("note") else "")})
                elif f == "tags":
                    node["tags"] = _list(op["tags"])
                else:
                    node[f] = op[f]
        if op.get("note") and "status" not in op:
            node["log"].append({"t": now(), "text": op["note"], "src": ctx.src})
        _touch(node)
    elif kind == "log":
        text = (op.get("text") or "").strip()
        if not text:
            raise OpError("log: text 필요")
        node["log"].append({"t": op.get("t") or now(), "text": text, "src": op.get("src") or ctx.src})
        _touch(node)
    elif kind in ("link", "unlink"):
        for key, field in (("session", "sessions"), ("project", "projects")):
            for v in _list(op.get(key)):
                cur = node.setdefault(field, [])
                if kind == "link" and v not in cur:
                    cur.append(v)
                elif kind == "unlink" and v in cur:
                    cur.remove(v)
                if key == "session" and node.get("flow"):      # 끊은 대화는 폴더를 따라 다시 읽지 않는다
                    sk = node["flow"].setdefault("skip", [])
                    if kind == "unlink" and v not in sk:
                        sk.append(v)
                    elif kind == "link" and v in sk:
                        sk.remove(v)
        _touch(node)
    elif kind in ("edge", "unedge"):
        a, b = ctx.rid(op.get("from")), ctx.rid(op.get("to"))
        if kind == "edge":
            _add_edge(ctx, a, b)
        else:
            bd["edges"] = [e for e in bd["edges"] if not (e["from"] == a and e["to"] == b)]
        ctx.changed.extend([a, b])
        return None
    elif kind == "move":
        parent = ctx.rid(op.get("parent")) if op.get("parent") else None
        if parent == nid or (parent and nid in ancestors(bd, parent)):
            raise OpError("자기 아래로 옮길 수 없음")
        node["parent"] = parent
        bd["edges"] = [e for e in bd["edges"] if nid not in (e["from"], e["to"])]
        sibs = children(bd, parent)
        node["order"] = (max([s.get("order", 0) for s in sibs if s["id"] != nid] or [-1]) + 1)
        _touch(node)
    elif kind == "reorder":
        node["order"] = float(op.get("order", 0))
    elif kind == "remove":
        gone = set([nid] + descendants(bd, nid))
        for g in gone:
            bd["nodes"].pop(g, None)
        bd["edges"] = [e for e in bd["edges"] if e["from"] not in gone and e["to"] not in gone]
    elif kind == "analyzed":     # 이번에 읽은 대화의 위치만 바꾼다 — 예전엔 통째로 갈아 끼워, 이번에 안 읽은 대화의 위치가 사라졌다
        node["analyzed"] = {"t": now(), "sizes": {**((node.get("analyzed") or {}).get("sizes") or {}), **(op.get("sizes") or {})}}
    elif kind == "flow":
        node["flow"] = {"t": (node.get("flow") or {}).get("t") or now(), "skip": _list(op.get("skip"))}
    elif kind == "settings":
        s = bd.setdefault("settings", dict(DEFAULT_SETTINGS))
        for k in DEFAULT_SETTINGS:
            if k in op:
                s[k] = op[k]
        return None
    else:
        raise OpError("모르는 op: %r" % kind)
    ctx.changed.append(nid)
    return nid


def apply(ops, src="web", note=None, lenient=False):
    """ops를 한 번에(원자적으로) 적용. 하나라도 틀리면 아무것도 바꾸지 않는다.
    lenient=True면 틀린 op만 건너뛰고 나머지를 적용한다(skipped에 사유).
    돌려주는 값: {rev, refs, changed, skipped}"""
    if isinstance(ops, dict):
        ops = [ops]
    with _locked():
        board = load()
        before = json.loads(json.dumps(board))
        ctx = _Ctx(board, src)
        results, skipped = [], []
        for i, op in enumerate(ops):
            try:
                try:
                    results.append(_apply_one(ctx, op))
                except (KeyError, TypeError, AttributeError) as e:
                    raise OpError("값이 맞지 않음 %s" % e)
            except OpError as e:
                msg = "%d번째 op(%s): %s" % (i + 1, op.get("op"), e)
                if not lenient:
                    raise OpError(msg)
                skipped.append(msg)
                results.append(None)
        if ops and all(o.get("op") == "analyzed" for o in ops):
            # 「여기까지 읽음」 표시만 — 판 번호·되돌리기 기록을 늘리지 않는다(자동 적용을 정확히 되돌리려고)
            _write(board)
            return {"rev": board["rev"], "refs": {}, "changed": [], "results": results, "skipped": skipped}
        if not ctx.changed and not any(o.get("op") in ("remove", "settings") for o in ops):
            return {"rev": board["rev"], "refs": ctx.refs, "changed": [], "results": results, "skipped": skipped}
        _snapshot(before)
        board["rev"] = before["rev"] + 1
        board.pop("undo_base", None)
        board["updated"] = now()
        _write(board)
        _history({"rev": board["rev"], "t": now(), "src": src, "note": note,
                  "ops": [_short(o) for o in ops][:50]})
        return {"rev": board["rev"], "refs": ctx.refs, "changed": sorted(set(c for c in ctx.changed if c)),
                "results": results, "skipped": skipped}


def fill_positions(fill):
    """{노드: {세션: 바이트}} — 비어 있는 읽은 위치만 채운다(판 번호·읽은 때는 그대로). 한 번 하면 다시 하지 않게 표시한다."""
    n = 0
    with _locked():
        board = load()
        for nid, sizes in fill.items():
            an = (board["nodes"].get(nid) or {}).get("analyzed")
            if not an:
                continue
            cur = an.setdefault("sizes", {})
            for sid, sz in sizes.items():
                if sid not in cur:
                    cur[sid] = sz
                    n += 1
        board["reads_v"] = 2
        _write(board)
    return n


def _short(op):
    o = {k: v for k, v in op.items() if k not in ("detail",)}
    for k, v in list(o.items()):
        if isinstance(v, str) and len(v) > 120:
            o[k] = v[:120] + "…"
    return o


def undo(src="web"):
    """마지막 변경 하나를 되돌린다. 연달아 부르면 한 단계씩 더 앞 판으로 간다.
    되돌리기도 새 판(rev)으로 남으므로 「되돌리기를 되돌리기」도 된다."""
    with _locked():
        board = load()
        base = board.get("undo_base", board["rev"])  # 지금 내용이 실제로 어느 판과 같은가
        path = os.path.join(SNAP_DIR, "%06d.json" % (base - 1))
        if base <= 0 or not os.path.exists(path):
            raise OpError("되돌릴 판이 없음")
        with open(path, encoding="utf-8") as f:
            prev = json.load(f)
        _snapshot(board)
        prev["rev"] = board["rev"] + 1
        prev["undo_base"] = base - 1
        if board.get("reads_v"):
            prev["reads_v"] = board["reads_v"]
        prev["updated"] = now()
        _write(prev)
        _history({"rev": prev["rev"], "t": now(), "src": src, "note": "되돌리기 → 판 %d 내용" % (base - 1)})
        return {"rev": prev["rev"]}


def history(n=50):
    try:
        with open(HISTORY, encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except FileNotFoundError:
        return []
    out = []
    for l in reversed(lines):
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out


# ── 집계: 하위 노드가 있으면 진척·표시 상태를 아래에서 올려 계산 ──

def rollup(board):
    nodes = board["nodes"]
    kids = {}
    for n in nodes.values():
        kids.setdefault(n.get("parent"), []).append(n["id"])
    memo = {}

    def go(nid):
        if nid in memo:
            return memo[nid]
        n = nodes[nid]
        ks = kids.get(nid, [])
        if not ks:
            st = n.get("status", "todo")
            r = {"leaves": 0 if st == "drop" else 1, "done": 1 if st == "done" else 0,
                 "doing": 1 if st == "doing" else 0, "blocked": 1 if st == "blocked" else 0,
                 "status": st, "children": 0}
        else:
            r = {"leaves": 0, "done": 0, "doing": 0, "blocked": 0, "children": len(ks)}
            for k in ks:
                c = go(k)
                for f in ("leaves", "done", "doing", "blocked"):
                    r[f] += c[f]
            own = n.get("status", "todo")
            if own in ("drop", "blocked"):
                st = own
            elif r["leaves"] and r["done"] == r["leaves"]:
                st = "done"
            elif r["blocked"]:
                st = "blocked"
            elif r["doing"] or r["done"] or own in ("doing", "done"):
                st = "doing"
            else:
                st = "todo"
            r["status"] = st
        r["pct"] = round(100.0 * r["done"] / r["leaves"]) if r["leaves"] else (100 if r["status"] == "done" else 0)
        memo[nid] = r
        return r

    for nid in nodes:
        go(nid)
    return memo


def ready_nodes(board):
    """선행 단계가 모두 끝났는데 아직 시작하지 않은 잎 노드 — 「지금 할 수 있는 일」."""
    agg = rollup(board)
    prev = {}
    for e in board["edges"]:
        prev.setdefault(e["to"], []).append(e["from"])
    out = []
    for nid, n in board["nodes"].items():
        if agg[nid]["children"] or n.get("status") != "todo":
            continue
        chain_ok = True
        cur = nid
        while cur and chain_ok:  # 자기와 조상들의 선행 조건을 모두 본다
            for p in prev.get(cur, []):
                if agg[p]["status"] not in ("done", "drop"):
                    chain_ok = False
                    break
            cur = board["nodes"][cur].get("parent")
        if chain_ok:
            out.append(nid)
    return out


def settings(board=None):
    board = board or load()
    s = dict(DEFAULT_SETTINGS)
    s.update(board.get("settings") or {})
    return s


def nodes_for_session(board, sid):
    """이 세션이 직접 연결된 노드들."""
    return [nid for nid, n in board["nodes"].items() if sid in (n.get("sessions") or [])]


def session_index(board):
    out = {}
    for nid, n in board["nodes"].items():
        for s in n.get("sessions") or []:
            out.setdefault(s, []).append(nid)
    return out


def path_titles(board, nid):
    return [board["nodes"][a]["title"] for a in reversed(ancestors(board, nid))] + [board["nodes"][nid]["title"]]
