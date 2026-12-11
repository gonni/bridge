"""보관(archive) 단위 시험 — 가짜 ~/.claude/projects 에서 옮기기·읽기·꺼내기·자동 꺼내기 확인.
실행: BRIDGE_DATA=/tmp/bridge-arch-t/data BRIDGE_ARCHIVE=/tmp/bridge-arch-t/arch python3.13 tests/archive_test.py"""
import json, os, sys, uuid
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from server import config
os.makedirs(config.DATA, exist_ok=True)
T = os.path.dirname(os.environ["BRIDGE_ARCHIVE"])
config.CLAUDE_PROJECTS = os.path.join(T, "claude")
from server import store, transcript, taskconv, archive, sumup
taskconv.ROOT = config.CLAUDE_PROJECTS
ok = 0
def check(c, msg):
    global ok
    if not c:
        print("실패:", msg); sys.exit(1)
    ok += 1; print("통과:", msg)

cwd = os.path.join(T, "proj")
os.makedirs(cwd, exist_ok=True)
p = store.add_project("시험 프로젝트", cwd)
sid = str(uuid.uuid4())
s = store.add_session(sid, p["id"], "claude", title="보관 시험: 제목/슬래시", cwd=cwd, imported=True)
store.update_session(sid, note="메모 한 줄")
folder = os.path.join(config.CLAUDE_PROJECTS, transcript.encode_cwd(cwd))
os.makedirs(os.path.join(folder, sid, "subagents"), exist_ok=True)
src = os.path.join(folder, sid + ".jsonl")
with open(src, "w") as f:
    f.write(json.dumps({"type": "user", "timestamp": "2026-12-11T01:00:00Z", "message": {"role": "user", "content": "첫 질문입니다"}}) + "\n")
    f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-11T01:00:05Z", "message": {"role": "assistant", "content": [{"type": "text", "text": "첫 답입니다"}]}}) + "\n")
with open(os.path.join(folder, sid, "subagents", "a.jsonl"), "w") as f:
    f.write("{}\n")
orig = open(src, "rb").read()

check(transcript.find(sid, cwd) == src, "원래 자리에서 찾음")
rec = archive.archive(sid)
check(rec and os.path.isdir(rec["path"]) and rec["path"].startswith(os.environ["BRIDGE_ARCHIVE"]), "보관 폴더 만듦: " + (rec or {}).get("path", ""))
check(not os.path.exists(src) and not os.path.exists(os.path.join(folder, sid)), "원본(대화·서브에이전트 폴더)을 내장 디스크에서 지움")
check(open(os.path.join(rec["path"], sid + ".jsonl"), "rb").read() == orig, "보관본 내용이 원본과 같음")
check(os.path.exists(os.path.join(rec["path"], sid, "subagents", "a.jsonl")), "서브에이전트 폴더도 옮김")
md = open(os.path.join(rec["path"], "conversation.md")).read()
check("첫 질문입니다" in md and "첫 답입니다" in md and "메모 한 줄" in md, "읽기용 conversation.md")
meta = json.load(open(os.path.join(rec["path"], "meta.json")))
check(meta["archive"]["sha256"] == rec["sha256"] and meta["session"]["id"] == sid, "meta.json")
check(store.session(sid)["archived"] and store.session(sid)["archive"]["path"] == rec["path"], "세션 표시: 보관됨")
transcript._path_cache.clear()
check(transcript.find(sid, cwd) == os.path.join(rec["path"], sid + ".jsonl"), "보관 중에도 transcript.find가 찾음(화면에서 읽기)")
check(taskconv.find(sid) == os.path.join(rec["path"], sid + ".jsonl"), "taskconv.find도 찾음(요약)")
turns, _ = sumup.turns_of(sid)
check(turns and turns[0]["q"] == "첫 질문입니다", "보관 중 요약용 문답 읽기")
lst = archive.listing()
check(len(lst["items"]) == 1 and lst["items"][0]["moved"] and lst["items"][0]["turns"] == 1, "보관함 목록")
check(archive.archive(sid) == rec, "두 번 보관해도 그대로")
dst = archive.restore(sid)
check(dst == src and open(src, "rb").read() == orig, "꺼내기: 원래 자리로 같은 내용")
check(os.path.exists(os.path.join(folder, sid, "subagents", "a.jsonl")), "꺼내기: 서브에이전트 폴더도 돌아옴")
check(not os.path.exists(rec["path"]), "꺼낸 뒤 보관 폴더 지움")
check(not store.session(sid)["archived"] and not store.session(sid).get("archive"), "세션 표시: 보관 풀림")
# 대화 기록 없는 세션
sid2 = str(uuid.uuid4())
store.add_session(sid2, p["id"], "claude", title="빈 세션", cwd=cwd)
check(archive.archive(sid2) is None and store.session(sid2)["archived"], "기록 없는 세션은 목록에서만 숨김")
check(archive.restore(sid2) is None and not store.session(sid2)["archived"], "기록 없는 세션 꺼내기")
# 원래 자리에 같은 파일이 생긴 경우 꺼내기 거절
rec = archive.archive(sid)
open(src, "w").write("x")
try:
    archive.restore(sid); check(False, "충돌 거절")
except archive.ArchiveError:
    check(os.path.exists(os.path.join(rec["path"], sid + ".jsonl")), "원래 자리에 파일이 있으면 꺼내기 거절(보관본 보존)")
os.remove(src)
check(archive.restore(sid) == src, "충돌 정리 뒤 꺼내기")
store.bump_activity(p["id"], 3)
check(sum(store.project(p["id"])["activity"].values()) == 3, "프로젝트 활동 수")
print("모두 통과", ok)
