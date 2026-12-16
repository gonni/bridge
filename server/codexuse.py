"""Codex 사용 한도 — Codex CLI 가 제 기록에 남기는 값을 읽는다(모델 호출 없음).

Codex 는 응답할 때마다 기록 파일(<CODEX_HOME>/sessions/YYYY/MM/DD/rollout-*.jsonl)의 token_count 사건에
rate_limits(창마다 used_percent · window_minutes · resets_at, 요금제 이름)를 적는다. Bridge 세션이든 터미널·데스크톱 앱이든
이 Mac 에서 Codex 를 쓴 것이면 모두 남으므로, 가장 최근 값을 1분마다(와 Bridge 의 Codex 턴이 끝난 직후) 읽어 아래 상태 줄에 보인다.
창은 요금제마다 다르다 — 5시간(300분)·7일(10080분) 가운데 있는 것만 온다.
"""
import json
import os
import threading
import time
from datetime import datetime

from . import config

EVERY = 60
DAYS_BACK = 7            # 이만큼 지난 날짜 폴더까지 거슬러 찾는다
MAX_FILES = 40           # 한 번에 들여다보는 최근 파일 수
TAIL = 512 * 1024        # 파일 끝에서 읽는 양 — 한도 값은 턴이 끝날 때마다 뒤쪽에 적힌다
MARK = b'"rate_limits":{'

_lock = threading.Lock()
_st = {"v": None, "sig": None}
_wake = threading.Event()


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return 0.0


def _recent_files():
    """최근 날짜 폴더의 기록 파일을 바뀐 시각이 늦은 것부터."""
    root = os.path.join(config.CODEX_HOME, "sessions")
    days = []
    try:
        for y in sorted(os.listdir(root), reverse=True)[:2]:
            for m in sorted(os.listdir(os.path.join(root, y)), reverse=True):
                for d in sorted(os.listdir(os.path.join(root, y, m)), reverse=True):
                    days.append(os.path.join(root, y, m, d))
                    if len(days) >= DAYS_BACK:
                        raise StopIteration
    except StopIteration:
        pass
    except OSError:
        pass
    out = []
    for day in days:
        try:
            with os.scandir(day) as it:
                found = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in it
                         if e.name.startswith("rollout-") and e.name.endswith(".jsonl")]
        except OSError:
            continue
        out += sorted(found, reverse=True)
        if len(out) >= MAX_FILES:       # 날짜 폴더는 최근 것부터라, 채워졌으면 더 옛 폴더는 안 본다
            break
    return out[:MAX_FILES]


def _last_limits(path, size):
    """파일 끝쪽에서 가장 마지막 rate_limits → (사건 시각, 값). 없으면 None."""
    try:
        with open(path, "rb") as f:
            if size > TAIL:
                f.seek(size - TAIL)
                f.readline()
            data = f.read()
    except OSError:
        return None
    pos = data.rfind(MARK)
    while pos >= 0:
        a = data.rfind(b"\n", 0, pos) + 1
        b = data.find(b"\n", pos)
        try:
            o = json.loads(data[a:b if b >= 0 else len(data)])
            rl = (o.get("payload") or {}).get("rate_limits")
            if isinstance(rl, dict):
                return _ts(o.get("timestamp")), rl
        except ValueError:
            pass
        pos = data.rfind(MARK, 0, a)
    return None


def _window(w, ts):
    if not isinstance(w, dict) or w.get("used_percent") is None:
        return None
    reset = w.get("resets_at") or ((ts + w["resets_in_seconds"]) if w.get("resets_in_seconds") is not None else None)
    return {"minutes": int(w.get("window_minutes") or 0), "utilization": round(float(w["used_percent"]) / 100.0, 4),
            "resetsAt": int(reset) if reset else None}


def scan():
    """가장 최근 한도 값을 다시 읽는다. 바뀌었으면 True."""
    files = _recent_files()
    sig = tuple(files[:3])
    with _lock:
        if sig == _st["sig"]:
            return False
    best = None
    hits = 0
    for _mt, size, path in files:
        got = _last_limits(path, size)
        if not got:
            continue
        if not best or got[0] > best[0]:
            best = got
        hits += 1
        if hits >= 3:                   # 바뀐 시각이 늦은 파일 셋이면 가장 최근 값은 그 안에 있다
            break
    v = None
    if best:
        ts, rl = best
        wins = sorted([w for w in (_window(rl.get("primary"), ts), _window(rl.get("secondary"), ts)) if w],
                      key=lambda w: w["minutes"])
        cr = rl.get("credits") if isinstance(rl.get("credits"), dict) else None
        v = {"windows": wins, "plan": rl.get("plan_type") or "", "ts": ts,
             "reached": rl.get("rate_limit_reached_type") or "",
             "credits": {"has": bool(cr.get("has_credits")), "unlimited": bool(cr.get("unlimited")), "balance": cr.get("balance")} if cr else None}
    with _lock:
        changed = v != _st["v"]
        _st["v"], _st["sig"] = v, sig
    return changed


def summary():
    """화면에 보낼 값. Codex 엔진을 껐으면 None(칸을 숨긴다), 켰는데 기록이 없으면 빈 값(칸은 보이고 「–」)."""
    if config.CODEX_OFF or not config.CODEX_BIN:
        return None
    with _lock:
        return dict(_st["v"]) if _st["v"] else {"windows": [], "plan": "", "ts": 0, "reached": "", "credits": None}


def poke():
    """Bridge 의 Codex 턴이 끝났다 — 곧바로 다시 읽는다."""
    _wake.set()


def sampler(on_change=None):
    while True:
        try:
            if not config.CODEX_OFF and config.CODEX_BIN and scan() and on_change:
                on_change(summary())
        except Exception:
            pass
        if _wake.wait(EVERY):
            _wake.clear()
            time.sleep(2)               # Codex 가 기록을 마저 쓸 틈
