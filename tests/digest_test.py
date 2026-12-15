"""오늘의 진행 현황(server/digest.py) 시험 — 모델 없이(가짜 응답), 가짜 대화 파일로.

확인: 늘어난 부분만 읽기 · 새 내용 없는 세션은 모델을 부르지 않음 · 새 내용만 넘김 · 끝낸 일 쌓기 ·
범위를 넓히면 처음부터 · 프로그램이 띄운 대화(sdk) 빼기 · 전체 정리는 입력이 같으면 다시 안 부름 · Qwen 꺼짐 → Claude ·
Claude는 API 먼저(가짜 HTTP 서버), 크레딧 부족·과부하·거절이면 구독(claude -p, 가짜)으로.
    /opt/homebrew/bin/python3.13 tests/digest_test.py
"""
import json
import os
import sys
import tempfile
import time

tmp = tempfile.mkdtemp(prefix="bridge-digest-")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config, digest, store  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


proj = os.path.join(config.CLAUDE_PROJECTS, "-work-demo")
os.makedirs(proj, exist_ok=True)
config.ensure_dirs()
store.load()
NOW = time.time()


def iso(ep):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ep))


def line(kind, text, ep, entry="sdk-cli"):
    if kind == "user":
        d = {"type": "user", "message": {"role": "user", "content": text}}
    else:
        d = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}
    d.update(timestamp=iso(ep), cwd="/work/demo", entrypoint=entry, sessionId="x")
    return json.dumps(d, ensure_ascii=False) + "\n"


def write(sid, lines, mode="a"):
    with open(os.path.join(proj, sid + ".jsonl"), mode, encoding="utf-8") as f:
        f.write("".join(lines))


A = "aaaaaaaa-0000-4000-8000-000000000001"   # Bridge 세션
B = "bbbbbbbb-0000-4000-8000-000000000002"   # 터미널(cli)
C = "cccccccc-0000-4000-8000-000000000003"   # 프로그램이 띄움(sdk, Bridge 아님)
old = digest.since_of("today") - 86400 * 1.5          # 어제보다 앞(3일 범위 안)
write(A, [line("user", "어제 질문: 설계 정리", old), line("assistant", "어제 답", old + 5),
          line("user", "오늘 질문 1: 로그인 화면 만들기", NOW - 600), line("assistant", "만들었습니다. 다음으로 무엇을 할까요?", NOW - 590)], "w")
write(B, [line("user", "터미널 대화", NOW - 300, "cli"), line("assistant", "네", NOW - 290, "cli")], "w")
write(C, [line("user", "# 자동 지침", NOW - 200), line("assistant", "처리", NOW - 190)], "w")
pid = store.add_project("demo", tmp)["id"]
store.add_session(A, pid, "claude", model="", mode="bypassPermissions", title="데모 세션", cwd="/work/demo")

calls = []


def fake(self, system, prompt):
    calls.append(("overall" if system == digest.SYSTEM_OVERALL else "fold", prompt))
    if system == digest.SYSTEM_OVERALL:
        return {"headline": "s1은 진행 중(s1, s2)", "priorities": [{"s": "s1", "what": "s1 확인", "why": "급함"}]}, "qwen"
    n = sum(1 for c in calls if c[0] == "fold")
    return {"topic": "로그인", "goal": "로그인 화면", "status": "waiting", "now": "질문 %d" % n,
            "done_new": ["일 %d" % n], "decisions": [{"q": "다음 작업 지시", "options": []}], "next": ["다음"], "issues": []}, "qwen"


orig_ask = digest._Engine.ask
digest._Engine.ask = fake
digest.qwen_ok = lambda: True


def run(**kw):
    evs = []
    digest.PUBLISH = evs.append
    digest.start(**kw)
    t0 = time.time()
    while not any(e.get("state") in ("done", "error") for e in evs):
        time.sleep(0.05)
        if time.time() - t0 > 20:
            raise SystemExit("시간 초과")
    return evs[-1]


