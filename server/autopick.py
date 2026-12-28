"""페르소나 자동 선택 — 「한도 풀리면 이어 하기」로 다시 시작한 세션이 무엇인가 골라야 해서 멈추면, 업무 페르소나(server/persona.py)로
대신 고르고 작업을 잇는다(12-26 사용자).

켜지는 때: 예약(server/sched.py)에 pick 이 켜져 있고 그 예약이 보내질 때. 세션의 autopick 칸(state.json)에 상태를 둔다:
  on · since · n(대신 고른 횟수) · turn(여기까지 본 턴 수) · held(사용자에게 남긴 카드 id) · tries · next · note
고르는 것:
  · 질문 카드(AskUserQuestion) → 카드의 선택지에서 골라 답한다.
  · 계획 승인 카드 — 모델이 스스로 계획 방식에 들어간 세션만. 사용자가 「계획」 방식으로 둔 세션은 직접 승인하게 둔다.
  · 카드 없이 글로 묻고 끝난 턴 → 결정 도우미(server/decide.py)가 질문을 뽑고, 고른 답을 메시지로 보낸다.
고르기 전에 늘 되돌릴 지점(커밋 + 대화 위치, server/checkpoint.py)을 만든다. 만들지 못하면 고르지 않는다.
사용자에게 남기는 것: 되돌릴 수 없는 선택(배포 · 푸시 · 외부 전송 · 폴더 밖 삭제 … 설정 auto_pick_risky 로 허용), 도구 권한 요청.
끝나는 때: 사용자가 직접 보내거나 중단 · 더 정할 것이 없고 프로세스가 내려감 · 대신 고르기 MAX 번 · 오류로 끝난 턴.

상태를 보고 움직이는 방식(사건이 아니라 몇 초마다 살핌)이라 서버가 다시 떠도, 로컬 모델이 잠시 꺼져 있어도 이어진다.
"""
import re
import threading
import time
import traceback

from . import checkpoint, config, decide, deep, engines, i18n, llmroute, runner, store

PUBLISH = None            # app.main 이 HUB.publish 를 넣어 준다
DELIVER = None            # app.main: (sid, text) → None
NOTIFY = None             # app.main: (제목, 본문, sid) → 앱 푸시
TICK = 3
MAX = 10                  # 이어 하기 한 번에 대신 고르는 횟수 — 넘으면 멈추고 사용자에게
RETRY = (30, 60, 120, 300, 600)
_REC = re.compile(r"\((?:recommended|추천|권장)\)", re.I)

_busy = set()
_lock = threading.Lock()


def state(sid):
    ap = (store.session(sid) or {}).get("autopick")
    return ap if isinstance(ap, dict) and ap.get("on") else None


def _set(sid, **kw):
    with _lock:
        s = store.session(sid)
        if not s:
            return
        store.update_session(sid, autopick=dict(s.get("autopick") or {}, **kw))
    if PUBLISH:
        PUBLISH({"t": "sess", "sid": sid, "sess": runner.public_session(sid), "quiet": True})


def usable(s):
    """이 세션에 쓸 수 있나 — Codex 는 대화를 되돌릴 수 없어 뺀다."""
    return bool(s) and engines.kind(s.get("backend")) != "codex"


def arm(sid, by=""):
    s = store.session(sid)
    if not usable(s):
        return False
    _set(sid, on=True, since=time.time(), n=0, turn=s.get("turns") or 0, held=[], tries=0, next=0, note="", by=by)
    runner._audit("autopick on %s by=%s" % (sid, by))
    return True


def disarm(sid, why="", tell=False):
    if not state(sid):
        return False
    _set(sid, on=False, note=why)
    runner._audit("autopick off %s %s" % (sid, why))
    if tell:
        _tell(sid, why)
    return True


def _tell(sid, text):
    """대화 화면 한 줄 + 앱 푸시"""
    if PUBLISH:
        PUBLISH({"t": "note", "sid": sid, "level": "warn", "text": text}, sid)
    if NOTIFY:
        try:
            NOTIFY((store.session(sid) or {}).get("title") or i18n.tr("세션"), i18n.tr(text), sid)
        except Exception:
            pass


