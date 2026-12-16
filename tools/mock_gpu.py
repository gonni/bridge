#!/usr/bin/env python3
"""가짜 GPU 서버 — Bridge 의 GPU 칸을 실제 장비 없이 띄워 보거나, 내 GPU 서버에 맞는 API 를 만들 때 견본으로 쓴다.
Mock GPU server — try Bridge's GPU panel without real hardware, or use it as a reference when writing the two
small HTTP APIs Bridge expects from your own GPU box (see docs/gpu-api.md).

  python3 tools/mock_gpu.py [--port 8394] [--lang en]

  BRIDGE_GPUQ=http://127.0.0.1:8394            # 작업 줄(스케줄러):  GET /api/state · /api/log   POST /api/approve · /api/cancel
  BRIDGE_GPU_STATUS=http://127.0.0.1:8394      # 장비 상태:           GET /api/status
  BRIDGE_QWEN_METRICS=http://127.0.0.1:8394/metrics   # vLLM 형식 누적 지표(로컬 모델 하루 사용량)

표준 라이브러리만 쓴다. 값은 시각에서 계산하므로(같은 시각 = 같은 값) 상태 파일이 없다. 승인·취소만 메모리에 둔다.
"""
import argparse
import sys
import hashlib
import json
import math
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

START = time.time()
LANG_EN = "--lang" in sys.argv and sys.argv[sys.argv.index("--lang") + 1:][:1] == ["en"]   # --lang en: 작업 메모·까닭·기록을 영어로
EN = {
    "상품 썸네일 48장 다시 만들기": "Regenerate 48 product thumbnails",
    "문서 1,240개 임베딩 갱신": "Refresh embeddings for 1,240 docs",
    "가구 12개 AO 굽기": "Bake AO for 12 furniture models",
    "회귀 시험 묶음": "Regression test batch",
    "화풍 6종 × 시드 8": "6 styles × 8 seeds",
    "소품 원화 32장 배경 오리기": "Cut out backgrounds of 32 prop sketches",
    "화풍 LoRA 학습 2,000스텝 — GPU1 전체 필요": "Style LoRA training, 2,000 steps — needs all of GPU1",
    "GPU0 VRAM 이 빌 때까지 기다림": "waiting for GPU0 VRAM to free up",
    "상주 모델(Qwen4)을 내려야 합니다 — 승인을 기다리는 중": "the resident model (Qwen4) must be unloaded — waiting for approval",
    "받음 %s [%s] GPU %s · VRAM %g · RAM %gGB · %s": "received %s [%s] GPU %s · VRAM %g · RAM %gGB · %s",
    "시작 %s GPU %s · 기다림 %d초": "started %s GPU %s · waited %ds",
    "끝 %s done rc=%d · %d초 · 최고 VRAM %.1f RAM %.1fGB": "finished %s done rc=%d · %ds · peak VRAM %.1f RAM %.1fGB",
}


def _(ko):
    return EN.get(ko, ko) if LANG_EN else ko


PERIOD = 1800.0                       # 작업 일정이 되풀이되는 주기(초)
GPUS = {
    "0": {"name": "NVIDIA GeForce RTX 5070 Ti", "total": 15.92, "limit": 250.0},
    "1": {"name": "NVIDIA RTX PRO 5000", "total": 47.79, "limit": 300.0},
}
RAM_TOTAL = 92.0
LLM = {"label": "Qwen4-35B-A3B (vLLM :8001)", "gpu": 1, "vram": 43.6, "ram": 38.2}
COMFY = {"label": "ComfyUI :8188", "gpu": 0, "vram": 6.4, "ram": 1.4}

