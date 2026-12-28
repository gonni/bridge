"""기획서 찾기 · 페르소나 검토 시험 — 모델 없이(가짜 답), 임시 자료·임시 프로젝트로. 몇 초 안에 끝난다.

  /opt/homebrew/bin/python3.13 tests/planreview_test.py

확인: HTML 기획서 찾기·분류·사본 묶기·남의 프로젝트 제외 · 만든 대화 찾기 · 글 뽑기 · 인용이 본문에 있는지 확인 ·
      대조에서 틀린 의견 빼기 · 대조가 실패해도 의견은 남김 · 깨진 답 다시 묻기 · 내 페르소나는 로컬 모델만 · 프로젝트 밖 거절 ·
      기획서가 바뀌면 표시 · 지우기 · 직접 만든 검토자 다듬기 · 미리 보기에 글자리 찾기 끼우기
"""
import json
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = os.path.realpath(tempfile.mkdtemp(prefix="bridge-plan-"))
os.environ["BRIDGE_DATA"] = os.path.join(TMP, "data")
os.environ["TASKBOARD_STATE"] = os.path.join(TMP, "data", "tasks")
from server import config  # noqa: E402
config.CLAUDE_PROJECTS = os.path.join(TMP, "claude")
from server import decide, llmroute, plandocs, planreview, preview, store, tasksync, transcript  # noqa: E402
assert planreview.DIR.startswith(TMP), planreview.DIR
config.ensure_dirs()

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:600] if not cond else ""), flush=True)


# ---------------------------------------------------------------- 임시 프로젝트
ROOT = os.path.join(TMP, "work")
BODY = """<h1>산책 모임 앱 기획서</h1><h2>1. 대상 사용자</h2><p>동네에서 <b>혼자 걷는</b> 50대가 첫 사용자입니다. 걷는 길을 고르기 어려워합니다.</p>
<h2>2. 요금</h2><table><tr><th>이름</th><th>값</th></tr><tr><td>한 달</td><td>4,900원</td></tr></table>
<p>첫 7일은 무료이고, 끝나기 하루 전에 알림을 보냅니다.</p><h2>3. 아직 정하지 않은 것</h2><ul><li>비 오는 날의 대체 길</li><li>모임 최소 인원</li></ul>
<p>""" + "길 정보는 공공 자료에서 가져오고 한 달에 한 번 새로 고칩니다. " * 6 + "</p>"


def put(rel, text, age=0, root=ROOT):
    f = os.path.join(root, rel)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.utime(f, (time.time() - age, time.time() - age))
    return f


def page(title, body=BODY, head=""):
    return "<!doctype html><html><head><meta charset='utf-8'><title>%s</title>%s</head><body>%s</body></html>" % (title, head, body)


plan = put("docs/walk-plan.html", page("산책 모임 앱 기획서", head="<style>p{color:red}</style><script>var 비밀='스크립트 글'</script>"), 100)
put("out/walk-plan.html", page("산책 모임 앱 기획서"), 50)                   # 사본
put("docs/review-0101.html", page("첫 시험 결과 보고"), 10)
put("index.html", page("산책", "<div id=app></div>"), 5)
put("node_modules/x/plan.html", page("남의 기획서"))
put("other/docs/other-plan.html", page("다른 프로젝트 기획서"))
outside = put("secret-plan.html", page("밖의 기획서"), root=TMP)

store.load()
P = store.add_project("산책", ROOT)
store.add_project("다른 것", os.path.join(ROOT, "other"))

docs = plandocs.find(P)
by = {d["rel"]: d for d in docs}
check("기획서·보고·그 밖으로 나눔", by.get("docs/walk-plan.html", {}).get("kind") == "plan" and by.get("docs/review-0101.html", {}).get("kind") == "doc" and by.get("index.html", {}).get("kind") == "page", docs)
check("제목이 같은 사본은 하나로(문서 폴더 것을 앞에)", by["docs/walk-plan.html"]["copies"] == ["out/walk-plan.html"] and "out/walk-plan.html" not in by, docs)
check("꾸러미 폴더·다른 프로젝트 폴더는 빼기", not any("node_modules" in r or r.startswith("other/") for r in by), list(by))
store.update_project(P["id"], plan_docs=["index.html"])
P = store.project(P["id"])
check("지정한 것은 기획서로 맨 위에", plandocs.find(P)[0]["rel"] == "index.html" and plandocs.find(P)[0]["kind"] == "plan", plandocs.find(P)[0])

