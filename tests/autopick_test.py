"""페르소나 자동 선택(server/autopick.py) 시험 — 가짜 실행·가짜 예측으로 본다. Claude·로컬 모델을 부르지 않는다.

확인: 예약의 pick → 보낼 때 켜짐 · 질문 카드에 답(먼저 커밋) · 글로 물은 턴에 답 메시지 · 정할 것 없음/덤 질문이면 보내지 않음 ·
되돌릴 수 없는 선택은 남겨 둠(설정으로 허용) · 저장 못 하면 고르지 않음 · 도구 권한은 안 건드림 · 계획 카드 · 모델이 꺼지면 다시 ·
횟수 한도 · 사용자가 끼어들면 그만둠 · 다시 한도면 다음 예약도 pick · 이미 떠 있는 카드 이어받기 · 푸시 거르기.
    /opt/homebrew/bin/python3.13 tests/autopick_test.py
"""
import os
import subprocess
import sys
import tempfile
import time

tmp = os.path.realpath(tempfile.mkdtemp(prefix="bridge-ap-", dir="/var/tmp"))
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import autopick as ap, checkpoint, config, decide, runner, sched, store, sumup, transcript  # noqa: E402

config.ensure_dirs()
runner._ENV = {"HOME": tmp, "PATH": os.environ["PATH"]}
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


class FakeRun:
    def __init__(self, sid):
        self.sid, self.state, self.turn_active, self.unechoed, self.pending, self.said, self.mode = sid, "idle", False, 0, {}, [], None

    def alive(self):
        return True

    def respond(self, rid, behavior, updated_input=None, message="", **kw):
        self.pending.pop(rid)
        self.state = "busy"
        self.said.append((behavior, updated_input, message))

    def set_mode(self, m):
        self.mode = m

    def summary(self):
        return {"state": self.state, "pending": len(self.pending)}


SENT, NOTES = [], []


def deliver(sid, text):
    SENT.append((sid, text))
    runner.RUNS[sid].state = "busy"


ap.DELIVER = sched.DELIVER = deliver
ap.NOTIFY = lambda t, b, s: NOTES.append((s, b))
sched.STAGGER = 0
transcript.tip = lambda sid, cwd=None, tool=None: "uuid-" + (tool or "last")
decide.persona_brief = lambda: ("페르소나", "k")
decide.last_turn = lambda sid, cwd=None: ("요청", "답", None)
PRED = {}
QS = []
CALLS = []


def predict(ask, said, qs, brief, auto=False):
    CALLS.append(qs)
    if isinstance(PRED.get("err"), Exception):
        raise PRED["err"]
    d = dict(pick=[1], answer="", why="w", sure="mid", need=True, risk=False, risk_why="")
    return {"questions": [dict(d, **PRED) for _ in qs]}


decide.predict = predict
decide.make = lambda sid, cwd=None, fresh=False: {"questions": QS}


def setp(**kw):
    PRED.clear()
    PRED.update(kw)


def card(kind="question", rid="r1"):
    inp = {"plan": "계획"} if kind == "plan" else {"questions": [{"question": "색?", "options": [{"label": "빨강 (추천)"}, {"label": "파랑"}]}]}
    return {"rid": rid, "kind": kind, "tool": {"question": "AskUserQuestion", "plan": "ExitPlanMode"}.get(kind, "Bash"), "input": inp, "tool_use_id": "t-" + rid}


def new(title, mode="bypassPermissions", backend="claude", git=True):
    d = os.path.join(tmp, title)
    os.makedirs(d)
    if git:
        subprocess.run(["git", "init", "-q", d], env=runner._ENV)
    with open(os.path.join(d, "a.txt"), "w") as f:
        f.write("1")
    p = store.add_project(title, d)
    sid = "00000000-0000-4000-8000-%012d" % len(store.sessions())
    store.add_session(sid, p["id"], backend, cwd=d, title=title, mode=mode)
    runner.RUNS[sid] = FakeRun(sid)
    return sid, runner.RUNS[sid], d


def run(sid):
    """한 번 둘러보고 일이 끝날 때까지"""
    store.update_session(sid, autopick=dict(store.session(sid)["autopick"], next=0))
    ap.tick()
    t0 = time.time()
    while sid in ap._busy and time.time() - t0 < 10:
        time.sleep(0.02)


def ended(sid, how="ok"):
    s = store.session(sid)
    store.update_session(sid, turns=(s.get("turns") or 0) + 1, turn_end=how)
    runner.RUNS[sid].state = "idle"


