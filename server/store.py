"""프로젝트(세션 묶음)·세션 목록·설정을 한 JSON 파일에 둔다.

세션 대화 내용 자체는 Claude Code가 ~/.claude/projects/…/<id>.jsonl 에 쓴다 — 여기에는 목록·표시용 정보만.
"""
import json
import os
import threading
import time
import uuid

from . import config

_lock = threading.RLock()
_state = None
_dirty = False
_last_save = 0.0

COLORS = ["#5b8def", "#22a06b", "#e2683c", "#a970ff", "#d4a72c", "#1aa3b8", "#e0457b", "#7a869a"]

DEFAULT_SETTINGS = {
    "idle_minutes": 30,          # 마지막 활동 뒤 이만큼 조용하면 CLI 프로세스를 내린다(대화는 남음)
    "default_backend": "claude",
    "default_model": "",
    "default_mode": "bypassPermissions",
    "default_effort": "",
    "enter_sends": True,
    "project_view": "all",       # 사이드바 프로젝트 보기: all(전체 한 줄, 직접 정한 순서) | group(사용자가 만든 그룹별로 묶음)
    "project_groups": [],        # 프로젝트 그룹(범주) [{id, name, collapsed}] — 순서가 곧 화면 순서. 프로젝트의 group 칸이 id를 가리킨다
    "instance_name": "",         # 이 Bridge 인스턴스의 별칭 — 머리줄 로고 옆·브라우저 탭 제목에 보인다(여러 원격을 구분하려고)
    "auto_refresh": True,        # 자동 갱신 전체 스위치 — 끄면 제목 자동 짓기·업무 지도 자동 연결·동기화·진행 현황 자동 분석·긴 질의 자동 요약이 모두 쉰다(각 화면의 단추로 손으로)
    "llm_routes": {},            # 기능마다 뒷일 모델: {"*": 기본, "titles"|"tasks"|…: "active" | "model:<id>" | "claude" | "off"}(server/llmroute.py)
    "plan_personas": [],         # 기획서 검토에 쓰는, 직접 만든 검토자 [{id, name, desc}](server/planreview.py)
    "auto_title": True,          # 사용자가 직접 정하지 않은 대화 제목을 로컬 모델이 내용에 맞게 다시 짓는다(server/tidy.py)
    "auto_archive_days": 3,      # 이만큼(일) 열지도 쓰지도 않은 대화를 보관 영역으로 옮긴다(목록만, 0 = 끔)
    "auto_resume": True,         # Claude 세션이 요금제 한도에 걸려 멈추면 「한도 초기화 뒤 이어 하기」를 저절로 예약(server/sched.py)
    "auto_pick": False,          # 이어 하다가 골라야 할 것이 나오면 업무 페르소나가 대신 고르고 계속(server/autopick.py) — 새 예약의 기본값
    "auto_pick_risky": False,    # 되돌릴 수 없는 선택(배포 · 푸시 · 외부 전송 · 폴더 밖 삭제)도 대신 고르기
    "auto_allow_bypass": True,   # 「모두 허용」 세션: CLI가 안전 확인으로 따로 묻는 도구 권한도 Bridge가 모두 대신 허용(뿌리 경로 rm 만 예외, runner._auto_allow)
    "auto_safe_rm": True,        # 위를 껐을 때만: 안전 확인 rm 중 /tmp·프로젝트 폴더 안 고정 경로만 대신 허용
    "lang": config.LANG,         # 화면 언어 ko | en — 로컬 모델이 쓰는 제목·요약 등도 이 언어로(server/i18n.py)
}


def _path():
    return os.path.join(config.DATA, "state.json")


def load():
    global _state
    with _lock:
        if _state is not None:
            return _state
        p = _path()
        st = None
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    st = json.load(f)
            except Exception:
                os.replace(p, p + ".broken-%d" % int(time.time()))
        if not isinstance(st, dict):
            st = {}
        st.setdefault("projects", {})
        st.setdefault("sessions", {})
        st.setdefault("settings", {})
        for k, v in DEFAULT_SETTINGS.items():
            st["settings"].setdefault(k, v)
        st.setdefault("project_order", list(st["projects"].keys()))
        st["settings"].pop("project_sort", None)          # 「활동순」 정렬은 12-23 뺐다
        for p in st["projects"].values():
            p.pop("activity", None)
        _state = st
        return _state


