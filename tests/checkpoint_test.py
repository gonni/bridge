"""되돌릴 지점(server/checkpoint.py) 시험 — 임시 폴더의 진짜 git 으로 저장·되돌리기를 본다. Claude·네트워크를 부르지 않는다.

확인: git 저장소면 지금 브랜치에 커밋(새 파일 포함) · 비밀·안쪽 저장소는 뺌 · 바뀐 것이 없으면 새 커밋 없음 · 병합 도중이면 브랜치를 안 건드림 ·
git 아닌 폴더는 .git 없이 별도 저장소 · 되돌리면 고친·지운·새로 생긴 파일이 그때로 · 브랜치 기록은 그대로 · 보관하지 못한 파일은 안 건드림 ·
되돌리기 취소 · 대화는 그 답까지만 보이고 이어 쓰면 풀림 · 압축 전 지점은 새 세션 · 첫 메시지 알림.
    /opt/homebrew/bin/python3.13 tests/checkpoint_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid

tmp = os.path.realpath(tempfile.mkdtemp(prefix="bridge-cp-", dir="/var/tmp"))
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import checkpoint as cp, config, runner, store, transcript  # noqa: E402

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


def sh(d, *a):
    return subprocess.run(["git", "-c", "user.name=u", "-c", "user.email=u@x", *a], cwd=d, capture_output=True, text=True, env=runner._ENV).stdout.strip()


def put(d, p, t):
    os.makedirs(os.path.dirname(os.path.join(d, p)), exist_ok=True)
    with open(os.path.join(d, p), "w") as f:
        f.write(t)


def get(d, p):
    try:
        with open(os.path.join(d, p)) as f:
            return f.read()
    except OSError:
        return None


def line(sid, typ, parent, content, **kw):
    u = str(uuid.uuid4())
    o = {"type": typ, "uuid": u, "parentUuid": parent, "sessionId": sid, "timestamp": "2026-12-26T01:00:00Z", **kw}
    if content is not None:
        o["message"] = {"role": typ, "content": content, "id": "m" + u[:6]}
    return u, o


def session(cwd, title):
    sid = str(uuid.uuid4())
    p = store.add_project(title, cwd)
    store.add_session(sid, p["id"], "claude", cwd=cwd, title=title, imported=True)
    path = os.path.join(config.CLAUDE_PROJECTS, transcript.encode_cwd(cwd), sid + ".jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def say(typ, parent, content, **kw):
        u, o = line(sid, typ, parent, content, **kw)
        with open(path, "a") as f:
            f.write(json.dumps(o, separators=(",", ":")) + "\n")
        return u
    return sid, say, path


print("— git 저장소")
g = os.path.join(tmp, "repo")
os.makedirs(g)
sh(g, "init", "-q", "-b", "main")
put(g, "a.txt", "a1")
put(g, "del.txt", "d1")
put(g, ".gitignore", "ignored.txt\n")
sh(g, "add", "-A")
sh(g, "commit", "-q", "-m", "first")
S, say, path = session(g, "시험 세션")
u1 = say("user", None, "일해 줘")
a1 = say("assistant", u1, [{"type": "text", "text": "A와 B 중 무엇으로 할까요?"}])

put(g, "a.txt", "a2")
put(g, "sub/new.txt", "n1")
put(g, "한글 이름.md", "k1")
put(g, ".env", "SECRET=1")
put(g, "ignored.txt", "i")
os.makedirs(os.path.join(g, "inner"))
sh(os.path.join(g, "inner"), "init", "-q")
put(g, "inner/x.txt", "x")
x = cp.create(S, "auto", picks=[{"q": "A·B?", "labels": ["A"], "answer": "", "why": "", "sure": "mid"}])
names = sh(g, "-c", "core.quotepath=off", "show", "--name-only", "--format=", "HEAD").splitlines()
check("지금 브랜치에 커밋", x["code"]["made"] and sh(g, "rev-parse", "HEAD") == x["code"]["commit"] and x["code"]["branch"] == "main")
check("고친 것 + 새 파일이 들어감(한글 이름 포함)", sorted(names) == sorted(["a.txt", "sub/new.txt", "한글 이름.md"]) and x["code"]["files"] == 3, names)
check("비밀 파일·안쪽 저장소는 빼고 알림", {i["p"] for i in x["code"]["skipped"]} == {".env", "inner/"}, x["code"]["skipped"])
check("커밋 글에 세션·지점", "Bridge-Session: " + S in sh(g, "log", "-1", "--format=%B"))
check("대화 지점 = 마지막 답", x["at"] == a1)
y = cp.create(S, "manual")
check("바뀐 것이 없으면 새 커밋 없음", not y["code"]["made"] and y["code"]["commit"] == x["code"]["commit"])

u2 = say("user", a1, "결정했습니다. A")
a2 = say("assistant", u2, [{"type": "text", "text": "A로 고쳤습니다"}])
put(g, "a.txt", "a3")
os.remove(os.path.join(g, "del.txt"))
put(g, "sub/deep/later.txt", "L")
sh(g, "add", "-A", "a.txt")
sh(g, "commit", "-q", "-m", "later work")
head = sh(g, "rev-parse", "HEAD")
pv = cp.preview(S, x["id"])
check("미리 보기: 바뀔 파일 셋·그 뒤 커밋 하나", {(f["p"], f["do"]) for f in pv["files"]} == {("a.txt", "edit"), ("del.txt", "back"), ("sub/deep/later.txt", "gone")}
      and len(pv["commits"]) == 1 and pv["chat"] == "here", pv)
res = cp.rewind(S, x["id"], "both")
check("코드: 고친 것·지운 것이 돌아오고 새 파일은 없어짐", get(g, "a.txt") == "a2" and get(g, "del.txt") == "d1" and get(g, "sub/deep/later.txt") is None
      and not os.path.exists(os.path.join(g, "sub/deep")) and get(g, "sub/new.txt") == "n1", res)
check("브랜치 기록은 그대로", sh(g, "rev-parse", "HEAD") == head)
check("비밀·무시 파일은 그대로", get(g, ".env") == "SECRET=1" and get(g, "ignored.txt") == "i" and get(g, "inner/x.txt") == "x")
h = transcript.history(S, g)["messages"]
check("대화: 그 답까지만 보임", [m["uuid"] for m in h] == [u1, a1], h)
check("CLI 인자", transcript.rewind_args(S, g) == ["--resume-session-at", a1])
tg = cp.tag(S)
check("첫 메시지 알림은 한 번만", "함께 되돌렸습니다" in tg and cp.tag(S) == "")
u3 = say("user", a1, "B로 해 주세요")
check("이어 쓰면 새 갈래가 보임", [m["uuid"] for m in transcript.history(S, g)["messages"]] == [u1, a1, u3] and transcript.rewind_args(S, g) == [])

print("— 되돌리기 취소")
put(g, "a.txt", "a2-B")
undo = cp.find(S, res["undo"])
check("되돌리기 직전 지점이 남음", undo["kind"] == "undo" and undo["at"] == a2)
cp.rewind(S, res["undo"], "both")
check("되돌리기 전 코드·대화로", get(g, "a.txt") == "a3" and get(g, "sub/deep/later.txt") == "L" and get(g, "del.txt") is None
      and [m["uuid"] for m in transcript.history(S, g)["messages"]] == [u1, a1, u2, a2])

print("— 덮어쓰면 잃는 파일")
put(g, "conf.key.example", "e")
put(g, "big.txt", "small")
z = cp.create(S, "manual")
sh(g, "rm", "-q", "--cached", "big.txt")
cp.BIG = 10
put(g, "big.txt", "이제는 커서 보관하지 못하는 파일")
r2 = cp.rewind(S, z["id"], "code")
check("보관하지 못한 파일은 건드리지 않고 알림", get(g, "big.txt").startswith("이제는") and r2["code"]["kept"] == ["big.txt"], r2)
check("코드만 되돌리면 대화는 그대로", "작업 폴더의 파일을" in cp.tag(S))
cp.BIG = 50 * 1024 * 1024

print("— 병합 도중")
sh(g, "add", "-A", "a.txt", "del.txt", "sub")
sh(g, "commit", "-q", "-m", "w")
sh(g, "checkout", "-q", "-b", "side", "HEAD~1")
put(g, "a.txt", "side")
sh(g, "commit", "-q", "-am", "side")
sh(g, "merge", "main")
put(g, "a.txt", "conflict")
sh(g, "merge", "main")
if not os.path.exists(os.path.join(g, ".git/MERGE_HEAD")):
    with open(os.path.join(g, ".git/MERGE_HEAD"), "w") as f:
        f.write(sh(g, "rev-parse", "main") + "\n")
b4 = sh(g, "rev-parse", "HEAD")
m = cp.create(S, "manual")
check("브랜치를 건드리지 않고 보관용 커밋만", m["code"]["aside"] and sh(g, "rev-parse", "HEAD") == b4 and os.path.exists(os.path.join(g, ".git/MERGE_HEAD")))
check("보관용 커밋을 ref 로 붙잡음", sh(g, "rev-parse", "refs/bridge/cp/" + m["id"]) == m["code"]["commit"])

print("— git 아닌 폴더")
n = os.path.join(tmp, "plain")
put(n, "main.py", "v1")
put(n, "img.png", "PNG")
put(n, "node_modules/x.js", "x")
N, nsay, _ = session(n, "맨 폴더")
b1 = nsay("user", None, "하자")
c1 = nsay("assistant", b1, [{"type": "tool_use", "id": "toolu_1", "name": "AskUserQuestion", "input": {"questions": []}}])
q = cp.create(N, "auto", tool="toolu_1", ask={"questions": [{"question": "?"}]})
check("폴더에 .git 을 만들지 않음", not os.path.exists(os.path.join(n, ".git")) and q["code"]["shadow"] and q["code"]["files"] == 1, q["code"])
nsay("user", c1, [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}])
put(n, "main.py", "v2")
put(n, "more.py", "m")
put(n, "img.png", "PNG2")
cp.rewind(N, q["id"], "both")
check("글 파일은 돌아오고 그림은 그대로", get(n, "main.py") == "v1" and get(n, "more.py") is None and get(n, "img.png") == "PNG2")
check("카드 지점: 질문을 다시 띄울 자료가 남음", (store.session(N).get("rewind_ask") or {}).get("input") and transcript.history(N, n)["messages"][-1]["uuid"] == c1)
check("페르소나가 배우지 않을 카드", cp.picked_tools(N) == {"toolu_1"})

print("— 압축 전 지점")
C, csay, cpath = session(n, "압축된 대화")
d1 = csay("user", None, "시작")
d2 = csay("assistant", d1, [{"type": "text", "text": "무엇으로 할까요?"}])
k = cp.create(C, "auto")
d3 = csay("system", None, None, subtype="compact_boundary", logicalParentUuid=d2)
d4 = csay("user", d3, "요약", isCompactSummary=True)
d5 = csay("assistant", d4, [{"type": "text", "text": "계속"}])
check("압축 뒤면 새 세션으로", cp.chat_way(C, k) == "new" and cp.chat_way(C, cp.create(C, "manual")) == "here")
r3 = cp.rewind(C, k["id"], "chat")
check("새 세션 = 그 답까지", r3["sid"] != C and [m["role"] for m in transcript.history(r3["sid"], n)["messages"]] == ["user", "assistant"]
      and [m["uuid"] for m in transcript.history(C, n)["messages"]][-1] == d5, r3)
with open(transcript.find(r3["sid"], n)) as f:
    check("새 세션 기록의 세션 id", all(json.loads(x)["sessionId"] == r3["sid"] for x in f))

print("— 거절")
O, _, _ = session(g, "다른 세션")
runner.RUNS[O] = type("R", (), {"state": "busy", "turn_active": True, "pending": {}, "alive": lambda s: True})()
try:
    cp.rewind(S, x["id"], "code")
    check("같은 폴더에서 다른 세션이 작업 중이면 거절", False)
except cp.Fail as e:
    check("같은 폴더에서 다른 세션이 작업 중이면 거절", "다른 세션" in str(e))
runner.RUNS.pop(O)
try:
    cp.repo_of(tmp)
    check("홈 폴더째는 저장하지 않음", False)
except cp.Fail:
    check("홈 폴더째는 저장하지 않음", True)

print("\n%d 통과 · %d 실패" % (ok, fail))
sys.exit(1 if fail else 0)