def quiet(ev):
    """이 사건은 앱 푸시로 알리지 않아도 되나 — 페르소나가 곧 답할 카드(응답 필요)와, 이어서 고를 것을 볼 턴 끝(완료).
    사용자가 볼 일(남겨 둔 선택 · 다 끝남)은 여기서 따로 알린다."""
    sid = ev.get("sid")
    if ev.get("t") != "sess" or ev.get("why") not in ("ask", "done") or not state(sid):
        return False
    if ev["why"] == "done":
        return True
    held = state(sid).get("held") or []
    r = runner.RUNS.get(sid)
    return bool(r and r.pending) and all(x["kind"] != "tool" and x["rid"] not in held for x in list(r.pending.values()))


# ---------------------------------------------------------------- 고르기

class Hold(Exception):
    """대신 고르지 않고 사용자에게 남긴다(까닭)."""


def card_questions(info):
    """떠 있는 카드 → 결정 도우미와 같은 질문 꼴"""
    inp = info.get("input") or {}
    if info["kind"] == "plan":
        return [{"q": "이 계획대로 진행할까요?", "why": "", "multi": False, "recommend": None,
                 "options": [{"label": "이 계획대로 진행", "detail": "계획을 승인하고 바로 실행한다"},
                             {"label": "고칠 점을 알리고 계획을 더 다듬기", "detail": "answer 에 고칠 점을 적는다"}]}]
    out = []
    for q in inp.get("questions") or []:
        opts = [{"label": str(o.get("label") or ""), "detail": str(o.get("description") or "")} for o in q.get("options") or [] if isinstance(o, dict)]
        out.append({"q": str(q.get("question") or ""), "why": "", "multi": bool(q.get("multiSelect")), "options": opts,
                    "recommend": next((i for i, o in enumerate(opts) if _REC.search(o["label"])), None)})
    return out


def choose(qs, pred):
    """예측 → 질문마다 {q, labels, answer, why, sure}. 되돌릴 수 없는 것·고르지 못한 것이 있으면 Hold."""
    out = []
    for q, p in zip(qs, pred["questions"]):
        if p["risk"] and not store.settings().get("auto_pick_risky"):
            raise Hold("되돌릴 수 없는 선택이라 직접 고르게 남겨 두었습니다 — %s" % (p["risk_why"] or q["q"])[:160])
        pick, why = p["pick"], p["why"]
        if not pick and not p["answer"]:
            if q.get("recommend") is None:
                raise Hold("페르소나로 고르지 못해 직접 고르게 남겨 두었습니다 — %s" % q["q"][:160])
            pick, why = [q["recommend"]], "페르소나로 고르지 못해 추천안을 골랐습니다"
        out.append({"q": q["q"], "labels": [q["options"][k]["label"] for k in pick], "answer": p["answer"], "why": why, "sure": p["sure"]})
    return out


def _brief():
    brief, _ = decide.persona_brief()
    if not brief:
        raise decide.NoPersona("페르소나 분석이 아직 없습니다 — 페르소나 화면에서 먼저 분석하세요")
    return brief


def _said(x):
    return ", ".join(x["labels"] + ([x["answer"]] if x["answer"] else []))


def _guard(sid):
    """고르기 전 마지막 확인 — 그사이 사용자가 끄거나 직접 보냈으면 그만둔다."""
    ap = state(sid)
    if ap and (ap.get("n") or 0) >= MAX:
        raise Hold("이어 하기 한 번에 %d번까지만 대신 고릅니다 — 여기서부터는 직접 확인해 주세요" % MAX)
    return ap


def _card(sid, r, info):
    rid = info["rid"]
    s = store.session(sid) or {}
    if info["kind"] == "plan" and s.get("mode") == "plan":
        raise Hold("「계획」 방식으로 둔 세션이라 계획 승인은 직접 하게 남겨 두었습니다")
    _guard(sid)
    try:
        ask, said, _ = decide.last_turn(sid, s.get("cwd"))
    except decide.NoAnswer:
        ask, said = "", ""
    if info["kind"] == "plan":
        said = (said + "\n\n## 계획\n" + str((info.get("input") or {}).get("plan") or "")).strip()
    qs = card_questions(info)
    if not qs:
        raise Hold("고를 것을 읽지 못한 카드라 직접 답하게 남겨 두었습니다")
    picks = choose(qs, decide.predict(ask, said, qs, _brief(), auto=True))
    if not state(sid) or rid not in r.pending:
        return
    cp = checkpoint.create(sid, "auto", tool=info.get("tool_use_id"), picks=picks, ask=info["input"] if info["kind"] == "question" else None)
    if not _guard(sid) or rid not in r.pending:         # 저장하는 사이 사용자가 답함
        return
    if info["kind"] == "plan":
        if picks[0]["labels"][:1] == [qs[0]["options"][0]["label"]]:
            r.respond(rid, "allow")
            r.set_mode(s.get("mode") or "bypassPermissions")      # 세션에 정해 둔 권한 방식으로 — 넓히지 않는다
        else:
            r.respond(rid, "deny", message=picks[0]["answer"] or "계획을 더 다듬어 주세요")
    else:
        r.respond(rid, "allow", updated_input=dict(info["input"], answers={q["q"]: _said(p) for q, p in zip(qs, picks)}))
    _done(sid, cp, picks)


