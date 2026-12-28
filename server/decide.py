"""결정 도우미 — 세션의 마지막 답을 읽고 「내가 정해야 할 것」을 객관식으로 바꾼다.

긴 답 끝에 선택지·확인 요청·남은 판단이 글로 묻혀 있을 때, 보조 모델(로컬 모델 등, tasksync.call_llm)이 그것을 뽑아
요지 · 고려할 점 · 질문과 선택지로 정리한다. 화면은 이것을 별도 창에 보이고, 사용자가 고른 것만 대화에 보낸다 —
여기서 만든 요약은 대화 기록에 들어가지 않는다(자료 폴더의 decide.json 에만, 답의 지문으로 저장).

페르소나 선택(persona_pick): 위 질문마다 「내 업무 페르소나(server/persona.py 가 쌓은 원칙·초상·지난 결정)라면 무엇을 고를지」와
직접 쓸 법한 답을 미리 만든다. 보조 모델 설정과 상관없이 **Qwen(BRIDGE_LLM_URL)만** 쓴다 — 페르소나 자료가 밖으로 나가지 않게.
"""
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request

from . import config, i18n, llmroute, persona, qwenuse, tasksync, transcript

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
        out = _clean(tasksync.ask_json(SYSTEM, prompt, rec, feature="decide"))
        if not out["summary"] and not out["questions"]:
            raise RuntimeError("빈 답")
        out.update(model=rec.get("model") or tasksync.llm_model("decide"), ts=time.time())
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



# ======================================================================== 페르소나 선택(Qwen 전용)

PERSONA_SYSTEM = (
    "너는 한 사용자의 업무 페르소나(일하는 방식·판단 기준·지난 결정)를 깊이 아는 대리인이다. "
    "코딩 도우미의 답에서 뽑은 질문마다, 이 사용자라면 무엇을 고를지와 직접 쓸 법한 답을 예측한다.\n"
    "규칙:\n"
    "- 근거는 아래 페르소나 자료(원칙·가치·싫어하는 것·행동 규칙·지난 결정과 질문 카드 답)에서만 찾는다. 도우미가 권한 것을 그대로 따르지 말고, "
    "이 사용자의 기준에 맞는지 따진다(추천을 받아들이는 비율도 자료에 있다).\n"
    "- pick: 고를 선택지 번호(0부터). 여러 개 고르기 질문이 아니면 하나만. 선택지 가운데 어느 것도 이 사용자답지 않으면 빈 배열.\n"
    "- answer: 이 사용자가 「직접 쓰기」 칸에 적을 법한 짧은 글(조건·덧붙임·다른 안). 선택지만으로 충분하면 빈 글. "
    "이 사용자의 말투(짧고 단정한 지시, 조건부 규칙 한 줄 등)를 따른다. 40~160자.\n"
    "- why: 그렇게 예측한 근거 한 문장 — 어느 원칙·지난 결정과 닮았는지(원칙 이름이나 사례를 짧게).\n"
    "- sure: 확신 정도 high · mid · low. 자료에 비슷한 사례가 없으면 low.\n"
    "- reply: 질문과 상관없이 이 사용자가 이 답을 읽고 이어서 보낼 법한 메시지 전체(질문이 없을 때 특히 중요). 1~4문장, 이 사용자의 말투로.\n"
    "- 파일 이름·명령·식별자는 원문 그대로. 한자·간체자를 쓰지 않는다.\n"
    "JSON 으로만 답한다:\n"
    "{\"questions\": [{\"i\": 0, \"pick\": [1], \"answer\": \"\", \"why\": \"\", \"sure\": \"mid\"}], \"reply\": \"\", \"reply_why\": \"\"}"
)
# 자동 진행(server/autopick.py) — 사용자가 없는 동안 고른 것이 그대로 실행된다. 칸 셋을 더 받는다
AUTO_RULES = (
    "\n추가 규칙(자동 진행 — 사용자가 자리에 없어 네가 고른 답이 그대로 도우미에게 전달되고 작업이 이어진다):\n"
    "- pick 은 되도록 비우지 않는다. 자료에 비슷한 사례가 없으면 도우미가 권한 것을, 권한 것도 없으면 나중에 되돌리기 쉬운 쪽을 고르고 sure 는 low 로 한다.\n"
    "- need: 이 답이 있어야 사용자가 맡긴 일이 이어지면 true. 맡긴 일은 이미 끝났고 덤으로 더 해 줄지 묻는 것이면 false.\n"
    "- risk: 고른 것을 실행하면 작업 폴더의 파일과 대화를 되돌려도 원래대로 돌아오지 않는 일이 생기면 true — 운영 서버 배포·재시작, git push, "
    "외부로 보내기·게시·발송, 결제·구매, 작업 폴더 밖 파일의 삭제·덮어쓰기, 운영 데이터베이스 자료를 지우거나 옮기거나 고치기(백업을 남기더라도), 계정·권한·열쇠 변경. "
    "작업 폴더 안의 코드·문서 수정, 시험 실행, 설계 고르기는 false.\n"
    "- risk_why: risk 가 true 면 무엇이 되돌아오지 않는지 한 구절, 아니면 빈 글.\n"
    "questions 의 항목마다 위 칸을 더한다: {\"i\": 0, \"pick\": [1], \"answer\": \"\", \"why\": \"\", \"sure\": \"mid\", \"need\": true, \"risk\": false, \"risk_why\": \"\"}"
)
BRIEF_DECISIONS = 24
BRIEF_ASKS = 14


