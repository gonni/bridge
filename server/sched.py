"""예약 지시 — Claude 요금제 한도(토큰)가 초기화되면, 또는 정한 시각에, 정해 둔 대화 세션에 메시지를 보낸다.

왜: 한도에 걸려 멈춘 대화에 「초기화되면 이어서 해 줘」라고 적어 두어도, 대화 안의 모델은 스스로 깨어날 수 없어
    다시 시작되지 않았다(12-23 사용자). Bridge 서버가 대신 시계를 보고 있다가 보낸다.

예약 하나(schedule.json 의 items):
  id · sid · text(보낼 글) · when("reset" 한도 초기화 뒤 | "at" 정한 시각) · at(when=at 의 시각, epoch)
  target(when=reset 의 예상 초기화 시각 — 모르면 None) · auto(한도에 걸려 Bridge 가 저절로 만든 「이어 하기」)
  state("wait" 기다림 | "sent" 보냄 | "failed" 못 보냄 | "cancelled" 취소) · note(지금 상태 한 줄) · created · done_at
  pick(이어 하다가 골라야 할 것이 나오면 페르소나가 대신 고름 — server/autopick.py)
  streak(한도 → 이어 하기 → 또 한도가 몇 번 이어졌나 — AUTO_STREAK_MAX 를 넘으면 더 만들지 않는다)

한도 초기화 감지:
  · 예상 시각 = 한도에 걸릴 때 Claude Code 가 알려 준 resetsAt(rate_limit_event) → 지금 막힌 창(5시간·7일)의 resetsAt
    → 둘 다 모르면 5시간 창의 resetsAt → 그것도 없으면 PROBE_IDLE 마다 확인.
  · 예상 시각 + GRACE 가 지나면 가장 싼 모델(Haiku)에 한 단어를 보내(runner.probe_rate) 실제로 답이 오는지 본다.
    다른 세션의 응답이 예상 시각 뒤에 「허용」을 이미 알려 왔으면 확인을 건너뛴다.
  · 아직 막혀 있으면 새로 알려 준 초기화 시각(없으면 몇 분 뒤)까지 다시 기다린다. 확인 자체가 실패하면 간격을 늘려 다시.

보내기:
  · 그 세션이 작업 중이거나 권한·질문 응답을 기다리면 끝날 때까지 기다렸다 보낸다(대화가 섞이지 않게).
  · 여러 세션이 한꺼번에 깨어나면 STAGGER 초씩 띄워 보낸다.
  · 보내기는 app.deliver(화면의 「보내기」와 같은 길 — 보관 꺼내기·검토만 꼬리표·심층 검토 포함)를 쓴다.
"""
import json
import os
import threading
import time
import traceback
import uuid

from . import autopick, config, engines, i18n, runner, store, transcript

PATH = os.path.join(config.DATA, "schedule.json")
PUBLISH = None            # app.main 이 HUB.publish 를 넣어 준다
DELIVER = None            # app.main 이 넣어 준다: (sid, text) → None, 못 보내면 예외(문구)
NOTIFY = None             # app.main 이 넣어 준다: (제목, 본문, sid) → 앱 푸시

GRACE = 45                # 예상 초기화 시각 뒤 이만큼 기다렸다 확인(시계 차이·서버 반영 지연)
STAGGER = 3               # 한꺼번에 깨어날 때 세션 사이 간격(초)
TICK = 10
PROBE_IDLE = 15 * 60      # 초기화 시각을 모를 때 확인 간격
RETRY = (120, 300, 600, 900)   # 확인 실패(통신 등) 뒤 다시 확인까지
STILL_BLOCKED = 10 * 60   # 확인했더니 아직 막혔는데 새 초기화 시각을 모를 때
AUTO_STREAK_MAX = 4       # 한도 → 자동 이어 하기 → 또 한도가 이만큼 이어지면 더 만들지 않음
KEEP_DONE = 60            # 끝난 예약은 이만큼만 남긴다
TEXT_MAX = 20000

RESUME_KO = ("[Bridge 자동 이어 하기] 요금제 사용 한도가 초기화되었습니다. 한도 때문에 중간에 멈춘 작업을 이어서 진행해 주세요 — "
             "직전까지 하던 일과 남은 단계를 확인하고 계속하세요. 이미 끝난 작업이면 결과만 짧게 정리해 주세요.")
