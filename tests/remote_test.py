"""원격 작업 기능 시험 — 앱 푸시(server/push.py) · 5시간 창 사용처(server/window.py) · 질의 요약(server/qsum.py) ·
개발 서버 중계(server/relay.py) · 파일 올리기·폴더 zip·파일 링크·Mac 전체 뿌리(server/app.py · preview.py).

중계·파일은 Bridge 서버(app.H)를 빈 포트에 띄우고, 가짜 개발 서버(HTTP + 웹소켓 흉내)를 하나 더 띄워 실제 요청으로 본다.
    /opt/homebrew/bin/python3.13 tests/remote_test.py
"""
import base64
import http.client
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

tmp = tempfile.mkdtemp(prefix="bridge-remote-", dir="/var/tmp")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import app, auth, config, preview, push, qsum, relay, runner, store, tasksync, window  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


config.ensure_dirs()
store.load()

# ====================================================================== 앱 푸시
print("[앱 푸시]")
d, pub = push.keys()
msg = b"hello"
sig = push.sign(d, msg)
check("서명 64바이트 · 검증", len(sig) == 64 and push.verify(pub, msg, sig))
check("다른 글은 검증 실패", not push.verify(pub, b"hellp", sig))
check("공개 열쇠 65바이트(04로 시작)", len(pub) == 65 and pub[0] == 4)
check("열쇠 파일 600", oct(os.stat(os.path.join(push.DIR, "vapid.json")).st_mode & 0o777) == "0o600")
j = push._jwt("https://fcm.googleapis.com", d, pub)
h_, b_, s_ = j.split(".")
claims = json.loads(base64.urlsafe_b64decode(b_ + "=="))
check("JWT aud · sub(이메일 아님)", claims["aud"] == "https://fcm.googleapis.com" and "@localhost" in claims["sub"] or claims["sub"].startswith("https://"))
check("JWT 서명 검증", push.verify(pub, (h_ + "." + b_).encode(), base64.urlsafe_b64decode(s_ + "==")))
try:
    push.subscribe({"endpoint": "http://evil/x"})
    check("http 구독 거절", False)
except ValueError:
    check("http 구독 거절", True)
sent = []
push._send_one = lambda sid, sub, d, pub: sent.append(sid) or 201
ep = "https://fcm.googleapis.com/fcm/send/abc"
psid = push.subscribe({"endpoint": ep, "keys": {}}, "시험 기기")
check("구독 목록", [x["label"] for x in push.public_list()] == ["시험 기기"])
n = push.notify("제목", "본문", url="#/s/x", tag="x", force=True)
time.sleep(0.3)
check("알림 → 전달 시도", n == 1 and sent == [psid], sent)
got = push.pull(ep)
check("가져가기 → 내용", len(got) == 1 and got[0]["title"] == "제목")
check("가져간 뒤 비움", push.pull(ep) == [])
check("모르는 구독은 빈 목록", push.pull("https://x/y") == [])
push.seen_visible()
check("화면을 보는 중이면 안 보냄", push.notify("a") == 0)
push._visible["t"] = 0
sent.clear()
push.on_event({"t": "sess", "sid": "s1", "why": "done", "sess": {"title": "작업", "project": "p1"}}, lambda pid: "프로젝트")
push.on_event({"t": "sess", "sid": "s1", "why": "done", "sess": {"title": "작업"}})       # 5초 안 같은 사건 — 건너뜀
push.on_event({"t": "sess", "sid": "s2", "why": "done", "quiet": True, "sess": {}})       # 조용한 사건
push.on_event({"t": "sess", "sid": "s3", "why": "update", "sess": {}})                     # 끝·질문·오류가 아님
time.sleep(0.3)
q = push.pull(ep)
check("세션 끝 → 알림 1개", len(q) == 1 and q[0]["title"] == "작업 — 끝났습니다" and q[0]["body"] == "프로젝트" and q[0]["url"] == "#/s/s1", q)
push._deliver.__globals__["_send_one"] = lambda sid, sub, d, pub: 410
push.notify("x", force=True)
time.sleep(0.3)
check("410이면 구독 지움", push.public_list() == [])

