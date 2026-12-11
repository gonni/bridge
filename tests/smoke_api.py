"""API 연기 시험 — 임시 자료 폴더·포트로 서버를 띄워 실제 Claude(haiku) 한 턴을 돌린다.

  /opt/homebrew/bin/python3.13 tests/smoke_api.py [작업폴더]

확인: 1회용 링크 로그인 · 출처/머리글 검사 · 프로젝트·세션 만들기 · 첨부 올리기 · 보내기 ·
      SSE(블록·글자·권한 요청·결과) · 질문 카드 응답 · 기록 읽기 · 터미널 WebSocket.
"""
import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8299
work = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="bridge-work-")
data = tempfile.mkdtemp(prefix="bridge-data-")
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
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra) if extra and not cond else ""), flush=True)


for _ in range(50):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
        break
    except Exception:
        time.sleep(0.2)

cookie = {}


def req(method, path, body=None, headers=None, raw=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    h = {"X-Bridge": "1"}
    if cookie:
        h["Cookie"] = "bridge_s=" + cookie["v"]
    if body is not None:
        raw = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    c.request(method, path, body=raw, headers=h)
    r = c.getresponse()
    data_ = r.read()
    sc = r.getheader("Set-Cookie")
    if sc and sc.startswith("bridge_s="):
        cookie["v"] = sc.split(";")[0].split("=", 1)[1]
    try:
        return r.status, json.loads(data_)
    except Exception:
        return r.status, data_


try:
    st, _ = req("GET", "/api/state")
    check("로그인 없이 상태 → 401", st == 401)
    tok = auth.make_magic(5)
    st, _ = req("GET", "/login?magic=" + tok)
    check("1회용 링크 → 302 + 쿠키", st == 302 and cookie.get("v"))
    st, _ = req("GET", "/login?magic=" + tok)
    check("같은 링크 두 번째 → 403", st == 403)
    st, _ = req("POST", "/api/projects", {"path": work}, headers={"X-Bridge": ""})
    check("X-Bridge 없는 POST → 403", st == 403)
    st, _ = req("POST", "/api/projects", {"path": work}, headers={"Origin": "https://evil.example"})
    check("다른 출처 POST → 403", st == 403)
    st, pr = req("POST", "/api/projects", {"path": work, "name": "시험"})
    check("프로젝트 만들기", st == 200 and pr.get("id"), pr)
    sid = "11111111-2222-4333-8444-%012x" % int(time.time())
    png = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082")
    st, up = req("POST", "/api/upload?sid=" + sid, raw=png, headers={"X-Filename": "red%20dot.png", "Content-Type": "application/octet-stream"})
    check("그림 올리기", st == 200 and up.get("kind") == "image", up)
    st, ses = req("POST", "/api/sessions", {"project": pr["id"], "id": sid, "backend": "claude", "model": "haiku",
                                             "mode": "default"})
    check("세션 만들기(우리가 정한 id)", st == 200 and ses.get("id") == sid, ses)

    events = []
    stop = threading.Event()
    cid = "test-client"

    def sse():
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
        c.request("GET", "/api/events?cid=" + cid, headers={"Cookie": "bridge_s=" + cookie["v"]})
        r = c.getresponse()
        buf = b""
        while not stop.is_set():
            ch = r.read1(65536) if hasattr(r, "read1") else r.read(1)
            if not ch:
                break
            buf += ch
            while b"\n\n" in buf:
                part, buf = buf.split(b"\n\n", 1)
                for line in part.split(b"\n"):
                    if line.startswith(b"data: "):
                        events.append(json.loads(line[6:]))

    th = threading.Thread(target=sse, daemon=True)
    th.start()
    time.sleep(0.5)
    req("POST", "/api/watch", {"cid": cid, "sid": sid})
    st, r = req("POST", "/api/sessions/%s/send" % sid,
                {"text": "첨부한 1px 그림의 색을 한 단어로 말한 뒤, Bash로 `echo bridge-ok > out.txt` 를 실행하고, "
                         "AskUserQuestion 으로 '계속할까요?'(예/아니요)를 물은 다음, 답을 한 단어로 말하세요.",
                 "attachments": [up]})
    check("보내기", st == 200, r)
    t0 = time.time()
    answered = set()
    perm_tool = None
    while time.time() - t0 < 150:
        for e in list(events):
            if e.get("t") == "perm" and e["req"]["rid"] not in answered:
                rq = e["req"]
                answered.add(rq["rid"])
                if rq["kind"] == "tool":
                    perm_tool = rq["tool"]
                    req("POST", "/api/sessions/%s/respond" % sid, {"rid": rq["rid"], "behavior": "allow"})
                elif rq["kind"] == "question":
                    q = rq["input"]["questions"][0]["question"]
                    req("POST", "/api/sessions/%s/respond" % sid, {"rid": rq["rid"], "behavior": "allow", "answers": {q: "예"}})
        if any(e.get("t") == "result" for e in events):
            break
        time.sleep(0.3)
    kinds = {}
    for e in events:
        kinds[e.get("t")] = kinds.get(e.get("t"), 0) + 1
    print("  사건 종류:", kinds)
    check("권한 요청(default 모드 Bash) 받음", perm_tool == "Bash", perm_tool)
    check("질문 카드 받음", any(e.get("t") == "perm" and e["req"]["kind"] == "question" for e in events))
    check("부분 글자(d) 받음", kinds.get("d", 0) > 0)
    check("결과(result) 받음", kinds.get("result", 0) == 1)
    check("out.txt 생김", os.path.exists(os.path.join(work, "out.txt")))
    res = [e for e in events if e.get("t") == "result"]
    check("오류 아님", res and not res[0]["is_error"], res[:1])
    time.sleep(1.0)
    st, h = req("GET", "/api/sessions/%s/history" % sid)
    roles = [m["role"] for m in h.get("messages", [])]
    check("기록 읽기", st == 200 and "assistant" in roles and h.get("found"), (st, roles))
    first_user = next((m for m in h["messages"] if m["role"] == "user"), None)
    check("기록에 첨부 그림·첨부 목록", first_user and any(b["type"] == "image" for b in first_user["blocks"])
          and "<attachments>" in json.dumps(first_user, ensure_ascii=False))
    st, s2 = req("GET", "/api/state")
    me = next(x for x in s2["sessions"] if x["id"] == sid)
    check("상태: 쉼(idle)·턴 1", me["run"]["state"] == "idle" and me["turns"] == 1, me["run"])
    st, fl = req("GET", "/api/files?project=%s&path=" % pr["id"])
    check("파일 목록", st == 200 and any(i["name"] == "out.txt" for i in fl["items"]))
    st, fr = req("GET", "/api/files?project=%s&op=read&path=out.txt" % pr["id"])
    check("파일 읽기", st == 200 and fr.get("text", "").strip() == "bridge-ok", fr)
    st, bad = req("GET", "/api/files?project=%s&op=read&path=../../../../etc/passwd" % pr["id"])
    check("프로젝트 밖 경로 막힘", st == 400)
    st, g = req("GET", "/api/gpu2")
    check("gpu2 상태", st == 200 and "verdict" in g, g.get("error"))

    # 터미널
    st, t = req("POST", "/api/terms", {"project": pr["id"]})
    check("터미널 만들기", st == 200 and t.get("id"), t)
    s = socket.create_connection(("127.0.0.1", PORT))
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET /api/terms/%s/ws HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nCookie: bridge_s=%s\r\n\r\n" % (t["id"], PORT, key, cookie["v"])).encode())
    hs = s.recv(4096)
    check("WebSocket 핸드셰이크", hs.startswith(b"HTTP/1.1 101"), hs[:60])

    def frame(payload, op=1):
        m = os.urandom(4)
        p = bytes(b ^ m[i % 4] for i, b in enumerate(payload))
        return bytes([0x80 | op, 0x80 | len(p)]) + m + p
    s.sendall(frame(json.dumps({"i": "echo term-$((40+2))\n"}).encode()))
    got = b""
    s.settimeout(1)
    t1 = time.time()
    while time.time() - t1 < 8 and b"term-42" not in got:
        try:
            got += s.recv(65536)
        except socket.timeout:
            pass
    check("터미널 입출력", b"term-42" in got)
    s.close()
    req("POST", "/api/terms/%s/close" % t["id"], {})
    req("POST", "/api/sessions/%s/stop" % sid, {})
    stop.set()
finally:
    srv.terminate()
    try:
        srv.wait(timeout=10)
    except Exception:
        srv.kill()
    if config.TMUX_BIN:   # 세션의 claude 는 tmux 붙잡이 안에서 돈다 — 시험 소켓째 정리
        subprocess.run([config.TMUX_BIN, "-L", "bridge-%d" % PORT, "kill-server"], capture_output=True)

print("\n%d/%d 통과" % (sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
