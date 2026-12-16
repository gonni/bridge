"""결정 도우미 — 세션의 마지막 답을 읽고 「내가 정해야 할 것」을 객관식으로 바꾼다.

긴 답 끝에 선택지·확인 요청·남은 판단이 글로 묻혀 있을 때, 보조 모델(로컬 모델 등, tasksync.call_llm)이 그것을 뽑아
요지 · 고려할 점 · 질문과 선택지로 정리한다. 화면은 이것을 별도 창에 보이고, 사용자가 고른 것만 대화에 보낸다 —
여기서 만든 요약은 대화 기록에 들어가지 않는다(자료 폴더의 decide.json 에만, 답의 지문으로 저장).
"""
import hashlib
import json
import os
import threading
import time

from . import config, i18n, tasksync, transcript

PATH = os.path.join(config.DATA, "decide.json")
LIMIT = 300
ANSWER_MAX = 16000          # 보조 모델에 보내는 답의 길이(넘으면 앞 1/4 + 뒤 3/4 — 결정할 것은 대개 끝에 있다)
ASK_MAX = 3000
_lock = threading.Lock()
_busy = {}
_db = None

SYSTEM = (
    "너는 코딩 도우미의 답을 읽고, 사용자가 다음에 무엇을 정해야 하는지 골라 주는 사람이다. "
    "답에서 사용자의 결정·확인·선택이 필요한 것만 뽑아 객관식 질문으로 바꾼다.\n"
    "규칙:\n"
    "- 답에 실제로 있는 것만 쓴다. 답이 묻지 않았고 암시하지도 않은 결정을 지어내지 않는다.\n"
    "- 답에 선택지(가·나, 1·2, A안·B안, 「~할까요?」)가 있으면 그 선택지를 그대로 옮긴다. 「~할까요?」처럼 예/아니오로 답할 물음은 "
    "선택지를 「진행」과 「하지 않음」처럼 무엇을 하게 되는지 드러나게 쓴다.\n"
    "- 질문은 0~5개, 중요한 것부터. 질문마다 선택지 2~4개. 서로 겹치지 않게.\n"
    "- 답이 권한 것이 있으면 recommend 에 그 선택지 번호(0부터)를, 없으면 null.\n"
    "- 여러 개를 함께 고를 수 있는 질문만 multi 를 true 로.\n"
    "- 사용자가 직접 해야 하는 일(열쇠 넣기, 로그인, 명령 실행 등)은 질문이 아니라 todo 에 적는다.\n"
    "- 정할 것이 없으면 questions 는 빈 배열.\n"
    "- 파일 이름·명령·식별자는 원문 그대로. 한자·간체자를 쓰지 않는다. 짧고 쉬운 말로.\n"
    "JSON 으로만 답한다:\n"
    "{\"summary\": \"답의 요지 1~3문장\", "
    "\"points\": [\"결정할 때 고려할 점(0~5개, 항목마다 80자 이내)\"], "
    "\"todo\": [\"사용자가 직접 할 일(0~5개)\"], "
    "\"questions\": [{\"q\": \"정할 것 — 한 문장 질문\", \"why\": \"왜 정해야 하는지·무엇이 달라지는지(없으면 빈 글)\", "
    "\"multi\": false, \"recommend\": 0, "
    "\"options\": [{\"label\": \"선택지(25자 이내)\", \"detail\": \"고르면 어떻게 되는지(없으면 빈 글)\"}]}]}"
)


class NoAnswer(LookupError):
    """읽을 답이 없다(새 세션 · 턴이 아직 안 끝남)."""


def _load():
    global _db
    if _db is None:
        try:
            with open(PATH, encoding="utf-8") as f:
                _db = json.load(f)
        except (OSError, ValueError):
            _db = {}
    return _db


def _save():
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_db, f, ensure_ascii=False)
    os.replace(tmp, PATH)


def _texts(msg):
    return [b.get("text") or "" for b in msg.get("blocks") or [] if b.get("type") == "text" and (b.get("text") or "").strip()]


