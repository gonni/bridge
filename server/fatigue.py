"""작업자 피로도(에너지) — 「50분 일하고 10분 쉬기」를 기준으로 지금 얼마나 지쳤는지 어림한다(12-25, 12-26 다시 씀).
아래 상태 표시줄의 에너지 막대와 별칭 색(초록 → 보라 → 빨강)이 이 값을 쓴다. 모델을 부르지 않는다.

일하는 중인지 아는 근거(Bridge 안에서 보이는 것만):
  - 요청: logs/audit.log 의 send(보내기) · respond(질문·허락에 답) · btw(곁 질문) 줄 — 늘어난 부분만 읽는다.
  - 조작: 화면이 알려 주는 키보드·마우스·터치(POST /api/activity, 1분에 한 번쯤, 시각만 — logs/activity.log).

계산: 활동과 다음 활동(없으면 지금) 사이의 틈마다
  - 8분(IDLE) 이하 = 계속 일한 것(답을 읽거나 생각하는 중). 부하 D(분) += 틈 × w
    w = 1 + 0.25 × (최근 30분 동안 요청을 보낸 세션 수 − 1, 최대 4) — 여러 갈래를 오가면 빨리 지친다. 0~6시면 ×1.3.
  - 8분 초과 = 자리를 비운 것. 마지막 활동 때부터 통째로 쉰 시간으로 친다. D ×= 0.1^(틈/10분) → 10분 쉬면 90% 회복.
  D 는 CYCLE + OVER(110분)에서 멈춘다(막대가 바닥).
에너지(%): D 0 → 100 · 50분 → 30(쉴 때) · 110분 → 0.
"""
import math
import os
import re
import threading
import time

from . import config

CYCLE = 50               # 쉬지 않고 일할 만한 시간(분)
REST = 10                # 그만큼 일한 뒤 쉴 시간(분)
LEFT = 0.1               # REST 만큼 쉬고 나서 남는 피로(= 90% 회복)
OVER = 60                # CYCLE 을 넘어 이만큼 더 일하면 에너지 0
IDLE = 8 * 60            # 활동이 이만큼 없어도 일하는 중으로 본다
LOW = 30                 # CYCLE 을 채웠을 때 남는 에너지(%)
SPAN = 24 * 3600
CONC_WIN = 30 * 60       # 「오간 세션 수」를 세는 창
MARK_GAP = 20            # 조작 기록은 이보다 촘촘히 남기지 않는다(초)
HUE0, HUE_REST, HUE_RED = 130, 285, 360   # 초록 · 보라 · 빨강
ACTS = ("send", "respond", "btw")
# (D 상한, 이름): 집중 → 곧 쉴 때 → 쉴 때 → 과로
LEVELS = ((35, "fresh"), (CYCLE, "soon"), (80, "rest"), (float("inf"), "danger"))

_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (\w[\w-]*) ([0-9a-f-]{36})\b")
_lock = threading.Lock()
_ev = []                 # 요청 [(ts, sid)] 시각 순
_pos = 0                 # audit.log 에서 읽은 곳
_ino = None
_marks = None            # 조작 시각 [ts] 시각 순(None = 아직 안 읽음)
_cache = {"t": 0.0, "v": None}


def _path():
    return os.path.join(config.DATA, "logs", "audit.log")


def _marks_path():
    return os.path.join(config.DATA, "logs", "activity.log")


def _read():
    """audit.log 에서 늘어난 줄만 읽어 활동 목록에 더한다(처음이면 끝 쪽 약 2MB만)."""
    global _pos, _ino
    p = _path()
    try:
        st = os.stat(p)
    except OSError:
        return
    if st.st_ino != _ino or st.st_size < _pos:      # 새 파일·잘림 → 처음부터
        _ino, _pos = st.st_ino, max(0, st.st_size - 2_000_000)
        _ev.clear()
    lim = time.time() - SPAN
    if st.st_size > _pos:
        with open(p, "rb") as f:
            f.seek(_pos)
            data = f.read()
        cut = data.rfind(b"\n") + 1                  # 쓰는 중인 마지막 줄은 다음에
        _pos += cut
        for raw in data[:cut].decode("utf-8", "replace").splitlines():
            m = _LINE.match(raw)
            if not m or m.group(2) not in ACTS:
                continue
            try:
                ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                continue
            if ts >= lim:
                _ev.append((ts, m.group(3)))
    while _ev and _ev[0][0] < lim:
        _ev.pop(0)


