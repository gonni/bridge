"""세션 목록 정리 — ① 대화 제목 자동 짓기 ② 오래 안 본 대화를 보관 영역으로.

① 제목: 사용자가 직접 정하지 않은 제목(첫 메시지 첫 줄 등)을 로컬 모델(BRIDGE_LLM_URL)이 대화 내용을 보고 짧게 다시 짓는다.
   · 세션 칸 title_by = "user"(직접 정함 — 건드리지 않음) | "auto"(자동). 칸이 없던 예전 세션은 제목이 첫 요청 첫 줄과
     같으면 auto, 다르면 user 로 한 번 정해 둔다.
   · 처음 한 번(첫 턴 뒤) + 그 뒤 RETITLE_TURNS 턴이 더 쌓이고 RETITLE_GAP 초가 지났을 때 다시. 지금 제목이 맞으면 모델이 그대로 돌려준다.
   · 모델이 꺼져 있으면 조용히 미룬다(BACKOFF).
② 자동 보관: 설정 auto_archive_days(기본 3, 0 = 끔)일 넘게 열지도 쓰지도 않은 대화를 목록에서 보관 영역으로 옮긴다.
   · 대화 기록 파일은 그대로 둔다(목록만 옮김 — SSD로 옮기는 것은 세션 메뉴 「보관하기」가 하는 별개 동작).
   · 고정한 대화, 작업 중·응답 대기·확인 안 한 결과가 있는 대화, 켜져 있는 대화는 그대로 둔다.
"""
import re
import threading
import time
import traceback

from . import config, llmroute, llmstate, store, sumup, taskconv, tasksync

PUBLISH = None            # app.main이 HUB.publish를 넣어 준다
PUBLISH_SESS = None       # app.main이 넣어 준다: sid → 그 세션의 바뀐 정보를 화면에 알림
ACTIVE = None             # app.main이 넣어 준다: sid → 지금 켜져 있거나 작업 중인가
RETITLE_TURNS = 4
RETITLE_GAP = 15 * 60
BACKOFF = 10 * 60
PER_PASS = 4              # 한 번 돌 때 짓는 제목 수(모델을 오래 붙잡지 않게)
TITLE_MAX = 40
_off_until = 0.0
_lock = threading.Lock()

SYSTEM = """너는 대화 목록에 보일 제목을 짓는다. 사용자와 AI 코딩 도우미의 대화 일부를 받는다.

""" + tasksync.LANG_RULE + """
고유 이름·기술 용어(예: MCP, GPU, API, HTML, 파일 이름, 제품 이름)는 원문 그대로 써도 된다.

규칙:
- 이 대화가 「무엇을 하는 대화인지」를 한눈에 알 수 있는 명사구. 대상 + 하는 일(예: 「사이드바 배치 개선」, 「결제 연동 오류 조사」).
- 공백 포함 10~26자. 문장·존댓말·마침표·따옴표·이모지 금지.
- 프로젝트 이름은 넣지 않는다(목록에서 프로젝트 아래에 보인다).
- 주제가 처음과 달라졌으면 지금 주로 하는 일을 기준으로 한다.
- 지금 제목이 이미 내용을 잘 나타내면 지금 제목을 그대로 돌려준다(자주 바뀌면 찾기 어렵다).

출력은 JSON 하나: {"title": "제목"}"""


def _pub(ev):
    if PUBLISH:
        try:
            PUBLISH(ev)
        except Exception:
            pass


def first_line(sid):
    fp = taskconv.first_prompt(sid) or ""
    fp = sumup.clean_user(fp) or ""
    return fp.strip().split("\n")[0].strip()


def title_by(s):
    """이 세션의 제목을 누가 정했나 — 칸이 없으면 첫 요청과 견줘 한 번 정해 둔다."""
    by = s.get("title_by")
    if by in ("user", "auto"):
        return by
    t = (s.get("title") or "").strip()
    if not t:
        by = "auto"
    else:
        try:
            fl = first_line(s["id"])
        except Exception:
            fl = ""
        if not fl:
            return "user" if s.get("started") else "auto"      # 기록을 못 읽으면 건드리지 않는다(정해 두지도 않음)
        a, b = re.sub(r"\s+", " ", t), re.sub(r"\s+", " ", fl)
        by = "auto" if (a == b[:len(a)] or b[:60] == a[:60]) else "user"
    store.update_session(s["id"], title_by=by)
    return by


def _due(s, now):
    if s.get("archived") or not s.get("started") or not (s.get("turns") or s.get("imported")):
        return False
    if title_by(s) != "auto":
        return False
    at = s.get("title_at")
    if not at:
        return True
    return (s.get("turns") or 0) >= (at.get("turns") or 0) + RETITLE_TURNS and now - (at.get("ts") or 0) >= RETITLE_GAP


def _clip(t, n):
    t = (t or "").strip()
    return t if len(t) <= n else t[:n] + "…"


