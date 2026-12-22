"""로컬 모델들이 지금 살아 있는지 — 뒤에서 주기적으로 확인하고, 꺼져 있는 동안 그 모델을 쓰는 기능을 멈춘다.

GPU 서버의 추론 서버(vLLM 등)는 다른 큰 작업에 자리를 내주거나, GPU 한 장에 모델을 번갈아 올리느라(Qwen4 ↔ Muse)
몇 분~몇 시간씩 내려가 있을 때가 있다. 그동안 제목 짓기·업무 지도 동기화·요약이 계속 부르면 연결 거부가 쌓이고,
화면에서는 왜 안 되는지 알 수 없다.

  · 지켜볼 모델: config.LOCAL_LLMS(BRIDGE_LOCAL_LLMS, 없으면 BRIDGE_LLM_URL 하나) — 모델마다 그 주소의 /models(BRIDGE_LOCAL_LLM_HEALTH 로 따로 정하면 그 주소).
    목록에 그 모델 이름이 없으면(같은 포트에 다른 모델이 떠 있음) 꺼진 것으로 본다.
    하나도 없으면 「정하지 않음」(on = False) — 화면에 아무것도 보이지 않는다.
  · 하나라도 꺼져 있으면 DOWN_EVERY 초, 모두 살아 있으면 UP_EVERY 초마다 다시 본다. 실제 호출이 연결 실패로 끝나면(note_fail) 곧바로 다시 본다.
  · 바뀔 때마다 화면에 {"t": "llm", "llm": status()} 를 알린다(상태 표시줄).
  · 「활성 모델」 = 살아 있는 것 가운데 목록 앞쪽 것. 어느 기능이 어느 모델을 쓸지는 server/llmroute.py 가 정한다.
"""
import json
import threading
import time
import urllib.error
import urllib.request

from . import config

UP_EVERY = 20
DOWN_EVERY = 10
TIMEOUT = 4
DOWN_MSG = "로컬 모델이 꺼져 있습니다 — 다시 켜지면 저절로 이어집니다"
DOWN_ONE = "{}이(가) 꺼져 있습니다 — 다시 켜지면 저절로 이어집니다"

PUBLISH = None            # app.main 이 HUB.publish 를 넣어 준다
_m = {}                   # 모델 id → {"up", "since", "checked", "why", "host"}
_lock = threading.Lock()
_wake = threading.Event()


class Down(OSError):
    """로컬 모델이 꺼져 있어 부르지 않았다."""


def models():
    """등록한 로컬 모델 [{id, url, label}] (앞쪽이 먼저)."""
    return list(config.LOCAL_LLMS)


def find(mid):
    return next((x for x in config.LOCAL_LLMS if x["id"] == mid), None)


def label(mid):
    x = find(mid)
    return x["label"] if x else mid


def _models_url(url):
    return url.split("/chat/completions")[0] + "/models" if "/chat/completions" in url else url.rstrip("/") + "/models"


def _host(url):
    from urllib.parse import urlsplit
    return urlsplit(url).netloc or url


def _st(mid):
    """아직 한 번도 안 본 모델은 살아 있다고 본다(서버가 막 떴을 때 모두 멈추지 않게)."""
    return _m.get(mid) or {"up": True, "since": 0.0, "checked": 0.0, "why": "", "host": ""}


def is_up(mid):
    return _st(mid)["up"]


def up_ids():
    return [x["id"] for x in config.LOCAL_LLMS if is_up(x["id"])]


def active():
    """살아 있는 로컬 모델 가운데 앞쪽 것 | None."""
    ids = up_ids()
    return find(ids[0]) if ids else None


def status():
    ms = []
    with _lock:
        for x in config.LOCAL_LLMS:
            s = _st(x["id"])
            ms.append({"id": x["id"], "label": x["label"], "up": s["up"], "since": s["since"], "why": s["why"] if not s["up"] else "",
                       "host": s["host"] or _host(x.get("health") or x["url"])})
    on = bool(ms)
    up = any(m["up"] for m in ms) if on else True
    act = next((m for m in ms if m["up"]), None)
    downs = [m for m in ms if not m["up"]]
    # 예전 화면과 맞춤: since·why·target 은 「모두 꺼짐」일 때 가장 최근에 꺼진 것
    last = max(downs, key=lambda m: m["since"]) if downs else None
    return {"on": on, "up": up, "models": ms, "active": act["id"] if act else None, "active_label": act["label"] if act else "",
            "since": (last or {}).get("since", 0.0), "why": (last or {}).get("why", "") if not up else "",
            "target": (last or {}).get("host", "") if not up else (act or {}).get("host", ""),
            "checked": max((_st(x["id"])["checked"] for x in config.LOCAL_LLMS), default=0.0)}