for bad in ("../secret-plan.html", outside, "docs/../../secret-plan.html", "docs/none.html", "docs", ""):
    try:
        plandocs.resolve(P, bad)
        check("프로젝트 밖·없는 파일 거절: %r" % bad, False)
    except plandocs.NotPlan:
        check("프로젝트 밖·없는 파일 거절: %r" % bad, True)
os.symlink(outside, os.path.join(ROOT, "docs", "link-plan.html"))
try:
    plandocs.resolve(P, "docs/link-plan.html")
    check("밖을 가리키는 바로 가기 거절", False)
except plandocs.NotPlan:
    check("밖을 가리키는 바로 가기 거절", True)
os.remove(os.path.join(ROOT, "docs", "link-plan.html"))

text, sha = plandocs.text(plan)
check("글 뽑기: 제목·표·목록은 남고 스크립트·꾸밈은 빠짐", all(x in text for x in ("대상 사용자", "4,900원", "비 오는 날의 대체 길", "혼자 걷는")) and "스크립트 글" not in text and "color:red" not in text, text[:400])
check("제목의 번호는 띄어 씀", "## 1 질문과 답" in plandocs.extract("<body><h2><span>1</span>질문과 답</h2><p><b>1</b>만 명</p></body>") and "1만 명" in plandocs.extract("<body><p><b>1</b>만 명</p></body>"))
hay = plandocs.bare(text)
check("인용: 태그·빈칸이 달라도 같은 글로 봄", plandocs.anchor("동네에서 혼자  걷는 50대가 첫 사용자", hay) != "" and plandocs.anchor("이 문장은 기획서에 없습니다 정말로", hay) == "")

# ---------------------------------------------------------------- 만든 대화
sid = "11111111-2222-4333-8444-555555555555"
d = os.path.join(config.CLAUDE_PROJECTS, "x")
os.makedirs(d)
with open(os.path.join(d, sid + ".jsonl"), "w", encoding="utf-8") as f:
    f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-01T00:00:00.000Z", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": plan, "content": "<h1>"}}]}}) + "\n")
_find = transcript.find
transcript.find = lambda s, cwd=None: os.path.join(d, sid + ".jsonl") if s == sid else _find(s, cwd)
_sessions = store.sessions
store.sessions = lambda *a, **k: [{"id": sid, "project": P["id"], "title": "산책 앱 기획", "cwd": ROOT}]
org = plandocs.origins(P, plandocs.find(P))
check("기획서를 만든 대화를 찾음", org.get("docs/walk-plan.html", {}).get("sid") == sid, org)
store.sessions = _sessions

# ---------------------------------------------------------------- 검토(가짜 모델)
calls, events, answers = [], [], {}
planreview.PUBLISH = events.append
llmroute.resolve = lambda feature, local_only=False: {"kind": "llm", "model": "가짜", "url": "", "label": "가짜", "effort": ""}
llmroute.name = lambda *a, **k: "가짜"
ITEMS = [
    {"kind": "issue", "sev": "low", "where": "2. 요금", "quote": "첫 7일은 무료이고, 끝나기 하루 전에 알림을 보냅니다.", "say": "알림 시각이 없다.", "fix": "오전 10시로 정한다."},
    {"kind": "missing", "sev": "high", "where": "1. 대상 사용자", "quote": "본문에 전혀 없는 지어낸 인용입니다 정말", "say": "첫 화면이 없다.", "fix": "첫 화면을 적는다."},
    {"kind": "missing", "sev": "high", "where": "2. 요금", "quote": "한 달", "say": "가격이 없다.", "fix": "가격을 적는다."},
    {"kind": "이상한값", "sev": "?", "where": "", "quote": "", "say": "모임 규칙을 정해야 한다.", "fix": ""},
    {"say": ""}, "글"]


def fake(system, user, temperature=0.3, max_tokens=6000, feature="tasks", local_only=False):
    calls.append({"check": system.startswith(planreview.SYSTEM_CHECK[:30]), "user": user, "system": system, "feature": feature, "local": local_only})
    kind = "check" if calls[-1]["check"] else "review"
    a = answers.get(kind)
    a = a.pop(0) if isinstance(a, list) else a
    if isinstance(a, Exception):
        raise a
    return (a if isinstance(a, str) else json.dumps(a, ensure_ascii=False)), {"prompt_tokens": 10, "completion_tokens": 5}


tasksync.call_llm = fake
REL = "docs/walk-plan.html"


