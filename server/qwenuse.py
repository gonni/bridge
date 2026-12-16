"""Qwen4(vLLM :8001) 하루 사용량 — 입력(맥락) 토큰 합계·출력 토큰·호출 수.

로컬 모델은 Bridge 말고 다른 도구도 관문을 거치지 않고 바로 부를 수 있으므로,
vLLM /metrics 의 누적 카운터(컨테이너 시작부터)를 1분마다 읽어 차이를 날짜(Mac 지역 시각)·시간대별로 쌓는다.
컨테이너가 다시 뜨면(시작 시각이 바뀌거나 값이 줄면) 새 값을 통째로 더한다.
Bridge가 꺼져 있던 동안의 몫은 다시 켜졌을 때 그 날에 한꺼번에 들어간다. 첫 기록 이전 몫은 알 수 없어 「부분」으로 표시.

지표 주소(BRIDGE_QWEN_METRICS)가 없는 관문(회사 LLM 게이트웨이 등)은 「직접 세기」로 간다 — 아래 「관문 방식」.
  · 토큰·호출 수: Bridge 가 부른 것만 센다(세션 응답 끝의 usage + 보조 모델 호출의 usage). 다른 도구가 같은 열쇠로 쓴 양은 알 수 없다.
  · 금액·분당 한도: 관문(LiteLLM)이 응답 머리글에 실어 주는 값(x-litellm-key-spend = 이 열쇠의 누적 사용액, x-ratelimit-*)을 읽는다.
    사용량 조회 API(/key/info 등)는 보통 열쇠 권한으로 막혀 있어 쓰지 않는다. 머리글이 없는 관문이면 금액 칸만 빠진다.
  · 모델 단가·맥락 한도: 관문의 /model/info · /v1/models 가 알려 주는 값.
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


# ---------------------------------------------------------------- 관문 방식(지표 주소 없이 직접 세기)

PING_EVERY = 900          # 열쇠 사용액을 다시 읽는 간격(초) — 쓴 직후에는 1분 안에
INFO_EVERY = 3600         # 모델 단가·맥락 한도를 다시 읽는 간격
_gw = {"info": {}, "info_t": 0.0, "ping_t": 0.0, "dirty": False, "spend_dirty": False, "no_spend": False}


def gateway_mode():
    """지표 주소가 없고 관문 엔진이 켜져 있으면 Bridge 가 직접 센다."""
    return bool(config.QWEN_ON and not config.QWEN_METRICS)


def _get_json(path, timeout=8):
    key = config.read_key(config.QWEN_KEY_FILE)
    h = {"User-Agent": "bridge"}
    if key:
        h["Authorization"] = "Bearer " + key
    with urllib.request.urlopen(urllib.request.Request(config.QWEN_BASE_URL + path, headers=h), timeout=timeout) as r:
        return json.load(r)


def refresh_info():
    """관문이 알려 주는 모델마다의 단가(토큰당 USD) · 맥락 한도 · 분당 호출 한도. 못 읽으면 앞 값을 둔다."""
    info = {}
    try:
        for m in _get_json("/v1/models").get("data") or []:
            if isinstance(m, dict) and m.get("id"):
                info[m["id"]] = {"ctx": int(m.get("max_input_tokens") or 0)}
    except Exception:
        pass
    try:
        for m in _get_json("/model/info").get("data") or []:
            name, mi, lp = m.get("model_name"), m.get("model_info") or {}, m.get("litellm_params") or {}
            if not name:
                continue
            one = info.setdefault(name, {"ctx": 0})
            one["ctx"] = one["ctx"] or int(mi.get("max_input_tokens") or 0)
            one["in"] = float(mi.get("input_cost_per_token") or lp.get("input_cost_per_token") or 0)
            one["out"] = float(mi.get("output_cost_per_token") or lp.get("output_cost_per_token") or 0)
            one["rpm"] = int(lp.get("rpm") or mi.get("rpm") or 0)
    except Exception:
        pass
    _gw["info_t"] = time.time()
    if info:
        _gw["info"] = info
    return _gw["info"]


def ctx_window(model):
    """관문이 알려 준 그 모델의 입력 한도(토큰). 모르면 0."""
    return int((_gw["info"].get(model or "") or {}).get("ctx") or 0)


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def seen(headers, now=None):
    """관문 응답의 머리글에서 열쇠 누적 사용액·분당 한도를 읽어 둔다(Bridge 가 직접 부른 호출마다)."""
    if not gateway_mode() or headers is None:
        return
    spend = _num(headers.get("x-litellm-key-spend"))
    lim, rem = _num(headers.get("x-ratelimit-limit-requests")), _num(headers.get("x-ratelimit-remaining-requests"))
    now = now or time.time()
    with _lock:
        if spend is not None:
            k = _st.get("key") or {}
            day = _day(now)
            if k.get("day") != day:                      # 날이 바뀜 — 어제 마지막 값부터가 오늘 몫
                k["day"], k["day0"] = day, k.get("spend", spend)
            if spend < k.get("day0", 0):                 # 관문에서 사용액이 초기화됨
                k["day0"] = 0.0
            k["spend"], k["ts"] = spend, now
            _st["key"] = k
            _bucket(day, now)["spend"] = round(spend - k["day0"], 6)
            _gw["spend_dirty"] = False
            _gw["dirty"] = True
        if lim:
            _st["rpm"] = {"limit": int(lim), "remaining": int(rem) if rem is not None else None, "ts": now}


def note(model, prompt, gen, cached=0, headers=None, now=None):
    """관문 모델 호출 하나를 센다(세션 응답 · 보조 모델 호출). 지표 주소가 있으면 거기서 세므로 아무것도 안 한다."""
    if not gateway_mode():
        return
    prompt, gen, cached = int(prompt or 0), int(gen or 0), int(cached or 0)
    now = now or time.time()
    if prompt or gen:
        pr = _gw["info"].get(model or "") or {}
        with _lock:
            b = _bucket(_day(now), now)
            b["prompt"] += prompt
            b["gen"] += gen
            b["cached"] += cached
            b["req"] += 1
            hr = time.localtime(now).tm_hour
            b["hours"][hr][0] += 1
            b["hours"][hr][1] += prompt
            if b.get("from") is None:
                b["from"] = now
            b["hours_from"] = b.get("hours_from") or now
            b["cost"] = round(b.get("cost", 0.0) + prompt * pr.get("in", 0) + gen * pr.get("out", 0), 6)
            m = b.setdefault("models", {}).setdefault(model or "?", {"prompt": 0, "gen": 0, "req": 0})
            m["prompt"] += prompt
            m["gen"] += gen
            m["req"] += 1
            _gw["dirty"] = True
            _gw["spend_dirty"] = True                    # 세션 호출은 머리글을 볼 수 없다 — 곧 한 번 읽는다
    if headers is not None:
        seen(headers, now)


def note_openai(url, model, d, headers):
    """보조 모델(OpenAI 형식) 호출 하나를 센다 — 관문과 같은 서버로 부른 것만. 세는 일 때문에 호출이 깨지지 않게 조용히."""
    try:
        from urllib.parse import urlsplit
        if not gateway_mode() or urlsplit(url).netloc != urlsplit(config.QWEN_BASE_URL).netloc:
            return
        u = d.get("usage") or {}
        note(d.get("model") or model, u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0,
             ((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0), headers)
    except Exception:
        pass


def ping(timeout=30):
    """한 토큰짜리 호출로 관문 머리글(열쇠 사용액·분당 한도)을 읽는다. 사용액을 안 주는 관문이면 다시 묻지 않는다."""
    key = config.read_key(config.QWEN_KEY_FILE)
    body = {"model": config.QWEN_MODEL, "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}
    h = {"Content-Type": "application/json", "User-Agent": "bridge"}
    if key:
        h["Authorization"] = "Bearer " + key
    _gw["ping_t"] = time.time()
    req = urllib.request.Request(config.QWEN_BASE_URL + "/v1/chat/completions", data=json.dumps(body).encode(), headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()
        if r.headers.get("x-litellm-key-spend") is None:
            _gw["no_spend"] = True
        seen(r.headers)


def _gateway_tick(on_change):
    now = time.time()
    if now - _gw["info_t"] > INFO_EVERY:
        refresh_info()
    if not _gw["no_spend"] and (now - _gw["ping_t"] > PING_EVERY or (_gw["spend_dirty"] and now - _gw["ping_t"] > 60)):
        try:
            ping()
        except Exception:
            pass
    if _gw["dirty"]:
        _gw["dirty"] = False
        with _lock:
            _save()
        if on_change:
            on_change(summary())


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
    if not config.QWEN_METRICS and not _st["days"] and not gateway_mode():   # 지표 주소도 관문 엔진도 없고 모아 둔 것도 없으면 칸을 숨긴다
        return None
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
        out = {"today": today,
               "days": [{"day": d, **_st["days"][d]} for d in days],
               "peak": peak,
               "price": {"in": pin, "cached": pcached, "out": pout, "basis": config.QWEN_PRICE_BASIS, "krw": config.USD_KRW},
               "model": last.get("model") or config.QWEN_MODEL,
               "label": config.QWEN_LABEL,
               "ts": last.get("ts"), "up_since": last.get("start")}
        if gateway_mode():
            # 직접 세기: 토큰은 Bridge 가 부른 것만, 금액은 관문이 알려 준 이 열쇠의 누적 사용액(다른 도구 몫 포함)
            names = dict(config.QWEN_MODELS)
            out.update(src="bridge", model=config.QWEN_LABEL, key=_st.get("key"), rpm=_st.get("rpm"),
                       names=names,
                       prices={m: {"in": round(v.get("in", 0) * 1e6, 4), "out": round(v.get("out", 0) * 1e6, 4), "rpm": v.get("rpm") or 0}
                               for m, v in _gw["info"].items() if m in names and (v.get("in") or v.get("out") or v.get("rpm"))})
        return out


def sampler(on_change=None):
    with _lock:
        _load()
    while True:
        try:
            if gateway_mode():                   # 관문 방식 — 직접 센 것을 몇 초마다 알리고, 사용액을 가끔 다시 읽는다
                _gateway_tick(on_change)
                time.sleep(5)
                continue
            if not config.QWEN_METRICS:          # 지표 주소도 관문 엔진도 없으면 쉰다(설정에서 나중에 넣을 수 있다)
                time.sleep(EVERY)
                continue
            if sample() and on_change:
                on_change(summary())
        except Exception:
            pass
        time.sleep(EVERY)