def _load_marks():
    """서버가 다시 떠도 이어지게 저장해 둔 조작 시각을 읽는다. 하루 지난 줄은 이때 지운다."""
    global _marks
    if _marks is not None:
        return
    _marks = []
    p, lim, old = _marks_path(), time.time() - SPAN, 0
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    ts = float(line)
                except ValueError:
                    old += 1
                    continue
                if ts >= lim:
                    _marks.append(ts)
                else:
                    old += 1
        _marks.sort()
        if old:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines("%d\n" % ts for ts in _marks)
            os.replace(tmp, p)
    except OSError:
        pass


def mark(ago=0):
    """화면에서 사용자가 움직였다(키보드·마우스·터치). ago = 마지막 조작이 몇 초 전인지."""
    try:
        ago = float(ago)
    except (TypeError, ValueError):
        ago = 0.0
    if not math.isfinite(ago):
        ago = 0.0
    ts = time.time() - min(max(ago, 0.0), 600.0)
    with _lock:
        _load_marks()
        if any(abs(ts - x) < MARK_GAP for x in _marks[-3:]):      # 여러 창·기기가 함께 알려도 한 번만
            return
        _marks.append(ts)
        _marks.sort()
        lim = time.time() - SPAN
        while _marks and _marks[0] < lim:
            _marks.pop(0)
        _cache["v"] = None
        try:
            with open(_marks_path(), "a", encoding="utf-8") as f:
                f.write("%d\n" % ts)
        except OSError:
            pass


def hue_of(d):
    """피로(분) → 색상각: 0 초록 → CYCLE 보라 → CYCLE+OVER 빨강."""
    if d <= CYCLE:
        return HUE0 + (HUE_REST - HUE0) * d / CYCLE
    return HUE_REST + (HUE_RED - HUE_REST) * min(1.0, (d - CYCLE) / OVER)


def energy_of(d):
    """피로(분) → 남은 에너지(%): 0 → 100, CYCLE → LOW, CYCLE+OVER → 0."""
    if d <= CYCLE:
        return 100 - (100 - LOW) * d / CYCLE
    return LOW * max(0.0, 1 - (d - CYCLE) / OVER)


def _weight(reqs, t):
    sids = {s for ts, s in reqs if 0 <= t - ts <= CONC_WIN}
    w = 1 + 0.25 * min(4, max(0, len(sids) - 1))
    return w * 1.3 if time.localtime(t).tm_hour < 6 else w


def score(events, now, running=0, marks=()):
    """요청 [(ts, sid)] · 조작 시각 [ts] · 지금 도는 세션 수 → 피로도 정보. 시험에서 직접 부른다."""
    reqs = sorted(e for e in events if now - SPAN <= e[0] <= now)
    ts = sorted([e[0] for e in reqs] + [m for m in marks if now - SPAN <= m <= now])
    lt = time.localtime(now)
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    debt = today = 0.0
    since = ts[0] if ts else None                    # 이어지는 작업이 시작된 때
    for a, b in zip(ts, ts[1:] + [now]):
        gap = b - a
        if gap <= IDLE:
            debt = min(CYCLE + OVER, debt + gap / 60 * _weight(reqs, a))
            today += max(0.0, b - max(a, midnight))
        else:
            debt *= LEFT ** (gap / 60 / REST)
            since = b
    idle = now - ts[-1] if ts else None
    resting = idle is None or idle > IDLE
    rest = int(idle // 60) if resting and idle is not None else 0
    level = next(name for lim, name in LEVELS if debt < lim)
    return {"energy": round(energy_of(debt)), "debt_min": round(debt, 1), "hue": round(hue_of(debt)), "level": level,
            "resting": resting, "streak_min": 0 if resting else int((now - since) // 60),
            "rest_min": rest, "idle_min": int(idle // 60) if idle is not None else None,
            # 지금 속도로 다음 휴식까지 · 90% 회복까지 더 쉴 시간
            "work_left_min": max(0, math.ceil((CYCLE - debt) / _weight(reqs, now))),
            "rest_left_min": max(0, REST - rest) if resting and idle is not None else 0 if resting else REST,
            "today_min": int(today // 60), "sessions_30m": len({s for t, s in reqs if now - t <= CONC_WIN}),
            "running": running, "cycle": CYCLE, "rest": REST, "idle": IDLE // 60, "ts": int(now)}


def _running():
    from . import runner
    n = 0
    for r in list(runner.RUNS.values()):
        try:
            d = r.summary()
        except Exception:
            continue
        if d.get("pending") or d.get("state") in ("busy", "starting"):
            n += 1
    return n


def view(max_age=20):
    with _lock:
        now = time.time()
        if _cache["v"] and now - _cache["t"] < max_age:
            return _cache["v"]
        try:
            _read()
        except OSError:
            pass
        _load_marks()
        v = score(list(_ev), now, _running(), list(_marks))
        _cache.update(t=now, v=v)
        return v