def run(*keys, rel=REL):
    calls.clear()
    events.clear()
    planreview.start(P["id"], rel, list(keys))
    end = time.time() + 10
    while time.time() < end and planreview.view(P["id"], rel)["running"]:
        time.sleep(0.02)
    time.sleep(0.05)
    return planreview.view(P["id"], rel)


answers = {"review": {"verdict": "fix", "summary": "값은 있으나 규칙이 비었다.", "good": ["대상이 분명하다"], "items": ITEMS},
           "check": {"checks": [{"i": 0, "result": "ok"}, {"i": 1, "result": "wrong", "why": "2장에 4,900원이라고 적혀 있다"}, {"i": 99, "result": "wrong"}, {"i": "x"}]}}
v = run("dev")
r = v["reviews"].get("dev") or {}
says = [x["say"] for x in r.get("items", [])]
check("의견을 중요한 순으로 저장", r.get("verdict") == "fix" and says[0] == "첫 화면이 없다." and says[-1] == "알림 시각이 없다." and len(says) == 3, r)
check("대조에서 틀린 의견은 빼고 까닭과 함께 남김", [x["say"] for x in r.get("dropped", [])] == ["가격이 없다."] and "4,900원" in r["dropped"][0]["why"], r.get("dropped"))
it = {x["say"]: x for x in r["items"]}
check("지어낸 인용은 버리고 장 제목으로 찾아감", it["첫 화면이 없다."]["quote"] == "" and it["첫 화면이 없다."]["loc"], it["첫 화면이 없다."])
check("모르는 종류·중요도는 기본값", it["모임 규칙을 정해야 한다."]["kind"] == "issue" and it["모임 규칙을 정해야 한다."]["sev"] == "mid", it)
check("기획서 글을 통째로 건넴 · 기능 이름 planrev · 역할은 로컬로 묶지 않음", all("4,900원" in c["user"] and c["feature"] == "planrev" and not c["local"] for c in calls) and len(calls) == 2, calls and calls[0]["user"][:200])
check("진행 사건: 읽는 중 → 끝", events[0]["state"] == "running" and events[-1]["state"] == "done" and events[-1]["left"] == 0 and events[-1]["path"] == plan, events)
b = [x for x in planreview.listing(P["id"])["items"] if x["rel"] == REL][0]["review"]
check("목록에 판정·중요한 의견 수", b["who"][0]["verdict"] == "fix" and b["high"] == 1 and b["n"] == 3, b)

answers = {"review": ["{깨진", {"verdict": "go", "summary": "좋다", "items": []}], "check": {}}
v = run("user")
check("깨진 답은 한 번 더 묻고, 의견이 없으면 대조하지 않음", v["reviews"]["user"]["verdict"] == "go" and len(calls) == 2 and not any(c["check"] for c in calls), v["reviews"].get("user"))
answers = {"review": {"verdict": "rethink", "summary": "다시", "items": ITEMS[:1]}, "check": ["{깨진", "{깨진"]}
v = run("biz")
check("대조가 실패해도 의견은 남기고 그렇게 표시", len(v["reviews"]["biz"]["items"]) == 1 and v["reviews"]["biz"].get("unchecked") is True, v["reviews"].get("biz"))
answers = {"review": OSError("모델이 꺼져 있습니다"), "check": {}}
v = run("dev")
check("실패하면 까닭을 보이고 지난 검토는 남음", v["errors"].get("dev") == "모델이 꺼져 있습니다" and v["reviews"].get("dev"), v["errors"])
planreview.remove(P["id"], REL, "dev")
v = planreview.view(P["id"], REL)
check("지우면 결과·오류가 함께 사라짐", "dev" not in v["reviews"] and "dev" not in v["errors"], v["errors"])