try:
    v = digest.view("today")
    sids = [x["sid"] for x in v["items"]]
    check("오늘 세션 2개(Bridge + 터미널)", sorted(sids) == sorted([A, B]), sids)
    check("프로그램이 띄운 대화 1개 뺌", v["skipped_auto"] == 1)
    check("처음엔 둘 다 새 내용", v["stale"] == 2)

    e = run(rng="today", engine="auto")
    check("첫 분석 끝남(사건 종류 digest)", e.get("t") == "digest" and e["state"] == "done", e)
    fold = [c for c in calls if c[0] == "fold"]
    check("세션마다 한 번씩 + 전체 한 번", len(fold) == 2 and len(calls) == 3, len(calls))
    pa = next(p for _, p in fold if "로그인 화면 만들기" in p)
    check("처음 보는 세션: 오늘 대화 + 앞선 맥락(어제 질문)", "어제 질문" in pa and "앞선 맥락" in pa)
    st = digest.load_session(A)
    check("상태·읽은 위치 저장", st and st["read_to"] == os.path.getsize(os.path.join(proj, A + ".jsonl")))
    ov = digest.view("today")["overall"]
    check("전체 글에서 s1 표시를 주제로 바꿈", "s1" not in ov["headline"] and "「로그인」" in ov["headline"], ov["headline"])
    check("우선순위 표시 → 세션 id", ov["priorities"] and ov["priorities"][0]["sid"] in (A, B))

    calls.clear()
    e = run(rng="today")
    check("새 내용 없으면 모델 안 부름", not calls and e["analyzed"] == 0, len(calls))

    write(A, [line("user", "오늘 질문 2: 비밀번호 찾기도", NOW - 60), line("assistant", "넣었습니다", NOW - 50)])
    write(A, ['{"type":"last-prompt","lastPrompt":"x"}\n'])
    v = digest.view("today")
    check("늘어난 세션만 새 내용", [x["sid"] for x in v["items"] if x["stale"]] == [A])
    e = run(rng="today")
    fold = [c for c in calls if c[0] == "fold"]
    check("늘어난 세션만 다시 분석", len(fold) == 1 and e["analyzed"] == 1)
    p = fold[0][1]
    check("새 대화만 넘김(앞 질문은 빠짐)", "비밀번호 찾기" in p and "로그인 화면 만들기" not in p)
    check("지금까지의 상태를 함께 넘김", "지금까지의 상태" in p and ('"일 1"' in p or '"일 2"' in p))
    st = digest.load_session(A)
    check("끝낸 일 쌓임", len(st["done"]) == 2, st["done"])

    write(A, ['{"type":"attachment","x":1}\n'])
    calls.clear()
    e = run(rng="today")
    check("글 없이 늘어나면 모델 안 부름", not [c for c in calls if c[0] == "fold"])

    calls.clear()
    e = run(rng="3d")
    fold = [c for c in calls if c[0] == "fold"]
    check("범위를 넓히면 그 세션은 처음부터", any("어제 질문" in p and "설계 정리" in p and "앞선 맥락" not in p for _, p in fold), [p[:200] for _, p in fold])

    calls.clear()
    e = run(rng="3d", sid=B, fresh=True)
    check("한 세션만 처음부터", e["analyzed"] == 1)

    lv = [x for x in digest.view("today")["items"] if x["sid"] == A][0]
    check("Bridge 세션은 실시간 표시가 있음", lv["live"] is not None and lv["bridge"])

    digest.qwen_ok = lambda: False
    try:
        digest._Engine("qwen")
        check("Qwen만 고르고 Qwen 꺼짐 → QwenDown", False)
    except digest.QwenDown:
        check("Qwen만 고르고 Qwen 꺼짐 → QwenDown", True)
    eng = digest._Engine("auto")
    check("자동에서 Qwen 꺼짐 → Claude로", eng.qwen_down and "Claude" in eng.note)

    # ---- Claude: API 먼저, 안 되면 구독(claude -p)
    import http.server
    import threading as _th
    seen = []
    reply = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(({k.lower(): v for k, v in self.headers.items()}, body))
            code, out = reply["v"]
            raw = json.dumps(out).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    _th.Thread(target=srv.serve_forever, daemon=True).start()
    keyf = os.path.join(tmp, "api.key")
    with open(keyf, "w") as f:
        f.write("test-key\n")
    digest.API_URL = "http://127.0.0.1:%d/v1/messages" % srv.server_address[1]
    digest.API_KEY_FILE = keyf
    cli_calls = []
    digest._ask_cli = lambda system, prompt, acc: (cli_calls.append(1), acc.update(calls=acc["calls"] + 1), {"topic": "구독"})[2]
    digest._Engine.ask = orig_ask
    fold_ok = {"topic": "API", "goal": "", "status": "doing", "now": "", "done_new": [], "decisions": [], "next": [], "issues": []}

    reply["v"] = (200, {"model": "claude-opus-5-5", "stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps(fold_ok)}],
                        "usage": {"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}})
    eng = digest._Engine("claude")
    data, used = eng.ask(digest.SYSTEM_FOLD, "대화")
    hd, bd = seen[-1]
    check("API 성공 → claude-api", used == "claude-api" and data["topic"] == "API" and not cli_calls)
    check("API 키 파일 → x-api-key 머리글", hd.get("x-api-key") == "test-key" and "authorization" not in hd)
    check("구조화 출력 스키마(상태 enum)", bd["output_config"]["format"]["schema"]["properties"]["status"]["enum"] == list(digest.STATUS)
          and bd["system"][0].get("cache_control") and bd["fallbacks"] == "default")
    check("API 비용 계산", abs(eng.acc["cost"] - (1000 * 4 + 200 * 20) / 1e6) < 1e-9 and eng.acc["calls"] == 1, eng.acc)
    data, used = eng.ask(digest.SYSTEM_OVERALL, "세션들")
    check("전체 정리는 전체 정리 스키마", "priorities" in seen[-1][1]["output_config"]["format"]["schema"]["properties"])

    reply["v"] = (529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}})
    eng = digest._Engine("claude")
    data, used = eng.ask(digest.SYSTEM_FOLD, "대화")
    check("과부하 → 구독으로, 다음 실행은 다시 API", used == "claude" and cli_calls and "일시" in eng.api_note and digest.api_ready()[0], eng.api_note)
    n = len(seen)
    eng.ask(digest.SYSTEM_FOLD, "대화")
    check("한 번 실패하면 그 실행의 나머지는 바로 구독", len(seen) == n)

    reply["v"] = (200, {"model": "claude-opus-5-5", "stop_reason": "refusal", "stop_details": {"category": "cyber"}, "content": [], "usage": {}})
    data, used = digest._Engine("claude").ask(digest.SYSTEM_FOLD, "대화")
    check("거절(refusal) → 구독으로", used == "claude")

    reply["v"] = (400, {"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low to access the Anthropic API."}})
    eng = digest._Engine("claude")
    data, used = eng.ask(digest.SYSTEM_FOLD, "대화")
    check("크레딧 부족 → 구독으로", used == "claude" and "크레딧" in eng.api_note, eng.api_note)
    n = len(seen)
    eng2 = digest._Engine("claude")
    data, used = eng2.ask(digest.SYSTEM_FOLD, "대화")
    check("크레딧 부족은 기억 → 다음 실행도 API를 부르지 않음", len(seen) == n and used == "claude" and "크레딧" in eng2.api_note and eng2.now == "claude")
    srv.shutdown()
finally:
    print("\n%d/%d 통과" % (ok, ok + fail))
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