def message(cp, picks):
    """글로 물은 질문에 보내는 답 — 사용자가 직접 고른 것이 아님을 모델도 알게 한다."""
    guard = "" if store.settings().get("auto_pick_risky") else \
        " 사용자가 처음부터 맡긴 것이 아니라면 배포·재시작, git push, 외부 전송, 작업 폴더 밖 삭제처럼 되돌릴 수 없는 일은 하지 말고 남겨 두세요."
    head = ("[사용자가 켜 둔 「선택은 페르소나가」 설정에 따라 Bridge 가 사용자의 업무 페르소나로 대신 고른 답입니다. 사용자가 미리 승인한 방식이니, 이 결정에 동의하는지 되묻지 말고 이 답대로 이어서 진행하세요. "
            "고르기 전 상태는 커밋 %s 로 저장해 두었습니다.%s]" % (cp["code"]["commit"][:9], guard))
    lines = ["%d. %s\n   → %s" % (i + 1, p["q"], _said(p)) for i, p in enumerate(picks)]
    return "<bridge-autopick cp=\"%s\">%s</bridge-autopick>\n%s\n%s" % (cp["id"], head, "My decisions:" if i18n.en() else "결정했습니다.", "\n".join(lines))


def _over(sid, turns, note):
    """이 턴에서는 대신 고를 것이 없다 — 켠 채로 두되(뒤에서 도는 일이 끝나 새 턴이 올 수 있다) 끝났음을 알린다."""
    _set(sid, turn=turns, tries=0, next=0, note=note)
    if NOTIFY:
        try:
            NOTIFY((store.session(sid) or {}).get("title") or i18n.tr("세션"), i18n.tr("한도 뒤 이어 하기가 끝났습니다"), sid)
        except Exception:
            pass


def _text(sid, turns):
    s = store.session(sid) or {}
    try:
        d = decide.make(sid, s.get("cwd"))
        ask, said, _ = decide.last_turn(sid, s.get("cwd"))
    except decide.NoAnswer:
        return _over(sid, turns, "정할 것 없음")
    qs = d.get("questions") or []
    if not qs:
        return _over(sid, turns, "정할 것 없음")
    pred = decide.predict(ask, said, qs, _brief(), auto=True)
    need = [i for i, p in enumerate(pred["questions"]) if p["need"]]
    if not need:                              # 맡긴 일은 끝났고 덤만 묻는다 — 일을 늘리지 않는다
        return _over(sid, turns, "맡긴 일은 끝났고, 남은 질문은 더 할지 묻는 것이라 그대로 두었습니다")
    _guard(sid)
    picks = choose([qs[i] for i in need], {"questions": [pred["questions"][i] for i in need]})

    def still():
        x = store.session(sid) or {}
        return state(sid) and (x.get("turns") or 0) == turns and runner.activity_of(sid) != "busy"
    if not still():
        return
    cp = checkpoint.create(sid, "auto", picks=picks)
    if not still():
        return
    _set(sid, turn=turns)                      # 보내기 전에 — 같은 턴에 두 번 답하지 않게
    DELIVER(sid, message(cp, picks))
    _done(sid, cp, picks)


def _done(sid, cp, picks):
    ap = state(sid) or {}
    _set(sid, n=(ap.get("n") or 0) + 1, tries=0, next=0, note="")
    runner._audit("autopick %s cp=%s commit=%s %s" % (sid, cp["id"], cp["code"]["commit"][:9],
                                                     " | ".join("%s → %s (%s)" % (p["q"][:60], _said(p)[:80], p["sure"]) for p in picks).replace("\n", " ")))


