"""GPU 장비의 상태(와, 있으면 작업 줄)를 모아 화면에 줄 요약을 만든다.

정보를 얻는 길은 설정(BRIDGE_GPU_MODE)으로 고른다:
  api    GPU 장비가 내주는 JSON API(docs/gpu-api.md) — 상태 API(:8191) · 작업 줄 API(gpuq :8194)
  ssh    ssh 로 들어가 nvidia-smi 를 읽는다 — 장비에 아무것도 깔지 않아도 된다(작업 줄은 없음)
  local  이 장비의 nvidia-smi
  off    GPU 칸을 끈다
브라우저는 밖(인터넷)에 있으므로 내부망 장비는 이 서버가 대신 부른다. 읽기는 2초 캐시.
"""
import json
import os
import re
import subprocess
import tempfile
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


# ---------------------------------------------------------------- 장비 상태 읽기(api · ssh · local)

_NVQ = "index,uuid,name,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw,power.limit,temperature.gpu,fan.speed"
# 한 번 들어가서 GPU · GPU를 쓰는 프로세스 · CPU 부하 · 메모리를 함께 읽는다
_SMI = ("nvidia-smi --query-gpu=%s --format=csv,noheader,nounits && echo '#apps' && "
        "{ nvidia-smi --query-compute-apps=gpu_uuid,pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null; echo '#sys'; "
        "cat /proc/loadavg 2>/dev/null; nproc 2>/dev/null; grep -E '^(MemTotal|MemAvailable):' /proc/meminfo 2>/dev/null; true; }") % _NVQ
SSH_TARGET = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@-]*(:\d{1,5})?$")     # 「user@host」「host:2222」「ssh 설정의 별칭」 — 옵션으로 읽힐 글은 받지 않는다
_hw = {"t": 0.0, "key": None, "data": None, "err": None}
_hw_lock = threading.Lock()


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None          # "[N/A]" · "[Not Supported]"


def parse_smi(text):
    """nvidia-smi 출력 → 상태 API(docs/gpu-api.md)와 같은 모양 + ram · apps."""
    sect, gpus, apps, sysl = "gpu", [], [], []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln in ("#apps", "#sys"):
            sect = ln[1:]
            continue
        if not ln:
            continue
        if sect == "sys":
            sysl.append(ln)
            continue
        c = [x.strip() for x in ln.split(",")]
        if sect == "gpu" and len(c) >= 11 and c[0].isdigit():
            gpus.append({"index": int(c[0]), "uuid": c[1], "name": c[2], "util": _f(c[3]), "mem_util": _f(c[4]), "mem_used": _f(c[5]),
                         "mem_total": _f(c[6]), "power": _f(c[7]), "power_limit": _f(c[8]), "temp": _f(c[9]), "fan": _f(c[10])})
        elif sect == "apps" and len(c) >= 4:
            apps.append({"uuid": c[0], "pid": c[1], "name": os.path.basename(c[2].split(" ")[0]) or c[2], "vram": round((_f(c[3]) or 0) / 1024, 2)})
    by = {g["uuid"]: g["index"] for g in gpus}
    out = {"gpus": gpus, "apps": [{"name": a["name"], "pid": a["pid"], "gpu": by.get(a["uuid"]), "vram": a["vram"]} for a in apps]}
    load = _f(sysl[0].split()[0]) if sysl and sysl[0][:1].isdigit() else None
    n = next((int(x) for x in sysl[1:3] if x.isdigit()), 0)
    if load is not None and n:
        out["cpu"] = {"usage": round(min(100.0, 100.0 * load / n), 1), "threads": n}      # 1분 부하 ÷ 코어 수(대강의 값)
    mem = {m.group(1): int(m.group(2)) for m in (re.match(r"(MemTotal|MemAvailable):\s+(\d+)", x) for x in sysl) if m}
    if mem.get("MemTotal"):
        out["ram"] = {"total": round(mem["MemTotal"] / 1048576, 1), "avail": round(mem.get("MemAvailable", 0) / 1048576, 1)}
    return out


def _ssh_args(target):
    if not SSH_TARGET.match(target or ""):
        raise ValueError("ssh 대상은 user@host 꼴로 적습니다(포트는 host:2222)")
    host, _, port = target.partition(":")
    d = os.path.join("/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir(), "bridge-ssh-%d" % os.getuid())   # 소켓 경로는 짧아야 한다(100자쯤)
    os.makedirs(d, mode=0o700, exist_ok=True)
    # BatchMode: 비밀번호를 묻지 않는다(열쇠 로그인만). 연결 하나를 열어 두고 다시 쓴다(매번 새로 맺으면 느리다)
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ControlMaster=auto", "-o", "ControlPersist=120",
            "-o", "ControlPath=" + os.path.join(d, "%C")] + (["-p", port] if port else []) + ["--", host, _SMI]