# ====================================================================== 5시간 창
print("[5시간 창 사용처]")
now = time.time()
runner.RATE["five_hour"] = {"utilization": 0.5, "resetsAt": now + 3600}     # 창 = 지금 − 4시간부터
check("창 시작 = 초기화 − 5시간", abs(window.window_start(now) - (now - 4 * 3600)) < 1)
proj_dir = "/var/tmp/wproj"
os.makedirs(proj_dir, exist_ok=True)
pr = store.add_project("창 시험", proj_dir)
folder = os.path.join(config.CLAUDE_PROJECTS, proj_dir.replace("/", "-"))
os.makedirs(os.path.join(folder, "sid-a", "subagents"), exist_ok=True)


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".000Z"


def line(t, mid, model="claude-opus-5-5", inp=0, out=0, cr=0, cw=0):
    return json.dumps({"type": "assistant", "cwd": proj_dir, "timestamp": iso(t), "message": {
        "id": mid, "model": model, "usage": {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr,
                                             "cache_creation_input_tokens": cw}}}) + "\n"


pad = json.dumps({"type": "user", "timestamp": iso(now - 6 * 3600), "message": {"content": "x" * 4000}}) + "\n"
with open(os.path.join(folder, "sid-a.jsonl"), "w") as f:
    for i in range(200):                                  # 창 앞의 긴 기록(이분 탐색이 건너뛰어야 함)
        f.write(pad)
        f.write(line(now - 6 * 3600 + i, "old%d" % i, out=1000))
    f.write(line(now - 3600, "m1", inp=100, out=10))      # 100 + 50 = 150
    f.write(line(now - 3500, "m1", inp=100, out=10))      # 같은 응답 — 한 번만
    f.write(line(now - 3000, "m2", model="claude-sonnet-5-5", cr=1000))   # 100 × 0.6 = 60
    f.write(line(now - 2000, "q1", model="qwen4-35b-a3b", out=99999))    # Claude 아님
with open(os.path.join(folder, "sid-a", "subagents", "agent-1.jsonl"), "w") as f:
    f.write(line(now - 1000, "s1", cw=80))                # 100
with open(os.path.join(folder, "sid-b.jsonl"), "w") as f:
    f.write(line(now - 100, "b1", out=200))               # 1000
check("기록이 이분 탐색할 만큼 큼", os.path.getsize(os.path.join(folder, "sid-a.jsonl")) > 262144 * 2)
off = window.find_offset(os.path.join(folder, "sid-a.jsonl"), now - 4 * 3600)
check("이분 탐색이 창 앞 기록을 건너뜀", off > 262144, off)
v = window.compute(now)
ss = {s["sid"]: s for s in v["sessions"]}
check("대화 2개", set(ss) == {"sid-a", "sid-b"}, list(ss))
check("무게: 중복·Qwen 빼고 서브에이전트 더함", ss["sid-a"]["w"] == 310 and ss["sid-a"]["sub_w"] == 100, ss.get("sid-a"))
check("순위(많이 쓴 순)", [s["sid"] for s in v["sessions"]] == ["sid-b", "sid-a"])
check("비중 % · 한도 몫", ss["sid-b"]["pct"] == round(100 * 1000 / 1310, 1) and ss["sid-b"]["limit_pt"] == round(ss["sid-b"]["pct"] * 0.5, 1))
check("프로젝트 하나로 묶음(Bridge 프로젝트 이름)", len(v["projects"]) == 1 and v["projects"][0]["n"] == 2 and v["projects"][0]["w"] == 1310
      and v["projects"][0]["name"] == "창 시험", v["projects"])
with open(os.path.join(folder, "sid-b.jsonl"), "a") as f:
    f.write(line(now - 50, "b2", out=100))
v2 = window.compute(now)
check("늘어난 부분만 더함", {s["sid"]: s for s in v2["sessions"]}["sid-b"]["w"] == 1500)
v3 = window.compute(now + 4 * 3600 + 3000)          # 창이 지나 초기화됨 → 지금 − 5시간(= now − 600s)부터
check("창이 넘어가면 앞 기록이 빠짐", [s["sid"] for s in v3["sessions"]] == ["sid-b"], [s["sid"] for s in v3["sessions"]])