print("— 예약 → 켜짐 → 질문 카드")
A, ra, da = new("A")
x = sched.add(A, "", "at", time.time())
check("설정이 꺼져 있으면 예약도 꺼짐", x["pick"] is False)
sched.cancel(x["id"])
store.update_settings(auto_pick=True)
check("설정 켜면 새 예약에 따라옴 · 고칠 수 있음", sched.add(A, "", "at", time.time())["pick"] and sched.update(sched.pending_for(A)[0]["id"], pick=False)["pick"] is False)
sched.update(sched.pending_for(A)[0]["id"], pick=True)
sched.tick()
check("보낼 때 켜짐", SENT and ap.state(A) and ap.state(A)["n"] == 0)
ra.pending["r1"] = card()
setp()
check("곧 답할 카드는 푸시하지 않음", ap.quiet({"t": "sess", "why": "ask", "sid": A}))
run(A)
cps = checkpoint.items(A)
check("카드에 페르소나가 고른 답", ra.said and ra.said[0][0] == "allow" and ra.said[0][1]["answers"] == {"색?": "파랑"}, ra.said)
check("고르기 전 커밋 + 카드 지점", len(cps) == 1 and cps[0]["code"]["made"] and cps[0]["at"] == "uuid-t-r1" and cps[0]["picks"][0]["labels"] == ["파랑"], cps)
check("횟수를 셈", ap.state(A)["n"] == 1)

print("— 글로 물은 턴")
QS[:] = [{"q": "이름은?", "options": [{"label": "가"}, {"label": "나"}], "recommend": 0, "multi": False}]
SENT.clear()
ended(A)
check("턴 끝 알림은 거름", ap.quiet({"t": "sess", "why": "done", "sid": A}) and not ap.quiet({"t": "sess", "why": "error", "sid": A}))
run(A)
check("답을 메시지로 보냄", len(SENT) == 1 and "이름은?" in SENT[0][1] and "→ 나" in SENT[0][1] and SENT[0][1].startswith("<bridge-autopick cp="), SENT)
check("커밋 번호와 「사용자가 고른 것이 아님」을 모델에 알림", checkpoint.items(A)[-1]["code"]["commit"][:9] in SENT[0][1] and "대신 고른" in SENT[0][1])
check("사람이 쓴 글로 세지 않음(페르소나·업무 지도)", sumup.clean_user(SENT[0][1]) is None)
run(A)
check("같은 턴에 두 번 보내지 않음", len(SENT) == 1)
SENT.clear()
ended(A)
setp(need=False)
run(A)
check("덤 질문뿐이면 보내지 않고 끝났다고 알림", not SENT and ap.state(A) and NOTES[-1][0] == A and "끝났습니다" in NOTES[-1][1], NOTES)
QS[:] = []
ended(A)
n = len(CALLS)
run(A)
check("정할 것이 없으면 예측도 안 함", not SENT and len(CALLS) == n)

print("— 남겨 두는 것")
B, rb, _ = new("B")
ap.arm(B)
rb.pending["r1"] = card()
setp(risk=True, risk_why="운영 서버 배포")
run(B)
check("되돌릴 수 없는 선택은 카드 그대로 + 알림", "r1" in rb.pending and not checkpoint.items(B) and "운영 서버 배포" in NOTES[-1][1] and ap.state(B)["held"] == ["r1"])
check("남겨 둔 카드는 푸시함", not ap.quiet({"t": "sess", "why": "ask", "sid": B}))
n = len(CALLS)
run(B)
check("남겨 둔 카드를 다시 묻지 않음", len(CALLS) == n)
store.update_settings(auto_pick_risky=True)
rb.pending["r2"] = card(rid="r2")
run(B)
check("설정으로 허용하면 고름", "r2" not in rb.pending)
store.update_settings(auto_pick_risky=False)
rb.pending.clear()
rb.pending["b"] = card("tool", "b")
rb.state = "busy"
run(B)
check("도구 권한 요청은 건드리지 않음", "b" in rb.pending and not ap.quiet({"t": "sess", "why": "ask", "sid": B}))

C, rc, dc = new("C")
ap.arm(C)
rc.pending["r1"] = card()
setp()
real = checkpoint.commit
checkpoint.commit = lambda *a: (_ for _ in ()).throw(checkpoint.Fail("git add 실패"))
run(C)
checkpoint.commit = real
check("커밋하지 못하면 고르지 않음", "r1" in rc.pending and "저장하지 못해" in NOTES[-1][1], NOTES[-1])