# 한자·다른 나라 글자
from server import digest  # noqa: E402
digest.kofix.fix = lambda t: {"mapping": {"合格率": "합격률"}}
hj = {"verdict": "fix", "summary": "合格率 기준이 없다", "items": [dict(ITEMS[0], say="合格率 을 정한다", quote="첫 7일은 무료이고")]}
answers = {"review": hj, "check": {}}
v = run("design")
check("한자는 다시 묻지 않고 한국어로 바꿈", v["reviews"]["design"]["summary"] == "합격률 기준이 없다" and v["reviews"]["design"]["items"][0]["say"] == "합격률 을 정한다" and len(calls) == 2, v["reviews"].get("design"))
answers = {"review": [{"verdict": "go", "summary": "đúng 방향이다", "items": []}, {"verdict": "go", "summary": "맞는 방향이다", "items": []}], "check": {}}
v = run("design")
check("한글·영어·기호(×, ÷, «»)는 다른 나라 글자로 보지 않음", planreview._stray({"summary": "아침 셋 × 밤 셋 ÷ 2 «권하는 답» Play 30% · café", "items": []}, "café") == "")
check("바꿀 수 없는 글자는 한 번 더 물음", v["reviews"]["design"]["summary"] == "맞는 방향이다" and "đúng" in calls[1]["system"], (v["reviews"].get("design"), len(calls)))
check("기획서에 있는 글자는 그대로 둠", planreview._stray({"summary": "結 화면"}, "결(結) 앱") == "" and planreview._stray({"summary": "結 화면"}, "결 앱") == "結")

# 내 페르소나 — 로컬 모델만, 분석 전이면 돌지 않음
answers = {"review": {"verdict": "fix", "summary": "근거가 약하다", "items": [dict(ITEMS[0], basis="원칙: 숫자에는 근거")]}, "check": {}}
decide.persona_brief = lambda: (None, None)
v = run("me")
check("페르소나 분석 전이면 까닭을 보임", "페르소나 분석이 아직" in v["errors"].get("me", "") and not calls, v["errors"])
decide.persona_brief = lambda: ("## 초상\n꼼꼼한 사람\n- [P36] 안전: 여유를 둔다", "f")
v = run("me", "design")
check("내 페르소나는 로컬 모델만, 함께 돈 역할은 제 모델로", {c["local"] for c in calls if "꼼꼼한 사람" in c["user"]} == {True} and any(not c["local"] for c in calls) and v["reviews"]["me"]["items"][0]["basis"].startswith("원칙"), [(c["local"], c["check"]) for c in calls])
check("원칙 번호는 모델에 보이지 않음", all("P36" not in c["user"] for c in calls) and any("- 안전: 여유를 둔다" in c["user"] for c in calls))
check("내 페르소나 자료는 다른 검토자에게 가지 않음", all("꼼꼼한 사람" not in c["user"] + c["system"] for c in calls if not c["local"]))

# 기획서가 바뀌면
check("바뀌기 전에는 최신", not v["reviews"]["me"]["stale"])
with open(plan, "a", encoding="utf-8") as f:
    f.write("<p>새로 넣은 문단입니다.</p>")
v = planreview.view(P["id"], REL)
check("기획서 글이 바뀌면 표시", v["reviews"]["me"]["stale"])

for keys, rel, code in (([], REL, 400), (["없음"], REL, 400), (["dev"], "index.html", 400), (["dev"], "../secret-plan.html", 404)):
    try:
        planreview.start(P["id"], rel, keys)
        check("거절 %s %s" % (keys, rel), False)
    except planreview.Err as e:
        check("거절 %s %s → %d" % (keys, rel, code), e.code == code, e.code)

ps = planreview.clean_personas([{"id": "A b!1", "name": "  총무\n님 ", "desc": "바쁘다"}, {"id": "ab1", "name": "겹침", "desc": "x"}, {"id": "", "name": "x", "desc": "y"}, {"id": "q", "name": "", "desc": "y"}, "글"])
check("직접 만든 검토자 다듬기", ps == [{"id": "ab1", "name": "총무 님", "desc": "바쁘다"}], ps)
store.update_settings(plan_personas=ps)
check("직접 만든 검토자가 목록에", planreview.personas()[-1]["key"] == "c:ab1" and planreview.personas()[-1]["mine"])

raw, plain = preview.html_bytes(plan, locate=True), preview.html_bytes(plan)
check("미리 보기: 검토 화면에서만 글자리 찾기를 끼움", preview.LOCATOR in raw and preview.LOCATOR not in plain and raw.index(preview.LOCATOR) < raw.index("산책 모임".encode()), raw[:200])

# 같은 문서에 여럿이 한꺼번에 저장해도 서로 지우지 않음
ts = [threading.Thread(target=planreview._update, args=(plan, lambda r, i=i: r.__setitem__("t%d" % i, 1))) for i in range(20)]
[t.start() for t in ts]
[t.join() for t in ts]
check("함께 저장해도 빠지지 않음", sum(1 for k in planreview._load(plan)["reviews"] if k.startswith("t")) == 20)

print("\n%d/%d" % (sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