RESUME_EN = ("[Bridge auto-resume] Your plan's usage limit has reset. Please continue the work that stopped because of the limit — "
             "check what you were doing and the remaining steps, then carry on. If it was already finished, just summarize the result briefly.")

_lock = threading.RLock()
_items = None
_probe = {"t": 0.0, "answered": False, "status": "", "why": ""}
_wake = threading.Event()


def resume_text():
    return RESUME_EN if i18n.en() else RESUME_KO


# ---------------------------------------------------------------- 저장

def _load():
    global _items
    if _items is None:
        try:
            with open(PATH, encoding="utf-8") as f:
                _items = [x for x in (json.load(f).get("items") or []) if isinstance(x, dict) and x.get("id")]
        except (OSError, ValueError):
            _items = []
    return _items


def _save():
    items = _load()
    done = [x for x in items if x.get("state") != "wait"]
    if len(done) > KEEP_DONE:
        drop = {x["id"] for x in sorted(done, key=lambda x: x.get("done_at") or 0)[: len(done) - KEEP_DONE]}
        items[:] = [x for x in items if x["id"] not in drop]
    try:
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)
    except OSError:
        traceback.print_exc()


def _pub():
    if PUBLISH:
        try:
            PUBLISH({"t": "sched", "items": view()})
        except Exception:
            pass


