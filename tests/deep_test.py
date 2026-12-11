"""Qwen 심층·울트라 실기 시험 — 임시 자료 폴더·포트(8296)로 서버를 띄워 gpu2 Qwen4로 실제 턴을 돌린다.

  /opt/homebrew/bin/python3.13 tests/deep_test.py

확인: 울트라 = 갈래 3개 분석 → 초안을 붙여 본 세션에 보냄 → 고침 → 자동 검토 1번(그 뒤 또 검토하지 않음)
      울트라 중단 = 갈래 분석 중 interrupt → 메시지를 보내지 않음 · 심층 = 검토만
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8296
work = tempfile.mkdtemp(prefix="bridge-deep-")
data = tempfile.mkdtemp(prefix="bridge-data-")
with open(os.path.join(work, "calc.py"), "w") as f:
    f.write("def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n")
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data)
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:600] if extra and not cond else ""), flush=True)


cookie = {}


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    h = {"X-Bridge": "1"}
    if cookie:
        h["Cookie"] = "bridge_s=" + cookie["v"]
    raw = None
    if body is not None:
        raw = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=raw, headers=h)
    r = c.getresponse()
    d = r.read()
    sc = r.getheader("Set-Cookie")
    if sc and sc.startswith("bridge_s="):
        cookie["v"] = sc.split(";")[0].split("=", 1)[1]
    try:
        return r.status, json.loads(d)
    except Exception:
        return r.status, d


def run_of(sid):
    _, st = req("GET", "/api/state")
    return next(x for x in st["sessions"] if x["id"] == sid)


def users(sid):
    _, h = req("GET", "/api/sessions/%s/history" % sid)
    out = []
    for m in h.get("messages", []):
        if m["role"] == "user":
            t = "\n".join(b.get("text", "") for b in m["blocks"] if b.get("type") == "text")
            if t.strip():
                out.append(t)
    return out


def wait_idle(sid, limit, need_turns):
    t0 = time.time()
    acts = set()
    while time.time() - t0 < limit:
        me = run_of(sid)
        if me["run"].get("activity"):
            acts.add(me["run"]["activity"])
        if me["run"]["state"] in ("idle", "error") and (me.get("turns") or 0) >= need_turns:
            time.sleep(4)   # 검토 메시지가 곧 이어 나가는지 한 번 더 본다
            me = run_of(sid)
            if me["run"]["state"] in ("idle", "error"):
                return me, acts
        time.sleep(3)
    return run_of(sid), acts


try:
    for _ in range(50):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    req("GET", "/login?magic=" + auth.make_magic(5))
    _, pr = req("POST", "/api/projects", {"path": work, "name": "심층 시험"})

    # 1) 울트라 중단
    sid_c = "00000000-0000-4000-8000-0000000000c1"
    req("POST", "/api/sessions", {"project": pr["id"], "id": sid_c, "backend": "qwen", "effort": "ultra", "mode": "bypassPermissions"})
    st, _ = req("POST", "/api/sessions/%s/send" % sid_c, {"text": "calc.py를 자세히 설명해 주세요"})
    time.sleep(2)
    me = run_of(sid_c)
    check("울트라: 보내자 바쁨·갈래 표시", me["run"]["state"] == "busy" and "울트라" in (me["run"].get("activity") or ""), me["run"])
    req("POST", "/api/sessions/%s/interrupt" % sid_c, {})
    time.sleep(4)
    me = run_of(sid_c)
    check("울트라 중단: 바쁨 풀림", me["run"]["state"] != "busy", me["run"])
    check("울트라 중단: 메시지 안 보냄", not users(sid_c) and not me.get("turns"), me)

    # 2) 울트라 전체
    sid = "00000000-0000-4000-8000-0000000000a1"
    req("POST", "/api/sessions", {"project": pr["id"], "id": sid, "backend": "qwen", "effort": "ultra", "mode": "bypassPermissions"})
    t0 = time.time()
    st, _ = req("POST", "/api/sessions/%s/send" % sid, {"text": "calc.py의 add 함수가 이상합니다. 고쳐 주세요."})
    check("울트라: 보내기 200", st == 200)
    me, acts = wait_idle(sid, 900, 2)
    print("    걸린 시간 %d초, 상태 표시: %s" % (time.time() - t0, sorted(acts)), flush=True)
    us = users(sid)
    check("울트라: 첫 메시지에 갈래 초안 3개", us and "<bridge-drafts>" in us[0] and us[0].count("## 초안 ") == 3, us[:1])
    check("울트라: 자동 검토 1번만", sum(1 for u in us if "<bridge-review>" in u) == 1 and len(us) == 2, [u[:80] for u in us])
    check("울트라: 턴 2(본 + 검토)", me.get("turns") == 2, me)
    with open(os.path.join(work, "calc.py")) as f:
        code = f.read()
    check("울트라: add 고침", "a + b" in code and "a - b" not in code, code)

    # 3) 심층 = 검토만
    sid_d = "00000000-0000-4000-8000-0000000000d1"
    req("POST", "/api/sessions", {"project": pr["id"], "id": sid_d, "backend": "qwen", "effort": "deep", "mode": "bypassPermissions"})
    req("POST", "/api/sessions/%s/send" % sid_d, {"text": "17 × 23 은 얼마인가요? 숫자만."})
    me, _ = wait_idle(sid_d, 600, 2)
    us = users(sid_d)
    check("심층: 초안 없음·검토 1번", len(us) == 2 and "<bridge-drafts>" not in us[0] and "<bridge-review>" in us[1], [u[:80] for u in us])
finally:
    for s_ in ("00000000-0000-4000-8000-0000000000c1", "00000000-0000-4000-8000-0000000000a1", "00000000-0000-4000-8000-0000000000d1"):
        try:
            req("POST", "/api/sessions/%s/stop" % s_, {})
        except Exception:
            pass
    time.sleep(2)
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        srv.kill()
    subprocess.run(["tmux", "-L", "bridge-%d" % PORT, "kill-server"], capture_output=True)
    print("\n%d/%d 통과" % (sum(ok), len(ok)))