# 주기 안에서: (제출 시각, 기다림, 걸림, 이름, 프로필, gpu, vram, ram, 요청자, 메모, 종료 코드)
TEMPLATES = [
    (60, 0, 380, "thumbs-batch", "comfy", 0, 14.0, 8.0, "claude-code:shop-web", _("상품 썸네일 48장 다시 만들기"), 0),
    (300, 140, 170, "embed-reindex", "cutout", 0, 4.0, 6.0, "script:search", _("문서 1,240개 임베딩 갱신"), 0),
    (520, 0, 240, "blender-bake", "blender", "cpu", 0.0, 8.0, "claude-code:game-art", _("가구 12개 AO 굽기"), 0),
    (900, 0, 95, "eval-regression", "cpu", "cpu", 0.0, 4.0, "ci:nightly", _("회귀 시험 묶음"), 1),
    (1010, 0, 420, "sdxl-style-sweep", "comfy", 0, 14.0, 8.0, "claude-code:shop-web", _("화풍 6종 × 시드 8"), 0),
    (1500, 0, 130, "cutout-props", "cutout", 0, 4.0, 6.0, "claude-code:game-art", _("소품 원화 32장 배경 오리기"), 0),
]
# 상주 모델을 내려야 하는 큰 작업 — 승인할 때까지 줄에서 기다린다
BIG = {"id": "b16f00d5", "name": "lora-train-style", "profile": "gpu1-full", "gpu": 1, "vram": 46.0, "ram": 24.0,
       "client": "claude-code:game-art", "note": _("화풍 LoRA 학습 2,000스텝 — GPU1 전체 필요"), "dur": 600}
STATE = {"big_submitted": START - 260, "big_approved": None, "big_cancelled": False, "cancelled": set()}