def save(force=False):
    """쓰기는 모아서 — 잦은 상태 변화(읽음 표시 등)로 디스크를 두드리지 않게."""
    global _dirty, _last_save
    with _lock:
        _dirty = True
        if not force and time.time() - _last_save < 1.0:
            return
        _flush()


def _flush():
    global _dirty, _last_save
    with _lock:
        if not _dirty or _state is None:
            return
        p = _path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        _dirty = False
        _last_save = time.time()


def flusher():
    while True:
        time.sleep(1.5)
        try:
            _flush()
        except Exception as e:  # pragma: no cover
            print("store flush error", e, flush=True)


# ---------- 프로젝트 ----------

def projects():
    st = load()
    order = [p for p in st["project_order"] if p in st["projects"]]
    for pid in st["projects"]:
        if pid not in order:
            order.append(pid)
    return [st["projects"][p] for p in order]


def project(pid):
    return load()["projects"].get(pid)


def project_for_path(path):
    path = os.path.realpath(path)
    for p in load()["projects"].values():
        if os.path.realpath(p["path"]) == path:
            return p
    return None


def add_project(name, path, defaults=None):
    with _lock:
        st = load()
        pid = "p" + uuid.uuid4().hex[:10]
        n = len(st["projects"])
        st["projects"][pid] = {
            "id": pid,
            "name": name or os.path.basename(path.rstrip("/")) or path,
            "path": path,
            "color": COLORS[n % len(COLORS)],
            "created": time.time(),
            "collapsed": False,
            "defaults": defaults or {},
            "note": "",
        }
        st["project_order"].append(pid)
        save(force=True)
        return st["projects"][pid]


# 화면이 고칠 수 있는 프로젝트 칸. group = 그룹 id(없으면 미분류), todos = 할 일 [{id, text, done, created, done_at}],
# roadmap = 추가 개발 예정 메모, plan_docs = 기획 문서로 지정한 경로(프로젝트 기준 상대 또는 절대), links = 고정한 주소 [{url, label}]
PROJECT_FIELDS = ("name", "color", "collapsed", "defaults", "note", "path", "archived", "group", "todos", "roadmap", "plan_docs", "links")


def update_project(pid, **kw):
    with _lock:
        p = project(pid)
        if not p:
            return None
        for k in PROJECT_FIELDS:
            if k in kw and kw[k] is not None:
                p[k] = kw[k]
        if "archived" in kw and kw["archived"] is not None:      # 프로젝트 보관(12-15): 목록에서만 물러남, 시각을 남긴다
            p["archived"] = time.time() if kw["archived"] else False
        save()
        return p


def reorder_projects(order):
    with _lock:
        st = load()
        st["project_order"] = [p for p in order if p in st["projects"]]
        save()


def delete_project(pid):
    with _lock:
        st = load()
        st["projects"].pop(pid, None)
        st["project_order"] = [p for p in st["project_order"] if p != pid]
        for s in st["sessions"].values():
            if s.get("project") == pid:
                s["project"] = None
                s["archived"] = True
        save(force=True)


# ---------- 세션 ----------

def sessions():
    return list(load()["sessions"].values())


def session(sid):
    return load()["sessions"].get(sid)


def add_session(sid, project_id, backend, model="", mode="", effort="", title="", cwd="", worktree="", imported=False):
    with _lock:
        st = load()
        now = time.time()
        st["sessions"][sid] = {
            "id": sid,
            "project": project_id,
            "title": title,
            "backend": backend,
            "model": model,
            "mode": mode,
            "effort": effort,
            "cwd": cwd,
            "worktree": worktree,
            "created": now,
            "updated": now,
            "archived": False,
            "pinned": False,
            "unread": False,
            "imported": imported,
            "started": imported,     # 이미 대화 기록이 있으면 --resume, 아니면 --session-id
            "cost": 0.0,
            "turns": 0,
            "ctx_tokens": 0,
            "summary": "",
            "needs_action": "",
            "handoff": None,
        }
        save(force=True)
        return st["sessions"][sid]


def update_session(sid, **kw):
    with _lock:
        s = session(sid)
        if not s:
            return None
        for k, v in kw.items():
            s[k] = v
        save()
        return s


def delete_session(sid):
    with _lock:
        load()["sessions"].pop(sid, None)
        save(force=True)


def settings():
    return load()["settings"]


def update_settings(**kw):
    with _lock:
        s = settings()
        for k in DEFAULT_SETTINGS:
            if k in kw:
                s[k] = kw[k]
        save()
        return s