class NoPersona(LookupError):
    """페르소나 분석이 아직 없다."""


class QwenOff(RuntimeError):
    """Qwen 주소가 없거나 닿지 않는다."""


def persona_brief():
    """(페르소나 요약 글, 지문). 분석 전이면 (None, None)."""
    model = persona.load_model()
    pt = model.get("portrait") or {}
    if not pt.get("portrait"):
        return None, None
    L = ["## 초상", "%s — %s" % (pt.get("archetype", ""), pt.get("tagline", "")), pt.get("portrait", "")]
    for key, head in (("values", "중시하는 것"), ("friction", "싫어하는 것"), ("request_style", "지시·질의 방식")):
        if pt.get(key):
            L.append("\n## " + head)
            L += ["- " + x for x in pt[key]]
    if pt.get("thinking_flow"):
        L.append("\n## 판단 흐름")
        L += ["- %s: %s" % (x["step"], x["desc"]) for x in pt["thinking_flow"]]
    if pt.get("playbook"):
        L.append("\n## 행동 규칙(이럴 때 → 이렇게)")
        L += ["- %s → %s" % (x["when"], x["then"]) for x in pt["playbook"]]
    prs = [p for p in model.get("principles") or [] if p.get("kind") in ("decide", "prefer", "avoid", "process")][:28]
    if prs:
        L.append("\n## 원칙")
        L += ["- [%s] %s: %s" % (p["id"], p["title"], p["statement"]) for p in prs]
    recs = list(persona._load_recs().values())
    asks = sorted((a for r in recs for a in r.get("asks") or []), key=lambda a: -a.get("t", 0))
    with_rec = [a for a in asks if a.get("rec", -1) >= 0]
    if with_rec:
        acc = sum(1 for a in with_rec if a["pick"] == a["rec"])
        cus = sum(1 for a in with_rec if a["pick"] < 0)
        L.append("\n## 질문 카드 통계\n- 추천안이 있던 %d건 가운데 추천안 수락 %d건(%d%%), 다른 선택지 %d건, 직접 입력 %d건"
                 % (len(with_rec), acc, round(100 * acc / len(with_rec)), len(with_rec) - acc - cus, cus))
    if asks:
        L.append("\n## 최근 질문 카드 답")
        L += ["- " + persona._ask_line(a) for a in asks[:BRIEF_ASKS]]
        own = [a for a in asks if a["pick"] < 0 and a.get("ans")][:6]
        if own:
            L.append("\n## 직접 써서 답한 예(말투 참고)")
            L += ["- 「%s」 → 「%s」" % (a["q"][:120], a["ans"][:200]) for a in own]
    decs = sorted((x for r in recs for x in ((r.get("obs") or {}).get("items") or []) if x.get("k") == "d"), key=lambda x: -x.get("t", 0))[:BRIEF_DECISIONS]
    if decs:
        L.append("\n## 최근 결정 사례")
        L += ["- %s → 고른 것: %s%s%s" % (x.get("situation", "")[:120], x.get("chose", "")[:100],
                                         (" (버린 것: %s)" % x["over"][:80]) if x.get("over") else "",
                                         (" (까닭: %s)" % x["reason"][:90]) if x.get("reason") and x["reason"] != "밝히지 않았음" else "") for x in decs]
    text = "\n".join(L)
    return text, hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _qwen(system, prompt, temperature=0.3, max_tokens=4000):
    """로컬 모델에 직접 — 페르소나 자료가 밖으로 나가지 않게, 결정 도우미를 Claude 로 정해 두어도 여기는 로컬 모델만(server/llmroute.py local_only)."""
    try:
        rt = llmroute.resolve("decide", local_only=True)
    except OSError as e:
        raise QwenOff(str(e))
    try:
        raw, _ = tasksync.openai_json(rt, system + i18n.llm_rule(), prompt + i18n.user_rule(), temperature, max_tokens)
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
        raise QwenOff("%s에 닿지 못했습니다: %s" % (rt["label"], e))
    return json.loads(raw), rt["model"]