print("— 고르지 못함 · 모델 꺼짐 · 횟수")
D, rd, _ = new("D")
ap.arm(D)
rd.pending["r1"] = card()
setp(pick=[])
run(D)
check("페르소나가 못 고르면 추천안", rd.said[0][1]["answers"] == {"색?": "빨강 (추천)"}, rd.said)
rd.pending["r2"] = card(rid="r2")
setp(err=decide.QwenOff("꺼짐"))
run(D)
s = ap.state(D)
check("모델이 꺼져 있으면 카드를 두고 다시", "r2" in rd.pending and s["tries"] == 1 and s["next"] > time.time() + 20)
real_av = ap.llmroute.available
ap.llmroute.available = lambda *a: (False, "꺼짐", True)
store.update_session(D, autopick=dict(ap.state(D), down=True, next=time.time() + 500))
setp()
ap.tick()
time.sleep(0.3)
check("꺼져 있는 동안은 기다림", "r2" in rd.pending)
ap.llmroute.available = lambda *a: (True, "", False)
ap.tick()
time.sleep(0.6)
ap.llmroute.available = real_av
check("켜지면 정한 때가 안 됐어도 바로 이어서", "r2" not in rd.pending and ap.state(D)["tries"] == 0, ap.state(D))
off = decide.QwenOff("쓰지 않음")
off.__context__ = config.HelperOff("쓰지 않음")
rd.pending["r3"] = card(rid="r3")
setp(err=off)
run(D)
check("설정으로 꺼 둔 모델이면 끔", not ap.state(D) and "r3" in rd.pending)
ap.arm(D)
store.update_session(D, autopick=dict(store.session(D)["autopick"], n=ap.MAX))
setp()
run(D)
check("횟수를 넘으면 직접", "r3" in rd.pending and "10번까지만" in NOTES[-1][1])

print("— 계획 카드")
E1, re1, _ = new("E1")
ap.arm(E1)
re1.pending["p"] = card("plan", "p")
setp(pick=[0])
run(E1)
check("모델이 스스로 세운 계획은 승인, 권한 방식은 세션 것", re1.said[0][0] == "allow" and re1.mode == "bypassPermissions")
re1.pending["p2"] = card("plan", "p2")
setp(pick=[1], answer="시험부터")
run(E1)
check("더 다듬기를 고르면 고칠 점을 알림", re1.said[1][0] == "deny" and re1.said[1][2] == "시험부터")
E2, re2, _ = new("E2", mode="plan")
ap.arm(E2)
re2.pending["p"] = card("plan", "p")
run(E2)
check("「계획」 방식 세션은 직접 승인", "p" in re2.pending)

print("— 사용자가 끼어듦 · 다시 한도")
F, rf, _ = new("F")
ap.arm(F)
rf.pending["r1"] = card()


def meddle(*a, **k):
    ap.disarm(F, "직접")
    return {"questions": [dict(pick=[1], answer="", why="", sure="mid", need=True, risk=False, risk_why="")]}


decide.predict = meddle
run(F)
decide.predict = predict
check("고르는 사이 끄면 그만둠", "r1" in rf.pending and not checkpoint.items(F))
G, rg, _ = new("G")
store.update_settings(auto_pick=False)
ap.arm(G)
sched.on_limit(G, {"status": "rejected", "resetsAt": time.time() + 600}, "hit your limit")
check("자동 선택으로 돌다 다시 한도면 다음 예약도 켜짐", sched.pending_for(G)[0]["pick"] and sched.pending_for(G)[0]["auto"])
ended(G, "limit")
run(G)
check("한도로 끝난 턴에는 답하지 않음", ap.state(G) and ap.state(G)["turn"] == 1)
ended(G, "error")
run(G)
check("오류로 끝나면 끔", not ap.state(G))

print("— 이미 떠 있는 카드 · Codex")
H, rh, _ = new("H")
rh.pending["r1"] = card()
rh.state = "busy"
SENT.clear()
x = sched.add(H, "", "at", time.time(), pick=True)
sched.tick()
check("기다리던 카드를 이어받고 「이어서 진행」은 보내지 않음", ap.state(H) and not SENT and sched.find(x["id"])["state"] == "sent")
setp()
run(H)
check("그 카드에 답함", rh.said and not rh.pending)
K, _, _ = new("K", backend="codex")
check("Codex 세션에는 켜지지 않음", sched.add(K, "x", "at", time.time() + 60, pick=True)["pick"] is False and not ap.arm(K))

print("\n%d 통과 · %d 실패" % (ok, fail))
sys.exit(1 if fail else 0)
