"""업무 지도 API — /api/tasks/* (로그인 필요, POST는 Bridge 공통 검사를 거친 뒤 여기로)."""
import hashlib
import json
import os

from . import store, taskconv, tasks, tasksync


class Err(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg


_find_cache = {}


def _session_path(sid):
    p = _find_cache.get(sid)
    if p and os.path.exists(p):
        return p
    p = taskconv.find(sid)
    if p:
        _find_cache[sid] = p
    return p


def fresh_map(board):
    """연결된 대화가 지난 분석 뒤에 자란 노드 → 늘어난 바이트."""
    out = {}
    for nid, n in board["nodes"].items():
        sizes = (n.get("analyzed") or {}).get("sizes", {})
        grown = 0
        for sid in n.get("sessions", []):
            p = _session_path(sid)
            if not p:
                continue
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            if sz > sizes.get(sid, 0):
                grown += sz - sizes.get(sid, 0)
        if grown:
            out[nid] = grown
    return out


def board_payload(since=None, fh=None):
    board = tasks.load()
    fresh = fresh_map(board)
    q = tasksync.queue_state()
    busy_nodes = sorted(set([k for k in q["busy"] if not k.startswith("sid:")] + [p["node"] for p in q["pending"]]))
    fhash = hashlib.md5(json.dumps([sorted(fresh), busy_nodes]).encode()).hexdigest()[:8]
    if since not in (None, "") and str(board["rev"]) == str(since) and fh == fhash:
        return {"rev": board["rev"], "same": True}
    return {"rev": board["rev"], "nodes": board["nodes"], "edges": board["edges"], "agg": tasks.rollup(board),
            "ready": tasks.ready_nodes(board), "fresh": fresh, "fh": fhash, "busy": busy_nodes,
            "settings": tasks.settings(board), "sidx": tasks.session_index(board), "updated": board.get("updated")}


def session_meta(ids):
    out = {}
    for sid in ids:
        p = _session_path(sid)
        info = taskconv.session_info(p) if p else None
        bs = store.session(sid)
        if info is None and not bs:
            out[sid] = None
            continue
        info = info or {"id": sid}
        if bs:
            info["bridge"] = True
            info["title"] = bs.get("title") or info.get("title")
            info["backend"] = bs.get("backend")
        out[sid] = info
    return out


def for_session(sid):
    board = tasks.load()
    agg = tasks.rollup(board)
    nodes = []
    for nid in tasks.nodes_for_session(board, sid):
        n = board["nodes"][nid]
        nodes.append({"id": nid, "title": n["title"], "path": tasks.path_titles(board, nid), "status": agg[nid]["status"],
                      "pct": agg[nid]["pct"], "children": agg[nid]["children"], "done": agg[nid]["done"],
                      "leaves": agg[nid]["leaves"], "root": (tasks.ancestors(board, nid) or [nid])[-1]})
    return {"nodes": nodes, "placement": tasksync.placements().get(sid), "jobs": tasksync.list_jobs(sid=sid, n=8),
            "settings": tasks.settings(board)}


def get(path, q):
    if path == "/api/tasks/board":
        return board_payload(q.get("since"), q.get("fh"))
    if path == "/api/tasks/history":
        return tasks.history(int(q.get("n") or 60))
    if path == "/api/tasks/jobs":
        return tasksync.list_jobs(q.get("node") or None, q.get("sid") or None, int(q.get("n") or 30))
    if path == "/api/tasks/job":
        j = tasksync.get(q.get("id") or "")
        if not j:
            raise Err(404, "작업 기록이 없습니다")
        j.pop("trace", None)
        return j
    if path == "/api/tasks/for-session":
        return for_session(q.get("sid") or "")
    if path == "/api/tasks/session-meta":
        return session_meta([x for x in (q.get("ids") or "").split(",") if x][:50])
    if path == "/api/tasks/sessions":
        if q.get("cwd"):
            return taskconv.sessions_for_cwd(q["cwd"], limit=int(q.get("limit") or 50))
        return taskconv.list_sessions(q.get("project") or None, q.get("temp") == "1", int(q.get("limit") or 80), q.get("q"))
    if path == "/api/tasks/projects":
        return taskconv.list_projects()
    if path == "/api/tasks/transcript":
        t = taskconv.transcript(q.get("id") or "", max_chars=int(q.get("chars") or 60000), since_size=int(q.get("since") or 0))
        if not t:
            raise Err(404, "대화 기록이 없습니다")
        return t
    if path == "/api/tasks/queue":
        return tasksync.queue_state()
    raise Err(404, "없는 경로입니다")


def post(path, b):
    try:
        if path == "/api/tasks/ops":
            src = "web" if not b.get("src") else "web:" + str(b["src"])[:20]
            return tasks.apply(b.get("ops") or [], src=src, note=b.get("note"), lenient=bool(b.get("lenient")))
        if path == "/api/tasks/undo":
            return tasks.undo(src="web")
        if path == "/api/tasks/run":
            return tasksync.run(b.get("node") or "", b.get("kind") or "sync", bool(b.get("apply")))
        if path == "/api/tasks/prompt":
            return tasksync.prompt(b.get("node") or "", b.get("text") or "", b.get("focus"))
        if path == "/api/tasks/place":
            return tasksync.place(b.get("sid") or "")
        if path == "/api/tasks/job/apply":
            return tasksync.apply_selected(b.get("id") or "", b.get("indexes") or [])
        if path == "/api/tasks/job/dismiss":
            return tasksync.dismiss(b.get("id") or "")
        if path == "/api/tasks/job/revert":
            return tasksync.revert(b.get("id") or "")
        if path == "/api/tasks/settings":
            op = {"op": "settings"}
            for k, v in b.items():
                if k in tasks.DEFAULT_SETTINGS:
                    op[k] = int(v) if k == "min_interval" else bool(v)
            tasks.apply([op], src="web", note="자동화 설정 바꿈")
            return tasks.settings()
    except tasks.OpError as e:
        raise Err(400, str(e))
    raise Err(404, "없는 경로입니다")