def _run_smi(mode, timeout):
    args = _ssh_args(config.GPU_SSH) if mode == "ssh" else ["/bin/sh", "-c", _SMI]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise RuntimeError("%d초 안에 답이 없습니다" % timeout)
    except OSError as e:
        raise RuntimeError(str(e))
    d = parse_smi(r.stdout)
    if not d["gpus"]:
        tail = [x for x in (r.stderr or r.stdout or "").strip().splitlines() if x.strip()]
        raise RuntimeError(tail[-1][:200] if tail else "nvidia-smi 가 GPU를 알려 주지 않았습니다")
    return d


def read_hw(timeout=8, fresh=False):
    """장비 상태 — {"gpus": [...], "cpu": {...}, ("ram", "apps")}. 못 읽으면 예외. 2초(ssh·local 은 4초) 안에 읽은 것은 다시 쓴다."""
    mode = config.GPU_MODE
    key = (mode, config.GPU_STATUS, config.GPU_SSH)
    ttl = 2.0 if mode == "api" else 4.0
    with _hw_lock:
        if not fresh and _hw["key"] == key and time.time() - _hw["t"] < ttl:
            if _hw["err"]:
                raise RuntimeError(_hw["err"])
            return _hw["data"]
        try:
            if mode == "api":
                if not config.GPU_STATUS:
                    raise RuntimeError("상태 API 주소가 비어 있습니다")
                data = _get(config.GPU_STATUS + "/api/status", timeout=min(timeout, 3))
            elif mode in ("ssh", "local"):
                data = _run_smi(mode, timeout)
            else:
                raise RuntimeError("꺼져 있습니다")
            _hw.update(t=time.time(), key=key, data=data, err=None)
            return data
        except Exception as e:
            _hw.update(t=time.time(), key=key, data=None, err=str(e))
            raise RuntimeError(str(e))


def reset():
    """설정이 바뀌었다 — 읽어 둔 것을 버린다(시간 띠 기록 포함: 다른 장비의 것일 수 있다)."""
    with _lock:
        _cache.update(t=0, data=None)
        HIST.clear()
    with _hw_lock:
        _hw.update(t=0.0, key=None, data=None, err=None)


def sampler():
    while True:
        try:
            if config.GPU_MODE == "off":
                time.sleep(HIST_EVERY)
                continue
            gs = read_hw()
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
    mode = config.GPU_MODE
    queue = mode == "api" and bool(config.GPUQ)          # 작업 줄(스케줄러)이 있나 — 없으면 장비 상태만 보인다
    res = {"ok": False, "ts": now, "dash": config.GPU_DASH_URL, "name": config.GPU_NAME,
           "on": mode != "off", "mode": mode, "queue": queue}
    if not res["on"]:
        res["verdict"] = {"level": "down", "text": i18n.tr("설정 안 됨")}
        return res
    try:
        if not queue:
            raise LookupError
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
    except LookupError:
        pass
    except Exception as e:
        res["error"] = "작업 줄(gpuq) 응답 없음: %s" % e
    try:
        if mode == "api" and not config.GPU_STATUS:
            raise LookupError
        gs = read_hw(fresh=force)
        res["hw"] = [{k: g.get(k) for k in ("index", "name", "temp", "util", "mem_util", "mem_used", "mem_total",
                                             "power", "power_limit", "fan")} for g in gs.get("gpus") or []]
        cpu = gs.get("cpu") or {}
        res["cpu"] = {"util": cpu.get("usage"), "temp": cpu.get("temp"), "threads": cpu.get("threads")}
        if not queue:                # 작업 줄이 없으면 장비 상태만으로 판을 채운다
            res["ok"] = True
            res["gpus"] = {str(g["index"]): {"name": g.get("name") or "", "total": round((g.get("mem_total") or 0) / 1024, 2),
                                             "used": round((g.get("mem_used") or 0) / 1024, 2)} for g in res["hw"]}
            res["free"] = {"vram": {k: round(v["total"] - v["used"], 2) for k, v in res["gpus"].items()}}
            res["ram"] = gs.get("ram") or {}
            if res["ram"]:
                res["free"]["ram"] = res["ram"].get("avail") or 0
            res["outside"] = [a for a in gs.get("apps") or [] if a.get("vram")]
            res["server_now"] = now
    except LookupError:
        res["hw"] = []
    except Exception as e:
        res["hw"] = []
        if not queue:
            res["error"] = "GPU 상태를 읽지 못했습니다: %s" % e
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