def _audit(msg):
    try:
        with open(os.path.join(config.DATA, "logs", "audit.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "sched " + msg + "\n")
    except Exception:
        pass


def view(everything=False):
    """화면에 줄 목록 — 기다리는 것 전부 + 최근에 끝난 것(하루, everything 이면 남겨 둔 것 전부 — 최근 KEEP_DONE 개)."""
    now = time.time()
    with _lock:
        out = []
        for x in _load():
            if everything or x.get("state") == "wait" or now - (x.get("done_at") or 0) < 86400:
                d = dict(x)
                d["note"] = i18n.tr(d.get("note") or "")
                d["eta"] = eta(x, now)
                out.append(d)
        return out


def eta(x, now=None):
    """이 예약이 언제쯤 보내질지(화면 표시용, epoch) — 모르면 None."""
    if x.get("state") != "wait":
        return None
    if x.get("when") == "at":
        return x.get("at")
    t = x.get("target")
    if not t:
        t = reset_target(now)
        t = t if t and t > now else None
    return (t + GRACE) if t else None


# ---------------------------------------------------------------- 한도 상태

def _win_blocked(w):
    return bool(w) and (w.get("status") == "rejected" or (w.get("utilization") or 0) >= 1)


def reset_target(now=None):
    """지금 한도 정보로 본 「다음 초기화」 시각: 막힌 창이 있으면 그중 가장 늦게 풀리는 것, 없으면 5시간 창."""
    now = now or time.time()
    wins = [w for w in (runner.RATE.get("five_hour"), runner.RATE.get("seven_day")) if w]
    blocked = [w.get("resetsAt") for w in wins if _win_blocked(w) and (w.get("resetsAt") or 0) > now - 6 * 3600]
    if blocked:
        return max(blocked)
    fh = runner.RATE.get("five_hour") or {}
    return fh.get("resetsAt") or None


def _rate_allows_since(t):
    """t 뒤에 받은 한도 값이 「허용」인가(다른 세션이 이미 응답을 받았다 = 초기화됨)."""
    if (runner.RATE.get("ts") or 0) <= t:
        return False
    wins = [w for w in (runner.RATE.get("five_hour"), runner.RATE.get("seven_day")) if w]
    return bool(wins) and not any(_win_blocked(w) for w in wins)


def _check_now():
    """Claude 가 지금 답하나 — 확인 결과를 1분 동안 함께 쓴다(여러 예약이 같은 순간에 묻지 않게). → (답함?, 까닭)"""
    if time.time() - _probe["t"] < 60:
        return _probe["answered"], _probe["why"]
    t0 = time.time() - 1
    ok, why = runner.probe_rate()
    lp = runner.LAST_PROBE
    if (lp.get("ts") or 0) < t0:      # 이번에 확인하지 못함(다른 확인이 도는 중·CLI 없음) — 예전 결과를 믿지 않는다
        return False, why or "확인하지 못했습니다"
    answered = bool(lp.get("answered")) and lp.get("status") != "rejected"
    if not answered and not why:
        why = lp.get("error") or "한도가 아직 풀리지 않았습니다"
    _probe.update(t=time.time(), answered=answered, why=why if not answered else "")
    return answered, _probe["why"]


# ---------------------------------------------------------------- 만들기·고치기

def add(sid, text="", when="reset", at=None, auto=False, target=None, streak=0, note="", pick=None):
    s = store.session(sid)
    if not s:
        raise ValueError("세션이 없습니다")
    if when not in ("reset", "at"):
        raise ValueError("when 은 reset 또는 at 입니다")
    if when == "reset" and not engines.is_claude(s):
        raise ValueError("한도 초기화 예약은 Claude 세션에만 씁니다 — 시각을 정해 예약하세요")
    if when == "at":
        try:
            at = float(at)
        except (TypeError, ValueError):
            raise ValueError("보낼 시각이 없습니다")
        if at < time.time() - 60:
            raise ValueError("이미 지난 시각입니다")
    if when == "reset" and not target:
        t = reset_target()
        target = t if t and t > time.time() else None    # 지금 알고 있는 다음 초기화(모르면 확인해서 정함)
    text = (text or "").strip()[:TEXT_MAX] or resume_text()
    x = {"id": uuid.uuid4().hex[:12], "sid": sid, "text": text, "when": when, "at": at if when == "at" else None,
         "target": target, "auto": bool(auto), "state": "wait", "note": note, "created": time.time(), "done_at": None,
         "streak": int(streak or 0), "checks": 0, "next_check": 0,
         "pick": autopick.usable(s) and bool(store.settings().get("auto_pick") if pick is None else pick)}
    with _lock:
        _load().append(x)
        _save()
    _audit("add %s %s %s auto=%s target=%s at=%s chars=%d" % (x["id"], sid, when, auto, target, x["at"], len(text)))
    _pub()
    _wake.set()
    return x


def find(iid):
    with _lock:
        return next((x for x in _load() if x["id"] == iid), None)


def update(iid, text=None, when=None, at=None, pick=None):
    with _lock:
        x = find(iid)
        if not x or x.get("state") != "wait":
            raise ValueError("이미 끝났거나 없는 예약입니다")
        if text is not None:
            x["text"] = text.strip()[:TEXT_MAX] or resume_text()
        if when in ("reset", "at"):
            if when == "reset" and not engines.is_claude(store.session(x["sid"])):
                raise ValueError("한도 초기화 예약은 Claude 세션에만 씁니다")
            if when == "at":
                try:
                    at = float(at)
                except (TypeError, ValueError):
                    raise ValueError("보낼 시각이 없습니다")
                x["at"] = at
            elif x.get("when") != "reset":
                x["at"] = None
                t = reset_target()
                x["target"] = t if t and t > time.time() else None
            x["when"] = when
            x["next_check"] = 0
        if pick is not None:
            x["pick"] = bool(pick) and autopick.usable(store.session(x["sid"]))
        x["auto"] = False if text is not None else x.get("auto")   # 손으로 고친 것은 사용자 예약
        _save()
    _pub()
    _wake.set()
    return x


def _finish(x, state, note):
    x["state"], x["note"], x["done_at"] = state, note, time.time()


def cancel(iid):
    with _lock:
        x = find(iid)
        if not x or x.get("state") != "wait":
            return False
        _finish(x, "cancelled", "취소함")
        _save()
    _audit("cancel %s %s" % (iid, x["sid"]))
    _pub()
    return True


def fire_now(iid):
    """기다리지 않고 지금 보내기(세션이 작업 중이면 끝난 뒤 바로)."""
    with _lock:
        x = find(iid)
        if not x or x.get("state") != "wait":
            raise ValueError("이미 끝났거나 없는 예약입니다")
        x["force"] = True
        _save()
    _wake.set()
    return x


def clear_done():
    with _lock:
        _load()[:] = [x for x in _load() if x.get("state") == "wait"]
        _save()
    _pub()


def drop_session(sid):
    """세션을 지울 때 — 기다리던 예약도 취소."""
    with _lock:
        hit = False
        for x in _load():
            if x["sid"] == sid and x.get("state") == "wait":
                _finish(x, "cancelled", "세션이 지워짐")
                hit = True
        if hit:
            _save()
    if hit:
        _pub()


def pending_for(sid):
    with _lock:
        return [x for x in _load() if x["sid"] == sid and x.get("state") == "wait"]


# ---------------------------------------------------------------- 한도에 걸림 → 자동 이어 하기

def on_limit(sid, info=None, text=""):
    """runner 가 부른다: 이 세션의 턴이 한도 때문에 끝났다. 설정 auto_resume(기본 켬)이면 「초기화 뒤 이어 하기」를 만든다."""
    try:
        s = store.session(sid)
        if not s or not engines.is_claude(s):
            return None
        info = info or {}
        target = info.get("resetsAt") or reset_target()
        if target and target < time.time() - 60:
            target = None
        _audit("limit %s type=%s resets=%s text=%s" % (sid, info.get("rateLimitType") or "-", target, (text or "")[:120].replace("\n", " ")))
        # 화면이 「한도에 걸려 멈춤 — 풀리면 바로 이어 하기」 막대를 보이게(다음 턴이 한도 없이 끝나면 runner 가 지운다)
        store.update_session(sid, limit_hit=time.time(), limit_reset=target)
        if PUBLISH:
            PUBLISH({"t": "sess", "sid": sid, "sess": runner.public_session(sid), "quiet": True})
        if store.settings().get("auto_resume") is False:
            return None
        if pending_for(sid):          # 이미 기다리는 예약(사용자가 정한 글 포함)이 있으면 그것이 이어 간다
            for x in pending_for(sid):
                if x.get("when") == "reset" and target and not x.get("target"):
                    x["target"] = target
            return None
        with _lock:
            last = max((x for x in _load() if x["sid"] == sid and x.get("auto")), key=lambda x: x.get("created") or 0, default=None)
        streak = 0
        if last and last.get("state") == "sent" and time.time() - (last.get("done_at") or 0) < 30 * 60:
            streak = (last.get("streak") or 0) + 1   # 이어 하기를 보내자마자 또 한도 — 연속
        if streak >= AUTO_STREAK_MAX:
            if PUBLISH:
                PUBLISH({"t": "note", "sid": sid, "level": "warn",
                         "text": i18n.tr("한도 초기화 뒤 자동 이어 하기가 %d번 잇달아 다시 한도에 걸려 더 예약하지 않습니다 — 직접 예약하거나 보내세요") % streak}, sid)
            return None
        x = add(sid, resume_text(), "reset", auto=True, target=target, streak=streak, note="한도에 걸려 자동으로 예약함",
                pick=True if autopick.state(sid) else None)       # 자동 선택으로 돌던 중 다시 한도 — 다음에도 이어서
        if PUBLISH:
            when = time.strftime("%m-%d %H:%M", time.localtime(target)) if target else i18n.tr("확인되는 대로")
            PUBLISH({"t": "note", "sid": sid, "level": "warn",
                     "text": i18n.tr("한도에 걸려 멈췄습니다 — 한도가 초기화되면({}) Bridge 가 이 세션에 「이어서 진행」을 보냅니다. 머리줄 「한도 뒤 이어 하기」에서 글을 고치거나 취소할 수 있습니다").replace("{}", when)}, sid)
        return x
    except Exception:
        traceback.print_exc()
        return None


# ---------------------------------------------------------------- 시계

def _due(x, now):
    """보낼 때가 됐나 — when=reset 이면 필요할 때 Claude 에 확인한다. 상태 글(note)도 여기서 고친다."""
    if x.get("force"):
        return True
    if x.get("when") == "at":
        return now >= (x.get("at") or 0)
    target = x.get("target")
    if target and now < target + GRACE:
        return False                  # 화면은 eta 로 「예상 … 뒤」를 보인다 — note 는 바뀐 일이 있을 때만
    if now < (x.get("next_check") or 0):
        return False
    if target and _rate_allows_since(target):
        return True
    answered, why = _check_now()
    x["checks"] = (x.get("checks") or 0) + 1
    if answered:
        if target or x.get("auto") or x.get("blocked_seen"):
            return True
        # 막히지 않은 때 만든 「다음 초기화 때」 예약인데 만들 때 초기화 시각을 몰랐다 — 방금 알게 된 시각까지 기다린다
        nt = reset_target(now)
        if nt and nt > now + 30:
            x["target"] = nt
            return False
        return True
    x["blocked_seen"] = True
    nt = reset_target(now)
    if nt and nt > now + 30 and nt != target:
        x["target"], x["next_check"] = nt, 0
        x["note"] = "아직 한도 — 다음 초기화(%s) 뒤 다시" % time.strftime("%m-%d %H:%M", time.localtime(nt))
    elif "한도" in (why or "") or "limit" in (why or "").lower():
        x["next_check"] = now + (STILL_BLOCKED if target else PROBE_IDLE)
        x["note"] = "아직 한도 — %s에 다시 확인" % time.strftime("%H:%M", time.localtime(x["next_check"]))
    else:
        n = min(len(RETRY) - 1, max(0, x["checks"] - 1))
        x["next_check"] = now + RETRY[n]
        x["note"] = "확인 못 함(%s) — %s에 다시" % ((why or "")[:80], time.strftime("%H:%M", time.localtime(x["next_check"])))
    return False


def _busy(sid):
    r = runner.RUNS.get(sid)
    s = store.session(sid) or {}
    if s.get("handoff") and not (r and r.alive()) and transcript.recently_written(sid, s.get("cwd"), 120):
        return "데스크톱·터미널에서 쓰는 중 — 그쪽이 멈추면 보냄"
    if not r:
        return ""
    if r.pending:
        return "응답을 기다리는 요청이 있어 처리된 뒤 보냄"
    if r.state in ("busy", "starting") or r.turn_active or r.unechoed:
        return "세션이 작업 중 — 끝나면 보냄"
    return ""


def tick(now=None):
    """한 번 둘러보기 — 보낸 수를 돌려준다(시험에서 직접 부른다)."""
    now = now or time.time()
    sent = 0
    changed = False
    with _lock:
        waiting = sorted((x for x in _load() if x.get("state") == "wait"),
                         key=lambda x: (x.get("when") != "at", x.get("created") or 0))
    for x in waiting:
        if x.get("state") != "wait":
            continue
        before = (x.get("note"), x.get("target"), x.get("next_check"))
        if not store.session(x["sid"]):
            with _lock:
                _finish(x, "cancelled", "세션이 없어짐")
            changed = True
            continue
        try:
            due = _due(x, now)
        except Exception as e:
            traceback.print_exc()
            due, x["note"] = False, "확인 중 오류: %s" % e
        if not due:
            changed = changed or before != (x.get("note"), x.get("target"), x.get("next_check"))
            continue
        why = _busy(x["sid"])
        if why and x.get("pick") and not autopick.state(x["sid"]) and autopick.cards(x["sid"]):
            # 이미 질문 카드를 띄우고 기다리는 중 — 카드에 페르소나가 답하면 하던 턴이 그대로 이어진다
            autopick.arm(x["sid"], x["id"])
            changed = True
            if x["text"].strip() == resume_text().strip():         # 「이어서 진행」은 따로 보낼 것이 없다
                with _lock:
                    x.pop("force", None)
                    _finish(x, "sent", "기다리던 질문을 페르소나가 이어받음")
                _audit("sent %s %s auto=%s (card)" % (x["id"], x["sid"], x.get("auto")))
                continue
        if why:
            if x.get("note") != why:
                x["note"] = why
                changed = True
            continue
        if sent:
            time.sleep(STAGGER)
        try:
            if not DELIVER:
                raise RuntimeError("보내기 연결이 없습니다")
            if x.get("pick"):
                autopick.arm(x["sid"], x["id"])
            try:
                DELIVER(x["sid"], x["text"])
            except Exception:
                autopick.disarm(x["sid"], "보내지 못함")
                raise
            with _lock:
                x.pop("force", None)
                _finish(x, "sent", "보냄")
            sent += 1
            _audit("sent %s %s auto=%s" % (x["id"], x["sid"], x.get("auto")))
            if NOTIFY:
                try:
                    s = store.session(x["sid"]) or {}
                    NOTIFY(s.get("title") or i18n.tr("세션"),
                           i18n.tr("한도가 초기화되어 이어 하기를 보냈습니다") if x.get("when") == "reset" else i18n.tr("예약한 메시지를 보냈습니다"),
                           x["sid"])
                except Exception:
                    pass
        except Exception as e:
            x["fails"] = (x.get("fails") or 0) + 1
            msg = str(e)[:200]
            if x["fails"] >= 3:
                with _lock:
                    _finish(x, "failed", "보내지 못함: %s" % msg)
            else:
                x["next_check"] = now + 60
                x["note"] = "보내지 못함(%d번째): %s — 1분 뒤 다시" % (x["fails"], msg)
            _audit("fail %s %s %s" % (x["id"], x["sid"], msg))
        changed = True
    if changed:
        with _lock:
            _save()
        _pub()
    return sent


def loop():
    while True:
        _wake.wait(TICK)
        _wake.clear()
        try:
            tick()
        except Exception:
            traceback.print_exc()