# ====================================================================== 질의 요약
print("[질의 요약]")
calls = []


def fake_ask(system, prompt, rec, **_kw):
    calls.append(prompt)
    return {"title": "화면 개선", "points": ["질의 띠 요약", "5시간 사용처", " "]}


tasksync.ask_json = fake_ask
qsum.tasksync.ask_json = fake_ask
text = "UI를 개선하겠습니다.\n---\n" + "긴 요청 " * 50
r1 = qsum.summarize(text)
r2 = qsum.summarize(text + "  ")
check("요약 결과(빈 항목 뺌)", r1 == {"title": "화면 개선", "points": ["질의 띠 요약", "5시간 사용처"]}, r1)
check("같은 글은 다시 묻지 않음", len(calls) == 1 and r2 == r1)
qsum._db = None
check("저장해 둔 것을 다시 읽음", qsum.cached(text) == r1)

# ====================================================================== Bridge 서버 + 가짜 개발 서버
print("[개발 서버 중계]")


class Dev(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype="text/plain", extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
            self.wfile.flush()
            self.close_connection = True
            while True:
                b = self.connection.recv(1024)
                if not b:
                    return
                self.connection.sendall(b"echo:" + b)
        if self.path == "/":
            return self.reply(200, b'<html><script src="/src/main.js"></script></html>', "text/html",
                              [("Set-Cookie", "app=1; Path=/"), ("Set-Cookie", "bridge_x=evil; Path=/"), ("X-Frame-Options", "DENY")])
        if self.path == "/src/main.js":
            return self.reply(200, b"console.log(1)", "text/javascript")
        if self.path == "/redir":
            return self.reply(302, b"", extra=[("Location", "http://localhost:%d/target?a=1" % DEV_PORT)])
        if self.path == "/chunk":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in (b"abc", b"defg"):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
            self.wfile.write(b"0\r\n\r\n")
            return
        if self.path.startswith("/hdr"):
            return self.reply(200, json.dumps({"host": self.headers.get("Host"), "cookie": self.headers.get("Cookie"),
                                               "referer": self.headers.get("Referer"), "path": self.path}).encode())
        return self.reply(404, b"dev 404 " + self.path.encode())

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        self.reply(200, json.dumps({"m": self.command, "body": body.decode(), "cookie": self.headers.get("Cookie")}).encode())

    do_PUT = do_POST


dev = ThreadingHTTPServer(("127.0.0.1", 0), Dev)
DEV_PORT = dev.server_address[1]
threading.Thread(target=dev.serve_forever, daemon=True).start()
srv = app.Server(("127.0.0.1", 0), app.H)
PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
HOST = "127.0.0.1:%d" % PORT
tok = auth.new_session("127.0.0.1", "test", "test")
CK = "%s=%s" % (auth.COOKIE, tok)


def req(method, path, body=None, headers=None, cookie=True):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    hd = {"Host": HOST}
    if cookie:
        hd["Cookie"] = CK
    hd.update(headers or {})
    c.request(method, path, body=body, headers=hd)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data


r, data = req("GET", "/api/relay-token?port=%d" % DEV_PORT)
key = json.loads(data)["token"]
check("열쇠 받기", r.status == 200 and len(key) >= 20)
r, _ = req("GET", "/api/relay-token?port=%d" % DEV_PORT, cookie=False)
check("열쇠는 로그인해야", r.status == 401)
r, _ = req("GET", "/api/relay-token?port=%d" % config.PORT)
check("Bridge 자신은 중계 안 함", r.status == 400)
r, data = req("GET", "/l/%s/" % key, cookie=False)
cookies = r.headers.get_all("Set-Cookie") or []
check("/l/<열쇠>/ → 개발 서버 첫 화면(로그인 없이)", r.status == 200 and b"/src/main.js" in data)
check("Referrer-Policy same-origin · X-Frame-Options 뺌", r.headers.get("Referrer-Policy") == "same-origin" and not r.headers.get("X-Frame-Options"))
check("위쪽 bridge* 쿠키는 버리고 중계 쿠키를 붙임", any(c.startswith("app=1") for c in cookies) and not any(c.startswith("bridge_x") for c in cookies)
      and any(c.startswith("bridge_relay=" + key) for c in cookies), cookies)
r, _ = req("GET", "/l/%s" % key)
check("끝 / 없으면 붙여 돌려보냄", r.status == 302 and r.headers["Location"] == "/l/%s/" % key)
ref = "http://%s/l/%s/" % (HOST, key)
r, data = req("GET", "/src/main.js", headers={"Referer": ref}, cookie=False)
check("절대 경로 + Referer → 중계", r.status == 200 and data == b"console.log(1)")
r, data = req("GET", "/src/main.js")
check("Referer 없으면 Bridge 몫(중계 안 함)", r.status == 404 and b"console" not in data)
r, data = req("GET", "/hdr/font.woff", headers={"Referer": "http://%s/src/a.css" % HOST, "Cookie": "bridge_relay=" + key}, cookie=False)
j = json.loads(data)
check("열쇠 없는 Referer는 중계 쿠키로", r.status == 200 and j["path"] == "/hdr/font.woff")
check("위로는 Host=localhost · bridge 쿠키 안 보냄", j["host"] == "localhost:%d" % DEV_PORT and not (j["cookie"] or "").count("bridge"), j)
r, _ = req("GET", "/hdr/x", headers={"Referer": "http://other.example/l/%s/" % key})
check("다른 호스트 Referer는 중계 안 함", r.status == 404)
r, _ = req("GET", "/about", headers={"Referer": ref, "Sec-Fetch-Mode": "navigate"})
check("주소창 이동은 /l/<열쇠>/ 아래로", r.status == 302 and r.headers["Location"] == "/l/%s/about" % key)
r, _ = req("GET", "/l/%s/redir" % key)
check("위쪽 Location(localhost 절대 주소) 고쳐 씀", r.status == 302 and r.headers["Location"] == "/l/%s/target?a=1" % key, r.headers.get("Location"))
r, data = req("GET", "/l/%s/chunk" % key)
check("길이 없는 응답(chunked) 그대로", data == b"abcdefg")
r, data = req("POST", "/api/echo", body=b"hi", headers={"Referer": ref, "Content-Type": "text/plain"})
j = json.loads(data)
check("POST 중계(X-Bridge 없이) · Bridge 쿠키 안 넘김", r.status == 200 and j["m"] == "POST" and j["body"] == "hi" and not j["cookie"], j)
r, data = req("PUT", "/l/%s/x" % key, body=b"put!")
check("PUT 중계", r.status == 200 and json.loads(data)["body"] == "put!")
r, _ = req("DELETE", "/api/x")
check("중계가 아닌 PUT·DELETE는 405", r.status == 405)
r, data = req("GET", "/l/%s/" % ("A" * 24))
check("모르는 열쇠 404", r.status == 404 and "만료" in data.decode())
s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
s.sendall(("GET /l/%s/ws HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: x\r\n"
           "Sec-WebSocket-Version: 13\r\n\r\n" % (key, HOST)).encode())
head = b""
while b"\r\n\r\n" not in head:
    head += s.recv(1024)
s.sendall(b"ping")
got = b""
t0 = time.time()
while b"echo:ping" not in got and time.time() - t0 < 3:
    got += s.recv(1024)
s.close()
check("웹소켓 이어 주기", head.startswith(b"HTTP/1.1 101") and b"echo:ping" in got, (head[:40], got))
dev.server_close()
dev.shutdown()
r, data = req("GET", "/l/%s/" % key)
check("개발 서버가 꺼지면 502", r.status == 502 and "닿지 않습니다" in data.decode())

# ====================================================================== 파일: 올리기 · zip · 링크 · Mac 전체
print("[파일 탭]")
proot = os.path.join(tmp, "proj")
os.makedirs(os.path.join(proot, "node_modules", "x"), exist_ok=True)
open(os.path.join(proot, "node_modules", "x", "big.js"), "w").write("x")
open(os.path.join(proot, "keep.txt"), "w").write("keep")
pid = store.add_project("파일 시험", proot)["id"]
P = {"X-Bridge": "1"}
r, data = req("POST", "/api/files/put?project=%s&path=sub&name=a/b.txt" % pid, body=b"hello", headers=P)
check("올리기(하위 폴더 만들며)", r.status == 200 and open(os.path.join(proot, "sub", "a", "b.txt")).read() == "hello", data)
r, _ = req("POST", "/api/files/put?project=%s&path=sub&name=a/b.txt" % pid, body=b"again", headers=P)
check("있으면 409", r.status == 409 and open(os.path.join(proot, "sub", "a", "b.txt")).read() == "hello")
r, _ = req("POST", "/api/files/put?project=%s&path=sub&name=a/b.txt&overwrite=1" % pid, body=b"again", headers=P)
check("덮어쓰기", r.status == 200 and open(os.path.join(proot, "sub", "a", "b.txt")).read() == "again")
r, _ = req("POST", "/api/files/put?project=%s&path=&name=../evil.txt" % pid, body=b"x", headers=P)
check("이름의 .. 거절", r.status == 400 and not os.path.exists(os.path.join(tmp, "evil.txt")))
r, _ = req("POST", "/api/files/put?project=%s&path=../..&name=evil.txt" % pid, body=b"x", headers=P)
check("폴더 밖 거절", r.status == 400)
r, _ = req("POST", "/api/files/put?project=%s&path=&name=x.txt" % pid, body=b"x")
check("X-Bridge 없으면 거절", r.status == 403)
r, _ = req("POST", "/api/files/put?project=%s&path=&name=sub" % pid, body=b"x", headers=P)
check("폴더 이름과 겹치면 409", r.status == 409)
UPID = "ab" * 16
r, _ = req("POST", "/api/upload/part?up=%s&off=0" % UPID, body=b"12345", headers=P)
r2, _ = req("POST", "/api/upload/part?up=%s&off=5" % UPID, body=b"xx", headers=P)
r3, _ = req("POST", "/api/upload/part?up=%s&off=5" % UPID, body=b"6789", headers=P)
check("조각 올리기(같은 조각 다시 보내기)", (r.status, r2.status, r3.status) == (200, 200, 200))
r, _ = req("POST", "/api/upload/part?up=%s&off=99" % UPID, body=b"x", headers=P)
check("건너뛴 조각 거절", r.status == 400)
r, _ = req("POST", "/api/upload/part?up=../x&off=0", body=b"x", headers=P)
check("이상한 조각 id 거절", r.status == 400)
r, _ = req("POST", "/api/files/put?project=%s&path=&name=big.bin&up=%s&size=10" % (pid, UPID), body=b"", headers=P)
check("길이가 다르면 거절", r.status == 400 and not os.path.exists(os.path.join(proot, "big.bin")))
r, _ = req("POST", "/api/files/put?project=%s&path=&name=keep.txt&up=%s&size=9" % (pid, UPID), body=b"", headers=P)
check("조각도 있으면 409", r.status == 409)
r, _ = req("POST", "/api/files/put?project=%s&path=&name=big.bin&up=%s&size=9" % (pid, UPID), body=b"", headers=P)
check("409 뒤 같은 조각으로 마무리", r.status == 200 and open(os.path.join(proot, "big.bin")).read() == "123456789")
req("POST", "/api/upload/part?up=%s&off=0" % UPID, body=b"att", headers=P)
r, data = req("POST", "/api/upload?sid=11111111-2222-4333-8444-555555555555&up=%s&size=3" % UPID, body=b"", headers=dict(P, **{"X-Filename": "a.bin"}))
check("첨부도 조각으로", r.status == 200 and open(json.loads(data)["path"]).read() == "att", data)
check("남은 조각 없음", not os.listdir(os.path.join(config.DATA, "parts")))
check("남은 .part 없음", not [f for _, _, fs in os.walk(proot) for f in fs if f.endswith(".bridge-part")])
r, data = req("GET", "/api/files/zip?project=%s&path=" % pid)
names = zipfile.ZipFile(io.BytesIO(data)).namelist() if r.status == 200 else []
check("폴더 zip(node_modules 뺌)", "proj/keep.txt" in names and "proj/sub/a/b.txt" in names and not any("node_modules" in n for n in names), names)
check("zip 내려받기 머리글", "attachment" in (r.headers.get("Content-Disposition") or "") and "proj.zip" in r.headers.get("Content-Disposition"))
r, data = req("GET", "/api/files/zip?project=%s&path=&all=1" % pid)
check("모두 넣기", any("node_modules" in n for n in zipfile.ZipFile(io.BytesIO(data)).namelist()))
check("임시 zip 지움", not os.listdir(os.path.join(config.DATA, "tmp")))
r, data = req("POST", "/api/filelinks", body=json.dumps({"project": pid, "path": "keep.txt", "ttl": "1h"}), headers=P)
fl = json.loads(data)
check("파일 링크 만들기", r.status == 200 and fl["url"].endswith("/keep.txt") and fl["exp"] - time.time() <= 3600)
r, data = req("GET", fl["url"], cookie=False)
check("링크로 열기(로그인 없이)", r.status == 200 and data == b"keep")
r, _ = req("GET", fl["url"] + "?dl=1", cookie=False)
check("?dl=1 내려받기", "attachment" in (r.headers.get("Content-Disposition") or ""))
r, _ = req("GET", "/p/%s/sub/a/b.txt" % fl["token"], cookie=False)
check("같은 열쇠로 다른 파일은 안 됨", r.status == 404)
preview._files = None
r, data = req("GET", fl["url"], cookie=False)
check("다시 읽어도(재시작 흉내) 유지", r.status == 200 and data == b"keep")
r, data = req("GET", "/api/filelinks?project=%s&path=keep.txt" % pid)
check("링크 목록", len(json.loads(data)["items"]) == 1)
req("POST", "/api/filelinks/revoke", body=json.dumps({"token": fl["token"]}), headers=P)
r, _ = req("GET", fl["url"], cookie=False)
check("끊은 뒤 404", r.status == 404)
r, data = req("GET", "/api/files?project=fs&path=%s" % proot.lstrip("/"))
check("Mac 전체 뿌리로 프로젝트 밖 폴더 보기", r.status == 200 and "keep.txt" in [i["name"] for i in json.loads(data)["items"]])
r, _ = req("GET", "/api/preview-token?project=fs")
check("Mac 전체 뿌리 미리 보기 열쇠는 맨 위 거절", r.status == 400)
r, data = req("GET", "/api/preview-token?project=fs&dir=%s" % proot.lstrip("/"))
pt = json.loads(data).get("token")
r, data = req("GET", "/p/%s/keep.txt" % pt, cookie=False)
check("그 폴더 열쇠로만", data == b"keep")
r, data = req("GET", "/api/usage/window")
check("/api/usage/window", r.status == 200 and "sessions" in json.loads(data))
r, data = req("GET", "/api/push/key")
check("/api/push/key", r.status == 200 and len(base64.urlsafe_b64decode(json.loads(data)["key"] + "=")) == 65)
r, data = req("GET", "/sw.js", cookie=False)
check("/sw.js", r.status == 200 and b"pushManager" in data and "javascript" in r.headers.get("Content-Type"))
r, data = req("POST", "/api/qsum", body=json.dumps({"text": text}), headers=P)
check("/api/qsum(저장해 둔 것)", r.status == 200 and json.loads(data)["summary"]["title"] == "화면 개선")
r, data = req("GET", "/api/relay/ports")
check("/api/relay/ports", r.status == 200 and isinstance(json.loads(data)["items"], list))

srv.shutdown()
shutil.rmtree(tmp, ignore_errors=True)
shutil.rmtree(proj_dir, ignore_errors=True)
print("\n%d 통과 · %d 실패" % (ok, fail))
sys.exit(1 if fail else 0)