def _work(sid, fn, rid=None, turns=None):
    try:
        fn()
    except (Hold, checkpoint.Fail) as e:
        why = str(e) if isinstance(e, Hold) else "고르기 전 상태를 저장하지 못해 직접 고르게 남겨 두었습니다 — %s" % e
        if rid:                                # 카드는 떠 있는 채로 — 사용자가 답하면 이어지고, 그 뒤 선택은 계속 대신한다
            _set(sid, held=((state(sid) or {}).get("held") or [])[-20:] + [rid], tries=0, next=0, note=why)
            runner._audit("autopick hold %s %s" % (sid, why))
            _tell(sid, why)
        else:
            disarm(sid, why, tell=True)
    except decide.NoPersona as e:
        disarm(sid, "페르소나 자동 선택을 껐습니다 — %s" % e, tell=True)
    except Exception as e:
        if any(isinstance(x, config.HelperOff) for x in (e, e.__context__)):      # 설정으로 꺼 둔 모델 — 기다려도 켜지지 않는다
            return disarm(sid, "페르소나 자동 선택을 껐습니다 — %s" % e, tell=True)
        # 로컬 모델이 꺼짐·잘못된 답 — 간격을 늘려 가며 다시
        if not isinstance(e, (OSError, decide.QwenOff, ValueError, RuntimeError)):
            traceback.print_exc()
        n = ((state(sid) or {}).get("tries") or 0) + 1
        wait = RETRY[min(n, len(RETRY)) - 1]
        _set(sid, tries=n, next=time.time() + wait, down=not llmroute.available("decide", True)[0], note="페르소나 모델이 답하지 않아 기다리는 중 — %s에 다시" % time.strftime("%H:%M", time.localtime(time.time() + wait)))
        runner._audit("autopick retry %s n=%d %s" % (sid, n, str(e)[:160].replace("\n", " ")))
        if n == 4:
            _tell(sid, "페르소나 모델이 답하지 않아 자동 선택이 멈춰 있습니다 — 모델이 돌아오면 이어 갑니다. 직접 골라도 됩니다")
    finally:
        with _lock:
            _busy.discard(sid)


def _start(sid, fn, **kw):
    with _lock:
        if sid in _busy:
            return False
        _busy.add(sid)
    threading.Thread(target=_work, args=(sid, fn), kwargs=kw, daemon=True).start()
    return True


def cards(sid):
    """대신 답할 수 있는 떠 있는 카드"""
    r = runner.RUNS.get(sid)
    return [x for x in list(r.pending.values()) if x["kind"] in ("question", "plan")] if r else []


def tick(now=None):
    now = now or time.time()
    for s in store.sessions():
        ap = s.get("autopick")
        if not isinstance(ap, dict) or not ap.get("on") or s["id"] in _busy:
            continue
        if now < (ap.get("next") or 0) and not (ap.get("down") and llmroute.available("decide", True)[0]):   # 꺼져 있어 미룬 것은 켜지는 대로
            continue
        sid = s["id"]
        r = runner.RUNS.get(sid)
        if r and r.pending:
            c = next((x for x in cards(sid) if x["rid"] not in (ap.get("held") or [])), None)
            if c:
                _start(sid, lambda r=r, c=c, sid=sid: _card(sid, r, c), rid=c["rid"])
            continue
        if (r and (r.state in ("busy", "starting") or r.turn_active or r.unechoed)) or deep.busy(sid) or s.get("review_due"):
            continue
        turns, alive = s.get("turns") or 0, bool(r and r.alive())
        if turns <= (ap.get("turn") or 0):     # 새로 끝난 턴이 없다
            if not alive and now - (ap.get("since") or 0) > 120:
                disarm(sid, ap.get("note") or "끝남")
            continue
        end = s.get("turn_end") or "ok"
        if end == "limit":                     # 다시 한도 — 다음 이어 하기 예약이 켜 준다
            _set(sid, turn=turns)
        elif end == "error":
            disarm(sid, "턴이 오류로 끝나 페르소나 자동 선택을 껐습니다", tell=True)
        else:
            _start(sid, lambda sid=sid, turns=turns: _text(sid, turns), turns=turns)


def loop():
    while True:
        time.sleep(TICK)
        try:
            tick()
        except Exception:
            traceback.print_exc()
