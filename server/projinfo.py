"""프로젝트 창(12-23) — 할 일 · 기획 문서 · 추가 개발 예정 · 만든 문서 · 공개 주소를 한 번에 모은다.

사람이 적는 것(할 일·추가 개발 예정·메모·기획 문서 지정·고정 주소)은 store의 프로젝트 칸에 있고,
여기서는 그것에 더해 저절로 찾을 수 있는 것을 붙인다:
  - 업무 지도에서 이 프로젝트(폴더·세션)에 연결된 끝나지 않은 업무
  - 기획 문서 후보: 프로젝트 뿌리와 docs/·plan/ 같은 폴더의 문서 파일
  - 대화에서 만든 파일: 이 프로젝트 세션의 대화 기록에서 Write·NotebookEdit 도구가 쓴 경로
  - 대화에 나온 공개 주소: links.py가 모은 URL 중 내부망·localhost가 아닌 것
  - Bridge 공유 링크: 이 프로젝트 폴더 안 파일로 만든 열쇠 주소(preview.file_links)
대화 기록은 links.py·usage.py처럼 파일마다 읽은 위치를 기억해 늘어난 부분만 읽는다.
"""
import ipaddress
import json
import os
import re
import threading
import time
import urllib.parse
import uuid

from . import links, preview, store, tasks, transcript

_lock = threading.Lock()
_files = {}   # 대화 기록 path -> {"ino", "off", "paths": {path: {"first", "last", "n"}}, "html": {도구 입력에 나온 HTML 경로: 처음 나온 때}}

DOC_EXT = {".md", ".markdown", ".txt", ".html", ".htm", ".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".csv", ".rst", ".adoc", ".org", ".hwp", ".hwpx", ".key", ".pages"}
PLAN_DIRS = {"docs", "doc", "plan", "plans", "planning", "spec", "specs", "design", "notes", "wiki", "기획", "문서"}
PLAN_WORDS = re.compile(r"기획|계획|설계|명세|로드맵|요구|plan|spec|design|roadmap|prd|proposal|architecture|readme|todo|backlog|brief|concept|gdd", re.I)
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".cache", "target", ".idea", ".vscode", "vendor", "Library"}
HTML_PATH = re.compile(r"[^\s\"'`<>()\[\]{}=,;:|*]{1,240}\.html?\b", re.I)
MAX_TODOS = 500
MAX_LINKS = 200


# ---------- 화면이 보낸 칸 다듬기 ----------

def clean_fields(b):
    """POST /api/projects/<pid> 본문 중 새 칸(group·todos·roadmap·plan_docs·links)을 다듬는다. 잘못된 칸은 뺀다."""
    out = {}
    if "group" in b:
        g = b.get("group")
        out["group"] = g if isinstance(g, str) and len(g) <= 40 else ""
    if "roadmap" in b and isinstance(b.get("roadmap"), str):
        out["roadmap"] = b["roadmap"][:100000]
    if "todos" in b and isinstance(b.get("todos"), list):
        todos = []
        for x in b["todos"][:MAX_TODOS]:
            if not isinstance(x, dict) or not str(x.get("text") or "").strip():
                continue
            todos.append({"id": str(x.get("id") or uuid.uuid4().hex[:10])[:20], "text": str(x["text"]).strip()[:2000],
                          "done": bool(x.get("done")), "created": float(x.get("created") or time.time()),
                          "done_at": float(x.get("done_at") or 0) if x.get("done") else 0})
        out["todos"] = todos
    if "plan_docs" in b and isinstance(b.get("plan_docs"), list):
        seen, docs = set(), []
        for x in b["plan_docs"][:100]:
            x = str(x or "").strip()
            if x and x not in seen and len(x) < 1000:
                seen.add(x)
                docs.append(x)
        out["plan_docs"] = docs
    if "links" in b and isinstance(b.get("links"), list):
        ls = []
        for x in b["links"][:MAX_LINKS]:
            if not isinstance(x, dict):
                continue
            u = str(x.get("url") or "").strip()
            if not re.match(r"^https?://\S+$", u, re.I) or len(u) > 2000:
                continue
            ls.append({"url": u, "label": str(x.get("label") or "").strip()[:200]})
        out["links"] = ls
    return out


# ---------- 업무 지도 ----------