def last_turn(sid, cwd=None):
    """(직전 요청 글, 마지막 답 글, 답의 시각). 답 = 마지막 사용자 요청 뒤에 도우미가 쓴 글 가운데 마지막 도구 호출 뒤의 것
    (도구 호출 사이사이의 진행 알림은 뺀다 — 너무 짧으면 그 앞의 글도 붙인다)."""
    msgs = transcript.history(sid, cwd, limit=400).get("messages") or []
    ask, i = "", len(msgs) - 1
    while i >= 0:
        m = msgs[i]
        if m.get("role") == "user" and not m.get("kind") and not m.get("ptu") and _texts(m):
            ask = "\n".join(_texts(m))
            break
        i -= 1
    turn = [m for m in msgs[i + 1:] if m.get("role") == "assistant" and not m.get("ptu")]
    chunks, ts = [], None           # [[글, …], …] — 도구 호출을 만날 때마다 새 덩이
    cur = []
    for m in turn:
        for b in m.get("blocks") or []:
            if b.get("type") == "text" and (b.get("text") or "").strip():
                cur.append(b["text"].strip())
                ts = m.get("ts") or ts
            elif b.get("type") == "tool_use" and cur:
                chunks.append(cur)
                cur = []
    if cur:
        chunks.append(cur)
    if not chunks:
        raise NoAnswer("읽을 답이 없습니다 — 답이 온 뒤에 쓸 수 있습니다")
    answer = "\n\n".join(chunks[-1])
    for prev in reversed(chunks[:-1]):          # 마지막 덩이가 짧으면(「끝났습니다」 한 줄 등) 앞 덩이를 붙인다
        if len(answer) >= 600:
            break
        answer = "\n\n".join(prev) + "\n\n" + answer
    return ask, answer, ts


def key(answer):
    return hashlib.sha1((i18n.lang() + "\n" + answer.strip()).encode("utf-8")).hexdigest()


def _clip(text, n):
    if len(text) <= n:
        return text
    head = n // 4
    return text[:head] + "\n\n…(가운데 줄임)…\n\n" + text[-(n - head):]


def _s(v, n):
    return str(v or "").strip()[:n]


def _clean(data):
    qs = []
    for q in (data.get("questions") or [])[:5]:
        if not isinstance(q, dict):
            continue
        opts = [{"label": _s(o.get("label"), 60), "detail": _s(o.get("detail"), 200)}
                for o in (q.get("options") or [])[:5] if isinstance(o, dict) and _s(o.get("label"), 60)]
        if not _s(q.get("q"), 200) or len(opts) < 2:
            continue
        rec = q.get("recommend")
        qs.append({"q": _s(q.get("q"), 200), "why": _s(q.get("why"), 300), "multi": bool(q.get("multi")), "options": opts,
                   "recommend": rec if isinstance(rec, int) and not isinstance(rec, bool) and 0 <= rec < len(opts) else None})
    lst = lambda k, n: [_s(x, 160) for x in (data.get(k) or [])[:n] if _s(x, 160)]
    return {"summary": _s(data.get("summary"), 600), "points": lst("points", 5), "todo": lst("todo", 5), "questions": qs}


def make(sid, cwd=None, fresh=False):
    """→ {"key", "summary", "points", "todo", "questions", "model", "ts", "cached", "answer_ts", "answer_len"}"""
    ask, answer, ats = last_turn(sid, cwd)
    k = key(answer)
    with _lock:
        hit = _load().get(k)
        if hit and not fresh:
            return dict(hit, key=k, cached=True, answer_ts=ats, answer_len=len(answer))
        ev = _busy.get(k)
        mine = ev is None
        if mine:
            ev = _busy[k] = threading.Event()
    if not mine:                      # 같은 답을 이미 읽는 중(창을 두 번 열었을 때) — 그 결과를 기다린다
        ev.wait(300)
        with _lock:
            hit = _load().get(k)
        if hit:
            return dict(hit, key=k, cached=True, answer_ts=ats, answer_len=len(answer))
        raise RuntimeError("결정 항목을 만들지 못했습니다")
    try:
        prompt = ("## 사용자의 직전 요청\n%s\n\n## 도우미의 답\n%s\n\n## 할 일\n위 답에서 사용자가 정해야 할 것을 객관식으로 정리하라."
                  % (_clip(ask, ASK_MAX) or "(없음)", _clip(answer, ANSWER_MAX)))
        rec = {}
        out = _clean(tasksync.ask_json(SYSTEM, prompt, rec))
        if not out["summary"] and not out["questions"]:
            raise RuntimeError("빈 답")
        out.update(model=tasksync.llm_model(), ts=time.time())
        with _lock:
            db = _load()
            db.pop(k, None)
            db[k] = out
            for old in list(db)[:max(0, len(db) - LIMIT)]:
                db.pop(old)
            _save()
        return dict(out, key=k, cached=False, answer_ts=ats, answer_len=len(answer))
    finally:
        with _lock:
            _busy.pop(k, None)
        ev.set()
