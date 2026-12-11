"""Qwen4(vLLM :8001) 하루 사용량 — 입력(맥락) 토큰 합계·출력 토큰·호출 수.

로컬 모델은 Bridge 말고 다른 도구도 관문을 거치지 않고 바로 부를 수 있으므로,
vLLM /metrics 의 누적 카운터(컨테이너 시작부터)를 1분마다 읽어 차이를 날짜(Mac 지역 시각)·시간대별로 쌓는다.
컨테이너가 다시 뜨면(시작 시각이 바뀌거나 값이 줄면) 새 값을 통째로 더한다.
Bridge가 꺼져 있던 동안의 몫은 다시 켜졌을 때 그 날에 한꺼번에 들어간다. 첫 기록 이전 몫은 알 수 없어 「부분」으로 표시.
"""
import json
import os
import re
import threading
import time
import urllib.request

from . import config

PATH = os.path.join(config.DATA, "qwen_usage.json")
EVERY = 60
KEEP_DAYS = 60
KEYS = ("prompt", "gen", "req", "cached")

_lock = threading.Lock()
_st = {"days": {}, "last": None}
_on_change = None

_PAT = {
    "prompt": re.compile(r'^vllm:prompt_tokens_total\{[^}]*\}\s+(\S+)', re.M),
    "gen": re.compile(r'^vllm:generation_tokens_total\{[^}]*\}\s+(\S+)', re.M),
    "req": re.compile(r'^vllm:request_success_total\{[^}]*\}\s+(\S+)', re.M),
    "cached": re.compile(r'^vllm:prefix_cache_hits_total\{[^}]*\}\s+(\S+)', re.M),
    "start": re.compile(r'^process_start_time_seconds\s+(\S+)', re.M),
}


def _load():
    try:
        with open(PATH) as f:
            d = json.load(f)
        if isinstance(d.get("days"), dict):
            _st.update(d)
    except Exception:
        pass


def _save():
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(_st, f, ensure_ascii=False)
    os.replace(tmp, PATH)


def _read():
    req = urllib.request.Request(config.QWEN_METRICS, headers={"User-Agent": "bridge"})
    with urllib.request.urlopen(req, timeout=5) as r:
        txt = r.read().decode("utf-8", "replace")
    cur = {}
    for k, p in _PAT.items():
        vals = [float(x) for x in p.findall(txt)]
        if not vals:
            if k == "start":
                continue
            raise ValueError("지표 없음: " + k)
        cur[k] = sum(vals) if k != "start" else vals[0]
    m = re.search(r'model_name="([^"]+)"', txt)
    cur["model"] = m.group(1) if m else ""
    return cur


def _day(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _midnight(ts):
    t = time.localtime(ts)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def _bucket(day, now):
    d = _st["days"].get(day)
    if not d:
        d = _st["days"][day] = {k: 0 for k in KEYS}
        d["hours"] = [[0, 0] for _ in range(24)]      # 시간대별 [호출, 입력 토큰]
        d["from"] = None                             # 이 시각 이전 몫은 모름(부분 기록)
    return d


def sample(now=None):
    """한 번 읽어 쌓는다. 바뀌었으면 True."""
    now = now or time.time()
    cur = _read()
    with _lock:
        last = _st.get("last")
        day = _day(now)
        b = _bucket(day, now)
        start = cur.get("start")
        spread = True                                   # 이번 차이를 지금 시간대 막대에 넣을지
        if not last:
            spread = False                              # 시작부터 쌓인 몫 — 언제 불렸는지 몰라 날짜 합계에만
            if start and start >= _midnight(now):
                delta = {k: cur[k] for k in KEYS}       # 오늘 뜬 컨테이너 — 시작부터 전부 오늘 몫
                if b["from"] is None and not b["req"]:
                    b["from"] = start
            else:
                delta = None
                if b["from"] is None and not b["req"]:
                    b["from"] = now
        elif (start and last.get("start") and abs(start - last["start"]) > 1) or any(cur[k] < last.get(k, 0) for k in KEYS):
            delta = {k: cur[k] for k in KEYS}           # 다시 뜸 — 새 카운터를 통째로
        else:
            delta = {k: cur[k] - last.get(k, 0) for k in KEYS}
        _st["last"] = {**{k: cur[k] for k in KEYS}, "start": start, "ts": now, "model": cur["model"]}
        changed = bool(delta and any(delta.values()))
        if changed:
            for k in KEYS:
                b[k] += int(round(delta[k]))
            hr = time.localtime(now).tm_hour
        if changed and spread:
            b["hours"][hr][0] += int(round(delta["req"]))
            b["hours"][hr][1] += int(round(delta["prompt"]))
            b["hours_from"] = b.get("hours_from") or now
        for old in sorted(_st["days"])[:-KEEP_DAYS]:
            _st["days"].pop(old, None)
        _save()
    return changed


def summary(n=7):
    with _lock:
        days = sorted(_st["days"])[-n:]
        last = _st.get("last") or {}
        today = _day(time.time())
        peak = None                              # 지난 날 중 하루 총 토큰(입력+출력)이 가장 많았던 날 = 「한도」
        for d, b in _st["days"].items():
            if d == today:
                continue
            tot = b.get("prompt", 0) + b.get("gen", 0)
            if tot and (not peak or tot > peak["total"]):
                peak = {"day": d, "total": tot}
        pin, pcached, pout = (config.QWEN_PRICE + [0, 0, 0])[:3]
        return {"today": today,
                "days": [{"day": d, **_st["days"][d]} for d in days],
                "peak": peak,
                "price": {"in": pin, "cached": pcached, "out": pout, "basis": config.QWEN_PRICE_BASIS, "krw": config.USD_KRW},
                "model": last.get("model") or config.QWEN_MODEL,
                "ts": last.get("ts"), "up_since": last.get("start")}


def sampler(on_change=None):
    with _lock:
        _load()
    if not config.QWEN_METRICS:
        return
    while True:
        try:
            if sample() and on_change:
                on_change(summary())
        except Exception:
            pass
        time.sleep(EVERY)