def build_prompt(s):
    conv = taskconv.transcript(s["id"], max_chars=5000, read_mb=4)
    if not conv or not conv["messages"]:
        return None
    proj = store.project(s.get("project")) or {}
    parts = ["## 프로젝트(제목에 넣지 않는다)", proj.get("name") or "(없음)", "", "## 지금 제목", (s.get("title") or "(없음)"), "",
             "## 첫 요청", _clip(first_line(s["id"]), 400) or "(없음)", "", "## 최근 대화(끝부분)"]
    for m in conv["messages"][-8:]:
        txt = m["text"]
        if m["role"] == "user":
            txt = sumup.clean_user(txt)
            if not txt:
                continue
        parts.append("[%s] %s" % ("사용자" if m["role"] == "user" else "도우미", _clip(txt, 500)))
    parts += ["", "## 할 일", "이 대화의 제목을 지어라."]
    return "\n".join(parts)


def clean_title(t):
    t = re.sub(r"\s+", " ", str(t or "")).strip().strip("\"'「」『』“”‘’.·- ")
    if len(t) > TITLE_MAX:
        t = t[:TITLE_MAX].rstrip() + "…"
    return t


def retitle(sid, ask=None):
    """제목을 한 번 짓는다. 돌려주는 값: 새 제목(바뀌었을 때) | None. ask = 시험용 모델 대체."""
    s = store.session(sid)
    if not s:
        return None
    prompt = build_prompt(s)
    mark = {"ts": time.time(), "turns": s.get("turns") or 0}
    if not prompt:
        store.update_session(sid, title_at=mark)
        return None
    rec = {}
    data = ask(SYSTEM, prompt, rec) if ask else tasksync.ask_json(SYSTEM, prompt, rec, feature="titles")
    t = clean_title((data or {}).get("title"))
    s = store.session(sid)
    if not s or s.get("title_by") == "user":      # 그 사이 사용자가 직접 정했다
        return None
    if not t or rec.get("hanja") or len(t) < 2:
        store.update_session(sid, title_at=mark)
        return None
    changed = t != (s.get("title") or "")
    store.update_session(sid, title=t, title_by="auto", title_at=mark)
    if changed:
        try:
            PUBLISH_SESS and PUBLISH_SESS(sid)
        except Exception:
            pass
    return t if changed else None


def titles_pass(now=None):
    global _off_until
    now = now or time.time()
    st = store.settings()
    if not st.get("auto_title", True) or not st.get("auto_refresh", True) or now < _off_until:
        return 0
    if not llmroute.available("titles")[0]:
        return 0                                       # 제목에 정한 모델이 꺼져 있거나 「쓰지 않음」 — 켜지면 다음 바퀴에
    cands = [s for s in store.sessions() if _due(s, now)]
    cands.sort(key=lambda s: s.get("updated") or 0, reverse=True)
    n = 0
    for s in cands[:PER_PASS]:
        if ACTIVE and ACTIVE(s["id"]) == "busy":
            continue                                   # 턴이 도는 중이면 끝난 뒤에
        try:
            retitle(s["id"])
            n += 1
        except llmstate.Down:
            break
        except Exception as e:                         # 모델 오류 등 — 한동안 쉰다(꺼짐은 llmstate 가 따로 지켜본다)
            print("tidy title", s["id"][:8], type(e).__name__, e, flush=True)
            _off_until = time.time() + (60 if llmstate.conn_error(e) else BACKOFF)
            break
    return n


# ---------------------------------------------------------------- 자동 보관

def last_touch(s):
    return max(s.get("updated") or 0, s.get("seen") or 0, s.get("created") or 0)


def archive_pass(now=None):
    """오래 안 본 대화를 보관 영역으로(목록만 — 기록 파일은 그대로). 옮긴 세션 id 목록을 돌려준다."""
    now = now or time.time()
    try:
        days = float(store.settings().get("auto_archive_days") or 0)
    except (TypeError, ValueError):
        days = 0
    if days <= 0:
        return []
    moved = []
    for s in store.sessions():
        if s.get("archived") or s.get("pinned") or s.get("unread"):
            continue
        if now - last_touch(s) < days * 86400:
            continue
        if ACTIVE and ACTIVE(s["id"]):
            continue
        store.update_session(s["id"], archived=True, auto_archived=now)
        moved.append(s["id"])
    if moved:
        store.save(force=True)
        _pub({"t": "state"})
        print("tidy auto-archive %d" % len(moved), flush=True)
    return moved


def loop():
    time.sleep(20)
    n = 0
    while True:
        try:
            with _lock:
                if n % 10 == 0:
                    archive_pass()
                titles_pass()
        except Exception:
            traceback.print_exc()
        n += 1
        time.sleep(60)


def retitle_now(sid):
    """세션 메뉴 「제목 다시 짓기」 — 자동 갱신이 꺼져 있어도 이 대화 하나는 지금 짓는다(뒤에서)."""
    def run():
        with _lock:
            try:
                retitle(sid)
            except Exception as e:
                print("tidy retitle", sid[:8], type(e).__name__, e, flush=True)
    threading.Thread(target=run, daemon=True).start()