def _clean_pick(data, qs, auto=False):
    out = []
    by_i = {q.get("i"): q for q in (data.get("questions") or []) if isinstance(q, dict) and isinstance(q.get("i"), int)}
    for i, q in enumerate(qs):
        p = by_i.get(i) or {}
        n = len(q["options"])
        picks = [k for k in (p.get("pick") or []) if isinstance(k, int) and not isinstance(k, bool) and 0 <= k < n]
        if not q.get("multi"):
            picks = picks[:1]
        sure = str(p.get("sure") or "").lower()
        x = {"pick": sorted(set(picks)), "answer": _s(p.get("answer"), 300), "why": _s(p.get("why"), 240),
             "sure": sure if sure in ("high", "mid", "low") else "low"}
        if auto:                         # 빠진 칸은 조심하는 쪽으로 — 필요한 질문이고, 되돌릴 수 없는 것으로 본다
            x.update(need=p.get("need") is not False, risk=p.get("risk") is not False, risk_why=_s(p.get("risk_why"), 160))
        out.append(x)
    return {"questions": out, "reply": _s(data.get("reply"), 800), "reply_why": _s(data.get("reply_why"), 240)}


def predict(ask, answer, qs, brief, auto=False):
    """질문들에 페르소나라면 무엇을 고를지 → {"questions": […], "reply", "reply_why", "model"}. auto 면 need·risk 칸도(AUTO_RULES)."""
    qtxt = "\n".join("%d. %s%s\n%s" % (i, q["q"], " (여러 개 고르기)" if q.get("multi") else "",
                                        "\n".join("   [%d] %s%s%s" % (j, o["label"], " — " + o["detail"] if o.get("detail") else "",
                                                                       " (도우미 추천)" if q.get("recommend") == j else "") for j, o in enumerate(q["options"])))
                     for i, q in enumerate(qs)) or "(뽑힌 질문 없음 — reply 만 만든다)"
    prompt = ("# 이 사용자의 업무 페르소나\n%s\n\n# 사용자의 직전 요청\n%s\n\n# 도우미의 답\n%s\n\n# 답에서 뽑은 질문\n%s\n\n"
              "# 할 일\n질문마다 이 사용자라면 고를 선택지와 직접 쓸 법한 답을 예측하고, 이어서 보낼 법한 메시지(reply)를 써라."
              % (brief, _clip(ask, ASK_MAX) or "(없음)", _clip(answer, 9000), qtxt))
    system = PERSONA_SYSTEM + (AUTO_RULES if auto else "")
    data, model = _qwen(system, prompt)
    if tasksync._has_hanja(data):
        data, model = _qwen(system + "\n\n주의: 직전 답에 한자가 섞였다. 한글만 쓴다.", prompt, temperature=0.2)
    return dict(_clean_pick(data, qs, auto), model=model)


def persona_pick(sid, cwd=None, fresh=False):
    """결정 도우미 결과(make)의 질문마다 페르소나 예측을 붙인다 → {"questions": [{pick, answer, why, sure}], "reply", "reply_why", "model", "pkey", "cached"}"""
    ask, answer, _ = last_turn(sid, cwd)
    k = key(answer)
    with _lock:
        base = _load().get(k)
    if not base:
        raise NoAnswer("결정 항목을 먼저 만들어야 합니다")
    brief, pkey = persona_brief()
    if not brief:
        raise NoPersona("페르소나 분석이 아직 없습니다 — 페르소나 화면에서 먼저 분석하세요")
    hit = base.get("persona")
    if hit and hit.get("pkey") == pkey and not fresh:
        return dict(hit, cached=True)
    out = predict(ask, answer, base.get("questions") or [], brief)
    out.update(pkey=pkey, ts=time.time())
    with _lock:
        db = _load()
        if k in db:
            db[k]["persona"] = out
            _save()
    return dict(out, cached=False)