def noise(key, lo=0.0, hi=1.0):
    h = int(hashlib.md5(str(key).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return lo + (hi - lo) * h


def instances(now, back=7200):
    """지난 back 초부터 지금까지 걸치는 작업 실체들."""
    out = []
    n0 = int((now - back) // PERIOD) - 1
    n1 = int(now // PERIOD) + 1
    for n in range(n0, n1 + 1):
        for i, (sub, wait, dur, name, prof, gpu, vram, ram, client, note, rc) in enumerate(TEMPLATES):
            t_sub = n * PERIOD + sub
            if t_sub > now:
                continue
            jid = hashlib.md5(("%d:%d" % (n, i)).encode()).hexdigest()[:8]
            out.append({"id": jid, "name": "%s-%02d" % (name, n % 100), "profile": prof, "gpu": gpu, "vram": vram,
                        "ram": ram, "client": client, "note": note, "sub": t_sub, "start": t_sub + wait,
                        "end": t_sub + wait + dur, "rc_final": rc})
    return out


def view(j, now):
    cancelled = j["id"] in STATE["cancelled"]
    if cancelled:
        state, ran, ended = "cancelled", max(0, min(now, j["end"]) - j["start"]) if now > j["start"] else None, min(now, j["end"])
    elif now >= j["end"]:
        state, ran, ended = "done", j["end"] - j["start"], j["end"]
    elif now >= j["start"]:
        state, ran, ended = "running", now - j["start"], None
    else:
        state, ran, ended = "queued", None, None
    on = None if j["gpu"] == "cpu" or state == "queued" else j["gpu"]
    wob = 0.85 + 0.1 * math.sin(now / 17.0 + noise(j["id"]) * 6)
    usage = {"vram": round(j["vram"] * wob, 2) if j["vram"] else None, "ram": round(j["ram"] * 0.7 * wob, 2)}
    return {
        "id": j["id"], "name": j["name"], "kind": "cmd", "client": j["client"], "prio": 50, "profile": j["profile"],
        "note": j["note"], "gpu": j["gpu"], "on": on, "vram": j["vram"], "ram": j["ram"], "exclusive": False,
        "comfy": j["profile"] == "comfy", "evict": [], "needs": [], "state": state,
        "why": _("GPU0 VRAM 이 빌 때까지 기다림") if state == "queued" else "",
        "rc": (j["rc_final"] if state == "done" else None), "approved": False, "oom_kills": 0,
        "peak": {"vram": round(j["vram"] * 0.93, 2), "ram": round(j["ram"] * 0.72, 2)} if state != "queued" else None,
        "waited": round(min(now, j["start"]) - j["sub"]), "ran": None if ran is None else round(ran),
        "ended": ended, "usage": usage if state == "running" else None,
    }


def big_view(now):
    if STATE["big_cancelled"]:
        return None
    ap = STATE["big_approved"]
    j = dict(id=BIG["id"], name=BIG["name"], kind="cmd", client=BIG["client"], prio=50, profile=BIG["profile"],
             note=BIG["note"], gpu=BIG["gpu"], on=None, vram=BIG["vram"], ram=BIG["ram"], exclusive=True, comfy=False,
             evict=["qwen4"], needs=[], rc=None, approved=bool(ap), oom_kills=0, peak=None, usage=None, ended=None)
    if not ap:
        j.update(state="queued", why=_("상주 모델(Qwen4)을 내려야 합니다 — 승인을 기다리는 중"), ran=None,
                 waited=round(now - STATE["big_submitted"]))
    elif now < ap + BIG["dur"]:
        j.update(state="running", why="", on=BIG["gpu"], ran=round(now - ap), waited=round(ap - STATE["big_submitted"]),
                 usage={"vram": 41.3, "ram": 17.8}, peak={"vram": 42.0, "ram": 18.1})
    else:
        j.update(state="done", why="", on=BIG["gpu"], ran=BIG["dur"], rc=0, ended=ap + BIG["dur"],
                 waited=round(ap - STATE["big_submitted"]), peak={"vram": 42.0, "ram": 18.1})
        STATE.update(big_submitted=now + 600, big_approved=None)     # 10분 뒤 다시 줄에 선다
    return j


def llm_load(now):
    """상주 모델의 부하(0~1) — 코딩 세션이 몰리는 구간과 쉬는 구간이 번갈아 온다."""
    burst = 0.5 + 0.5 * math.sin(now / 240.0)
    spike = noise(int(now // 10), 0, 1)
    return max(0.0, min(1.0, burst * 0.75 + spike * 0.35 - 0.08))


def snapshot(now):
    jobs = [view(j, now) for j in instances(now)]
    big = big_view(now)
    if big and (big["state"] != "queued" or STATE["big_submitted"] <= now):
        jobs.append(big)
    running = [j for j in jobs if j["state"] == "running"]
    queued = [j for j in jobs if j["state"] == "queued"]
    recent = sorted([j for j in jobs if j["state"] in ("done", "cancelled")], key=lambda j: -(j["ended"] or 0))[:20]
    evicted = any(j["id"] == BIG["id"] for j in running)
    load = 0.0 if evicted else llm_load(now)
    used = {"0": COMFY["vram"], "1": 0.4 if evicted else LLM["vram"]}
    util = {"0": 3 + 4 * noise(("u0", int(now // 10))), "1": 100 * load}
    for j in running:
        if j["on"] is not None:
            k = str(j["on"])
            used[k] += (j["usage"] or {}).get("vram") or 0
            util[k] = max(util[k], 78 + 20 * noise((j["id"], int(now // 10))))
    used["0"] = min(used["0"], GPUS["0"]["total"] - 0.3)
    ram_used = 9.5 + COMFY["ram"] + (0 if evicted else LLM["ram"]) + sum((j["usage"] or {}).get("ram") or 0 for j in running)
    return {"now": now, "jobs": jobs, "running": running, "queued": queued, "recent": recent, "evicted": evicted,
            "load": load, "used": used, "util": {k: round(v) for k, v in util.items()}, "ram_used": ram_used}


def events(s):
    ev = []
    for j in s["jobs"]:
        if j["id"] == BIG["id"]:
            continue
        sub = (j["ended"] or s["now"]) - (j["ran"] or 0) - (j["waited"] or 0)
        ev.append((sub, _("받음 %s [%s] GPU %s · VRAM %g · RAM %gGB · %s") % (j["name"], j["profile"], j["gpu"], j["vram"], j["ram"], j["client"])))
        if j["state"] != "queued":
            ev.append((sub + (j["waited"] or 0), _("시작 %s GPU %s · 기다림 %d초") % (j["name"], "-" if j["on"] is None else j["on"], j["waited"] or 0)))
        if j["state"] == "done":
            ev.append((j["ended"], _("끝 %s done rc=%d · %d초 · 최고 VRAM %.1f RAM %.1fGB") % (j["name"], j["rc"], j["ran"], j["peak"]["vram"], j["peak"]["ram"])))
    ev.sort()
    return [time.strftime("%m-%d %H:%M:%S ", time.localtime(t)) + m for t, m in ev if t <= s["now"]][-30:]


def api_state(now):
    s = snapshot(now)
    free_ram = RAM_TOTAL - s["ram_used"]
    return {
        "now": now, "up_s": round(now - START),
        "gpus": {k: {"total": g["total"], "used": round(s["used"][k], 2), "name": g["name"]} for k, g in GPUS.items()},
        "ram": {"total": RAM_TOTAL, "avail": round(free_ram, 2)},
        "free": {"vram": {k: round(g["total"] - s["used"][k], 2) for k, g in GPUS.items()}, "ram": round(free_ram - 3, 2)},
        "outside": [],
        "residents": {
            "qwen4": {"kind": "docker", "gpu": LLM["gpu"], "label": LLM["label"], "vram": 0 if s["evicted"] else LLM["vram"],
                      "ram": 0 if s["evicted"] else LLM["ram"], "busy": s["load"] > 0.25, "evict": "approve",
                      "state": "down" if s["evicted"] else "up", "evicted": s["evicted"]},
            "comfyui": {"kind": "comfy", "gpu": COMFY["gpu"], "label": COMFY["label"], "vram": COMFY["vram"], "ram": COMFY["ram"],
                        "busy": any(j["comfy"] for j in s["running"]), "evict": "never", "state": "up", "evicted": False},
        },
        "running": s["running"], "queued": s["queued"], "recent": s["recent"], "events": events(s),
    }


def api_status(now):
    s = snapshot(now)
    gpus = []
    for k, g in GPUS.items():
        u = s["util"][k]
        power = 12 + (g["limit"] - 12) * (u / 100.0) ** 0.8
        gpus.append({"index": int(k), "name": g["name"], "util": u, "mem_util": round(u * 0.6),
                     "mem_used": round(s["used"][k] * 1024), "mem_total": round(g["total"] * 1024),
                     "power": round(power, 1), "power_limit": g["limit"], "temp": round(34 + 0.42 * u), "fan": round(30 + 0.4 * u)})
    cpu = 6 + 30 * s["load"] + 25 * sum(1 for j in s["running"] if j["gpu"] == "cpu")
    return {"ts": now, "host": "gpu-box", "gpus": gpus,
            "cpu": {"usage": round(min(100, cpu), 1), "temp": round(38 + 0.35 * cpu, 1), "threads": 12}}


def metrics(now):
    """vLLM /metrics 와 같은 이름의 누적 카운터 — 하루 약 2만 호출 규모로 늘어난다."""
    t = now - (START - 6 * 3600)
    req = t * 0.24
    prompt, gen = req * 21500, req * 1250
    lab = '{engine="0",model_name="qwen4-35b-a3b"}'
    return ("process_start_time_seconds %.2f\n" % (START - 6 * 3600)
            + "vllm:prompt_tokens_total%s %.1f\n" % (lab, prompt)
            + "vllm:generation_tokens_total%s %.1f\n" % (lab, gen)
            + 'vllm:request_success_total{engine="0",finished_reason="stop",model_name="qwen4-35b-a3b"} %.1f\n' % req
            + "vllm:prefix_cache_hits_total%s %.1f\n" % (lab, prompt * 0.84))


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, body, ctype="application/json", code=200):
        b = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        now = time.time()
        if u.path == "/api/state":
            return self.send(api_state(now))
        if u.path == "/api/status":
            return self.send(api_status(now))
        if u.path == "/metrics":
            return self.send(metrics(now), "text/plain")
        if u.path == "/api/log":
            ref = urllib.parse.parse_qs(u.query).get("ref", [""])[0]
            lines = ["[%s] step %4d/2000  loss %.4f  %.1f it/s" % (ref, i * 50, 0.9 * math.exp(-i / 14) + 0.06, 3.1 + noise(i) * 0.4)
                     for i in range(1, 25)]
            return self.send("\n".join(lines) + "\n", "text/plain")
        self.send({"error": "not found"}, code=404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        ref = body.get("ref")
        if self.path == "/api/approve":
            if ref == BIG["id"] and not STATE["big_approved"]:
                STATE["big_approved"] = time.time() + 2
            return self.send({"ok": True})
        if self.path == "/api/cancel":
            if ref == BIG["id"]:
                STATE["big_cancelled"] = True
            else:
                STATE["cancelled"].add(ref)
            return self.send({"ok": True})
        self.send({"error": "not found"}, code=404)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8394)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--lang", default="ko", choices=["ko", "en"])
    a = ap.parse_args()
    print("mock GPU server → http://%s:%d  (BRIDGE_GPUQ · BRIDGE_GPU_STATUS)" % (a.host, a.port), flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()
