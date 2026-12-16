"""gpu2 작업 줄(gpuq :8194)과 GPU 상태(:8191)를 모아 화면에 줄 요약을 만든다.

브라우저는 밖(인터넷)에 있으므로 gpu2 내부망 API는 이 서버가 대신 부른다. 읽기는 2초 캐시.
"""
import json
import threading
import time
import urllib.parse
import urllib.request

from . import config, i18n

_cache = {"t": 0, "data": None}
_lock = threading.Lock()
# 최근 1시간 GPU·CPU 사용률(10초마다) — 작업 줄 밖에서 도는 상주 모델(Qwen4 등)의 부하도 시간 띠에 보이게
HIST = []          # [ts, {"0": [util, power%], "1": [...]}, cpu%]
HIST_EVERY = 10
HIST_KEEP = 3600


def sampler():
    if not config.GPU_STATUS:
        return
    while True:
        try:
            gs = _get(config.GPU_STATUS + "/api/status", timeout=3)
            g = {}
            for x in gs.get("gpus") or []:
                pl = x.get("power_limit") or 0
                g[str(x.get("index"))] = [x.get("util") or 0, round(100 * (x.get("power") or 0) / pl) if pl else 0]
            with _lock:
                HIST.append([round(time.time()), g, round((gs.get("cpu") or {}).get("usage") or 0)])
                while HIST and HIST[0][0] < time.time() - HIST_KEEP:
                    HIST.pop(0)
        except Exception:
            pass
        time.sleep(HIST_EVERY)


def _get(url, timeout=3.0):
    req = urllib.request.Request(url, headers={"User-Agent": "bridge"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url, body, timeout=8.0):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "bridge"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def _job(j, now):
    # gpuq view_job: waited(줄에서 기다린 초) · ran(돈 초, 시작 전 None) · ended · usage(돌고 있을 때 실측)
    out = {k: j.get(k) for k in ("id", "name", "state", "why", "client", "prio", "profile", "note", "gpu", "on",
                                 "vram", "ram", "exclusive", "comfy", "evict", "needs", "rc", "approved", "peak",
                                 "waited", "ran", "ended", "kind", "usage", "oom_kills")}
    out["needs_approval"] = bool(j.get("evict")) and not j.get("approved") and j.get("state") == "queued"
    return out


def status(force=False):
    with _lock:
        if not force and _cache["data"] and time.time() - _cache["t"] < 2.0:
            return _cache["data"]
    now = time.time()
    res = {"ok": False, "ts": now, "dash": config.GPU_DASH_URL, "name": config.GPU_NAME,
           "on": bool(config.GPUQ or config.GPU_STATUS)}
    if not res["on"]:
        res["verdict"] = {"level": "down", "text": "설정 안 됨"}
        return res
    try:
        if not config.GPUQ:
            raise ValueError("BRIDGE_GPUQ 가 비어 있습니다")
        st = _get(config.GPUQ + "/api/state")
        res["ok"] = True
        res["gpus"] = st.get("gpus") or {}
        res["ram"] = st.get("ram") or {}
        res["free"] = st.get("free") or {}
        res["residents"] = st.get("residents") or {}
        res["outside"] = st.get("outside") or []
        snow = st.get("now") or now
        res["running"] = [_job(j, snow) for j in st.get("running") or []]
        res["queued"] = [_job(j, snow) for j in st.get("queued") or []]
        res["recent"] = [_job(j, snow) for j in (st.get("recent") or [])[:25]]
        res["events"] = (st.get("events") or [])[-20:]
        res["server_now"] = snow
    except Exception as e:
        res["error"] = "작업 줄(gpuq) 응답 없음: %s" % e
    try:
        if not config.GPU_STATUS:
            raise ValueError("off")
        gs = _get(config.GPU_STATUS + "/api/status", timeout=2.5)
        res["hw"] = [{k: g.get(k) for k in ("index", "name", "temp", "util", "mem_util", "mem_used", "mem_total",
                                             "power", "power_limit", "fan")} for g in gs.get("gpus") or []]
        cpu = gs.get("cpu") or {}
        res["cpu"] = {"util": cpu.get("usage"), "temp": cpu.get("temp"), "threads": cpu.get("threads")}
    except Exception:
        res["hw"] = []
    with _lock:
        res["hist"] = list(HIST)
    res["verdict"] = verdict(res)
    res["verdict"]["text"] = i18n.tr(res["verdict"]["text"])
    with _lock:
        _cache.update(t=time.time(), data=res)
    return res


def verdict(r):
    """한 줄 판정: free(여유) · busy(돌고 있음) · queue(줄 섬) · approve(승인 대기) · down(응답 없음)."""
    if not r.get("ok"):
        return {"level": "down", "text": "%s 응답 없음" % config.GPU_NAME}
    run, q = r.get("running") or [], r.get("queued") or []
    appr = [j for j in q if j.get("needs_approval")]
    hw = r.get("hw") or []
    util = max([g.get("util") or 0 for g in hw] or [0])
    q4 = (r.get("residents") or {}).get("qwen4") or {}
    if appr:
        return {"level": "approve", "text": "승인 대기 %d" % len(appr), "util": util}
    if q:
        return {"level": "queue", "text": "실행 %d · 대기 %d" % (len(run), len(q)), "util": util}
    hot = " · ".join("GPU%s %d%%" % (g.get("index"), g.get("util") or 0) for g in hw if (g.get("util") or 0) >= 60)
    if run:
        return {"level": "busy", "text": "실행 %d" % len(run) + (" · " + hot if hot else ""), "util": util}
    if util >= 60 or q4.get("busy"):
        return {"level": "busy", "text": ("GPU 사용 중 · " + hot) if hot else "Qwen4 처리 중", "util": util}
    return {"level": "free", "text": "여유", "util": util}


def log(ref, n=200):
    url = config.GPUQ + "/api/log?" + urllib.parse.urlencode({"ref": ref, "n": n})
    req = urllib.request.Request(url, headers={"User-Agent": "bridge"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read().decode("utf-8", "replace")


def approve(ref):
    return _post(config.GPUQ + "/api/approve", {"ref": ref, "by": "bridge-web"})


def cancel(ref):
    return _post(config.GPUQ + "/api/cancel", {"ref": ref})


def qwen_state():
    r = status()
    q4 = (r.get("residents") or {}).get("qwen4") or {}
    if not r.get("ok"):
        return {"state": "unknown"}
    return {"state": q4.get("state") or "unknown", "busy": q4.get("busy"), "evicted": q4.get("evicted")}