def _ts(v):
    try:
        return time.mktime(time.strptime(v[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return 0

def _tasks(p, sids):
    try:
        board = tasks.load()
    except Exception:
        return {"items": [], "done": 0, "total": 0}
    nodes = board.get("nodes") or {}
    mine = [n for n in nodes.values() if p["path"] in (n.get("projects") or []) or sids & set(n.get("sessions") or [])]
    ids = {n["id"] for n in mine}
    rank = {"doing": 0, "blocked": 1, "todo": 2}
    open_ = [n for n in mine if n.get("status") in rank]
    # 이 프로젝트에 연결된 노드의 하위 노드도 함께(위쪽 업무만 연결해 두는 경우가 많다) — 열린 것만
    kids = {}
    for n in nodes.values():
        kids.setdefault(n.get("parent"), []).append(n)
    seen = set(ids)
    stack = list(ids)
    while stack:
        nid = stack.pop()
        for k in kids.get(nid, []):
            if k["id"] in seen:
                continue
            # 다른 폴더에 따로 연결된 하위 업무는 그쪽 것이다
            if k.get("projects") and p["path"] not in k["projects"]:
                continue
            seen.add(k["id"])
            stack.append(k["id"])
            if k.get("status") in rank:
                open_.append(k)
    open_.sort(key=lambda n: (rank[n["status"]], -_ts(n.get("updated"))))
    items = []
    for n in open_[:80]:
        path = [nodes[a]["title"] for a in reversed(tasks.ancestors(board, n["id"])) if a in nodes]
        items.append({"id": n["id"], "title": n.get("title") or "", "status": n["status"], "due": n.get("due") or "",
                      "path": " › ".join(path[-2:]), "updated": n.get("updated") or ""})
    allk = [nodes[i] for i in seen if i in nodes]
    return {"items": items, "open": len(open_), "done": sum(1 for n in allk if n.get("status") == "done"), "total": len(allk)}


# ---------- 기획 문서 ----------

def _stat(path):
    try:
        st = os.stat(path)
        return {"exists": True, "size": st.st_size, "mtime": st.st_mtime, "dir": os.path.isdir(path)}
    except OSError:
        return {"exists": False}


def _abs(root, x):
    return x if x.startswith("/") else os.path.normpath(os.path.join(root, x))


def _rel(root, path):
    return path[len(root) + 1:] if path.startswith(root + "/") else path


def _plan_candidates(root, limit=60):
    out = []
    if not os.path.isdir(root):
        return out

    def take(dirpath, depth, in_plan):
        try:
            ents = list(os.scandir(dirpath))
        except OSError:
            return
        for e in ents:
            if e.name.startswith(".") and e.name not in (".claude",):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name in SKIP_DIRS or depth >= 3:
                        continue
                    low = e.name.lower()
                    if in_plan or low in PLAN_DIRS or (depth == 0 and PLAN_WORDS.search(e.name)):
                        take(e.path, depth + 1, True)
                elif os.path.splitext(e.name)[1].lower() in DOC_EXT:
                    if in_plan or depth == 0:
                        st = e.stat()
                        out.append({"path": e.path, "rel": _rel(root, e.path), "mtime": st.st_mtime, "size": st.st_size,
                                    "hint": bool(PLAN_WORDS.search(e.name))})
            except OSError:
                continue

    take(root, 0, False)
    out.sort(key=lambda x: (not x["hint"], -x["mtime"]))
    return out[:limit]


# ---------- 대화에서 만든 파일 ----------

def _scan_writes(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    with _lock:
        c = _files.get(path)
        if not c or c["ino"] != st.st_ino or st.st_size < c["off"]:
            c = _files[path] = {"ino": st.st_ino, "off": 0, "paths": {}, "html": {}}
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
            if b'"tool_use"' not in line or (b'"Write"' not in line and b'"NotebookEdit"' not in line and b".htm" not in line):
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("type") != "assistant":
                continue
            ts = links._ts(o)
            for b in (o.get("message") or {}).get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                inp = b.get("input") or {}
                for x in links._strings(inp):       # 도구 입력에 적힌 HTML 경로 — 스크립트로 구운 기획서를 만든 대화 찾기(plandocs.origins)
                    for m in HTML_PATH.finditer(x) if ".htm" in x else ():
                        c["html"].setdefault(m.group(0), ts)
                if b.get("name") not in ("Write", "NotebookEdit"):
                    continue
                fp = inp.get("file_path") or inp.get("notebook_path")
                if not isinstance(fp, str) or not fp.startswith("/"):
                    continue
                e = c["paths"].setdefault(fp, {"first": ts, "last": ts, "n": 0})
                e["n"] += 1
                e["last"] = max(e["last"], ts)
        return c


def _written(p, sess):
    agg = {}
    for s in sess:
        tp = transcript.find(s["id"], s.get("cwd") or p["path"])
        c = tp and _scan_writes(tp)
        if not c:
            continue
        for fp, e in list(c["paths"].items()):
            a = agg.get(fp)
            if not a:
                agg[fp] = dict(e, sid=s["id"], title=s.get("title") or "")
            else:
                a["n"] += e["n"]
                if e["last"] > a["last"]:
                    a.update(last=e["last"], sid=s["id"], title=s.get("title") or "")
                a["first"] = min(a["first"], e["first"])
    out = []
    root = p["path"]
    for fp, e in agg.items():
        st = _stat(fp)
        if not st["exists"] or st.get("dir"):
            continue
        if "/.claude/" in fp or "/tmp/" in fp or fp.startswith("/tmp") or "/private/" in fp:
            continue
        out.append({"path": fp, "rel": _rel(root, fp), "inside": fp.startswith(root + "/"), "first": e["first"], "last": e["last"],
                    "n": e["n"], "sid": e["sid"], "title": e["title"], "mtime": st["mtime"], "size": st["size"],
                    "doc": os.path.splitext(fp)[1].lower() in DOC_EXT})
    out.sort(key=lambda x: -(x["last"] or 0))
    return out[:400]


# ---------- 주소 ----------

def _public_host(u):
    try:
        host = (urllib.parse.urlsplit(u).hostname or "").lower()
    except ValueError:
        return False
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".lan", ".localhost")) or "." not in host:
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified)
    except ValueError:
        return True


def _found_urls(p, sess, pinned):
    agg = {}
    for s in sess:
        try:
            r = links.session_links(s["id"], s.get("cwd") or p["path"])
        except Exception:
            continue
        for it in r.get("items") or []:
            u = re.sub(r"[)\]]?[가-힣]+$", "", it["url"])   # 「…bridge.git)에」처럼 한글 조사가 붙은 끝
            # 사용자가 적었거나 Claude가 답에 쓴 주소만 — 도구 결과(검색 결과·문서 본문)에 섞인 주소는 너무 많다
            if not ({"user", "claude"} & set(it.get("src") or [])) or not _public_host(u) or u in pinned:
                continue
            a = agg.get(u)
            if not a:
                agg[u] = {"url": u, "count": it["count"], "last": it["last"], "snip": it.get("snip") or "", "sid": s["id"], "title": s.get("title") or ""}
            else:
                a["count"] += it["count"]
                if it["last"] > a["last"]:
                    a.update(last=it["last"], sid=s["id"], title=s.get("title") or "")
    out = sorted(agg.values(), key=lambda x: (-x["count"], -(x["last"] or 0)))
    return out[:120]


def _share_links(root, base):
    out = []
    now = time.time()
    for it in preview.file_links():
        if not it["path"].startswith(root + "/") or it["exp"] < now:
            continue
        out.append(dict(it, rel=_rel(root, it["path"]),
                        url="%s/p/%s/%s" % (base, it["token"], urllib.parse.quote(os.path.basename(it["path"])))))
    return out


# ---------- 모두 ----------

def info(pid, base=""):
    p = store.project(pid)
    if not p:
        return None
    root = os.path.realpath(p["path"])
    sess = [s for s in store.sessions() if s.get("project") == pid]
    sids = {s["id"] for s in sess}
    pinned_docs = []
    for x in p.get("plan_docs") or []:
        ap = _abs(root, x)
        pinned_docs.append(dict(_stat(ap), key=x, path=ap, rel=_rel(root, ap)))
    pinned_set = {d["path"] for d in pinned_docs}
    links_pinned = p.get("links") or []
    return {
        "project": {"id": pid, "name": p.get("name"), "path": p.get("path"), "group": p.get("group") or ""},
        "todos": p.get("todos") or [],
        "roadmap": p.get("roadmap") or "",
        "note": p.get("note") or "",
        "tasks": _tasks(p, sids),
        "plan": {"pinned": pinned_docs, "suggest": [d for d in _plan_candidates(root) if d["path"] not in pinned_set]},
        "written": _written(p, sess),
        "links": {"pinned": links_pinned, "shared": _share_links(root, base),
                  "found": _found_urls(p, sess, {x["url"] for x in links_pinned})},
    }