def is_down(mid=None):
    """mid 가 꺼져 있다(없으면: 정해져 있고 모두 꺼져 있다)."""
    if mid:
        return bool(find(mid)) and not is_up(mid)
    return bool(config.LOCAL_LLMS) and not up_ids()


def guard(mid=None):
    """로컬 모델을 부르기 직전에 — 꺼져 있으면 부르지 않고 Down."""
    if is_down(mid):
        raise Down(DOWN_ONE.format(label(mid)) if mid else DOWN_MSG)


def _set(mid, up, why="", host=""):
    now = time.time()
    with _lock:
        cur = _m.get(mid)
        changed = cur is None and not up or cur is not None and cur["up"] != up
        s = cur or {"up": True, "since": now, "checked": 0.0, "why": "", "host": host}
        if cur is None or cur["up"] != up:
            s["since"] = now
        s.update(up=up, why="" if up else why, host=host, checked=now)
        _m[mid] = s
    if changed:
        print("llm %s %s %s%s" % (mid, host, "up" if up else "down", (" — " + why) if why and not up else ""), flush=True)
    return changed


def _probe(x):
    url = x.get("health") or _models_url(x["url"])
    try:
        req = urllib.request.Request(url, headers={k: v for k, v in config.llm_headers(url).items() if k != "Content-Type"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            if not 200 <= r.status < 300:
                return False, "HTTP %d" % r.status
            try:
                ids = [m.get("id") for m in (json.load(r).get("data") or [])]
            except (ValueError, AttributeError):
                ids = []
            if ids and x["id"] not in ids:
                return False, "다른 모델이 떠 있음(%s)" % ", ".join(str(i) for i in ids[:3])
            return True, ""
    except urllib.error.HTTPError as e:
        return False, "HTTP %d" % e.code
    except Exception as e:
        return False, (getattr(e, "reason", None) and str(e.reason)) or type(e).__name__


def check():
    """지금 모두 한 번 확인한다. 돌려주는 값: 하나라도 살아 있나(정하지 않았으면 True)."""
    ms = models()
    with _lock:
        for k in [k for k in _m if not find(k)]:     # 설정에서 빠진 모델
            _m.pop(k, None)
    changed = False
    for x in ms:
        ok, why = _probe(x)
        changed |= _set(x["id"], ok, why, _host(x.get("health") or x["url"]))
    if changed and PUBLISH:
        try:
            PUBLISH({"t": "llm", "llm": status()})
        except Exception:
            pass
    return not is_down()


def up_now(mid=None, max_age=5):
    """기능을 시작하기 전에 — 최근에 본 값이 오래됐으면 다시 보고 살아 있나."""
    if time.time() - status()["checked"] > max_age:
        check()
    return not is_down(mid)


def note_fail(err=None):
    """실제 호출이 연결 실패로 끝났다 — 곧바로 다시 확인한다."""
    if isinstance(err, Down):
        return
    _wake.set()


def note_ok(mid=None):
    """실제 호출이 됐다 — 꺼짐으로 보고 있었으면 바로 살림."""
    if is_down(mid):
        _wake.set()


def kick():
    """설정이 바뀌었다 — 확인할 주소가 달라졌을 수 있으니 곧바로 다시 본다."""
    _wake.set()


def conn_error(e):
    """연결이 안 된 실패인가(모델의 오류 응답·잘못된 JSON 과 구분)."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code in (502, 503, 504)
    return isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError)) or (isinstance(e, OSError) and not isinstance(e, (Down, config.HelperOff)))


def loop():
    while True:
        try:
            check()
        except Exception:
            pass
        _wake.wait(DOWN_EVERY if any(not is_up(x["id"]) for x in config.LOCAL_LLMS) else UP_EVERY)
        _wake.clear()
