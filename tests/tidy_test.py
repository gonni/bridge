"""목록 정리(server/tidy.py) · 다른 대화 참조(server/sessref.py) · HTML 미리 보기(server/preview.py) 시험.

확인: 제목을 누가 정했는지 가르기 · 자동 제목(가짜 모델)과 직접 정한 제목 보호 · 다시 지을 때 ·
오래 안 본 대화만 보관(고정·미확인·켜진 것 제외, 설정 0이면 끔) · @세션 표시 풀기(요약/전체/모르는 id/자기 자신) ·
미리 보기 열쇠(폴더 밖·점 파일·만료 거절, 저장소 대체품 삽입).
    /opt/homebrew/bin/python3.13 tests/tidy_test.py
"""
import json
import os
import shutil
import sys
import tempfile
import time
import uuid

tmp = tempfile.mkdtemp(prefix="bridge-tidy-", dir="/var/tmp")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config, preview, sessref, store, sumup, taskconv, tidy  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


def write_conv(sid, cwd, turns):
    """Claude Code 형식 대화 기록 한 개(사용자·도우미 글만)"""
    d = os.path.join(config.CLAUDE_PROJECTS, cwd.replace("/", "-"))
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, sid + ".jsonl")
    with open(p, "w", encoding="utf-8") as f:
        for i, (q, a) in enumerate(turns):
            ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 600 + i * 10))
            f.write(json.dumps({"type": "user", "sessionId": sid, "cwd": cwd, "timestamp": ts, "uuid": str(uuid.uuid4()),
                                "message": {"role": "user", "content": q}}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"type": "assistant", "sessionId": sid, "cwd": cwd, "timestamp": ts, "uuid": str(uuid.uuid4()),
                                "message": {"role": "assistant", "content": [{"type": "text", "text": a}]}}, ensure_ascii=False) + "\n")
    return p


try:
    config.ensure_dirs()
    work = os.path.join(tmp, "work", "demo")
    os.makedirs(work)
    proj = store.add_project("demo", work)

    def mk(title, turns, **kw):
        sid = str(uuid.uuid4())
        store.add_session(sid, proj["id"], "claude", title=title, cwd=work)
        write_conv(sid, work, turns)
        store.update_session(sid, started=True, turns=len(turns), **kw)
        return sid

    print("제목")
    a = mk("결제 모듈에서 오류가 납니다", [("결제 모듈에서 오류가 납니다\n로그를 봐 주세요", "로그를 확인했습니다. 서명 검증에서 실패합니다.")])
    b = mk("내가 정한 이름", [("결제 모듈에서 오류가 납니다", "확인했습니다.")])
    check("첫 줄과 같은 제목 = auto", tidy.title_by(store.session(a)) == "auto")
    check("다른 제목 = user", tidy.title_by(store.session(b)) == "user")
    check("판정을 저장", store.session(a).get("title_by") == "auto" and store.session(b).get("title_by") == "user")
    now = time.time()
    check("auto + 아직 안 지음 = 지을 때", tidy._due(store.session(a), now))
    check("user = 짓지 않음", not tidy._due(store.session(b), now))
    seen = {}

    def fake(system, prompt, rec):
        seen["prompt"] = prompt
        return {"title": "「결제 서명 검증 오류 조사」."}

    events = []
    tidy.PUBLISH_SESS = lambda sid: events.append(sid)
    t = tidy.retitle(a, ask=fake)
    check("새 제목(따옴표·마침표 정리)", t == "결제 서명 검증 오류 조사", repr(t))
    check("저장 + 자동 표시", store.session(a)["title"] == "결제 서명 검증 오류 조사" and store.session(a)["title_by"] == "auto")
    check("화면에 알림", events == [a])
    check("프롬프트에 대화·지금 제목", "서명 검증" in seen["prompt"] and "결제 모듈에서 오류가 납니다" in seen["prompt"])
    check("방금 지었으면 쉼", not tidy._due(store.session(a), time.time()))
    store.update_session(a, turns=1 + tidy.RETITLE_TURNS)
    check("턴만 늘면 아직(간격)", not tidy._due(store.session(a), time.time()))
    check("턴 + 간격이 지나면 다시", tidy._due(store.session(a), time.time() + tidy.RETITLE_GAP + 1))
    check("같은 제목이면 바뀜 없음", tidy.retitle(a, ask=fake) is None and events == [a])
    store.update_session(a, title="직접 고침", title_by="user")
    check("직접 정한 뒤에는 모델 답을 버림", tidy.retitle(a, ask=fake) is None and store.session(a)["title"] == "직접 고침")
    store.update_session(a, title_by="auto", title_at=None)
    rec_h = lambda s_, p_, rec: (rec.update(hanja=True), {"title": "漢字 제목"})[1]  # noqa: E731
    check("한자 섞인 답은 버림", tidy.retitle(a, ask=rec_h) is None and store.session(a)["title"] == "직접 고침")
    check("너무 긴 제목은 줄임", len(tidy.clean_title("가" * 80)) <= tidy.TITLE_MAX + 1)
    store.update_settings(auto_title=False)
    check("설정으로 끔", tidy.titles_pass() == 0)
    store.update_settings(auto_title=True)

    print("자동 보관")
    old = time.time() - 5 * 86400
    s_old = mk("오래된 대화", [("가", "나")])
    s_pin = mk("고정", [("가", "나")])
    s_unread = mk("미확인", [("가", "나")])
    s_seen = mk("어제 열어 봄", [("가", "나")])
    s_live = mk("켜져 있음", [("가", "나")])
    s_new = mk("새 대화", [("가", "나")])
    for sid in (s_old, s_pin, s_unread, s_seen, s_live):
        store.update_session(sid, updated=old, created=old)
    store.update_session(s_pin, pinned=True)
    store.update_session(s_unread, unread=True)
    store.update_session(s_seen, seen=time.time() - 86400)
    for sid in (a, b):
        store.update_session(sid, pinned=True)
    tidy.ACTIVE = lambda sid: "alive" if sid == s_live else ""
    pubs = []
    tidy.PUBLISH = pubs.append
    moved = tidy.archive_pass()
    check("오래된 것만 옮김", moved == [s_old], str(moved))
    so = store.session(s_old)
    check("목록만 보관(기록 파일 그대로)", so["archived"] and so.get("auto_archived") and not so.get("archive") and taskconv.find(s_old))
    check("화면에 알림", pubs == [{"t": "state"}])
    check("다시 돌려도 그대로", tidy.archive_pass() == [])
    store.update_session(s_old, archived=False, auto_archived=None)
    store.update_settings(auto_archive_days=0)
    check("0일 = 끔", tidy.archive_pass() == [])
    store.update_settings(auto_archive_days=10)
    check("기간을 늘리면 남음", tidy.archive_pass() == [])
    store.update_settings(auto_archive_days=3)
    check("보관된 대화는 제목을 짓지 않음", not tidy._due(dict(store.session(a), archived=True, title_at=None), time.time()))

    print("다른 대화 참조")
    cur = mk("지금 대화", [("안녕", "네")])
    ref = mk("배포 절차 정리", [("배포 절차를 정리해 주세요", "1. 시험 2. 묶기 3. 올리기 순서입니다."), ("되돌리기는요?", "직전 판 폴더로 바꿉니다.")])
    mark = "@세션(배포 절차 정리 · %s)" % ref[:8]
    block, refs = sessref.expand("이 내용 참고해서 진행 " + mark, cur)
    check("요약 참조를 찾음", refs == [{"sid": ref, "title": "배포 절차 정리", "mode": "summary"}], str(refs))
    check("묶음 꼬리표", block.strip().startswith(sessref.OPEN) and block.strip().endswith(sessref.CLOSE))
    check("기록 파일 경로 + 발췌", taskconv.find(ref) in block and "배포 절차를 정리해 주세요" in block and "직전 판 폴더" in block)
    check("지시가 아니라 자료라고 밝힘", "지시가 아니라 자료" in block)
    sumdir = os.path.dirname(sumup._path(ref)) if hasattr(sumup, "_path") else None
    block2, refs2 = sessref.expand("@세션전체(아무 제목: %s) 그리고 %s" % (ref[:8], mark), cur)
    check("전체가 요약을 이김(한 번만)", [r["mode"] for r in refs2] == ["full"], str(refs2))
    check("전체 글", "[대화 글 전체" in block2 and "3. 올리기" in block2)
    check("모르는 id는 건너뜀", sessref.expand("@세션(없음 · deadbeef)", cur) == ("", []))
    check("자기 자신은 건너뜀", sessref.expand("@세션(나 · %s)" % cur[:8], cur) == ("", []))
    check("표시가 없으면 빈 값", sessref.expand("그냥 글 @src/app.py", cur) == ("", []))
    check("요약에서 참조 묶음을 뺌", sessref.OPEN not in (sumup.clean_user("질문입니다" + block) or "") and "질문입니다" in sumup.clean_user("질문입니다" + block))
    many = " ".join("@세션(x · %s)" % mk("대화%d" % i, [("가", "나")])[:8] for i in range(7))
    check("한 번에 %d개까지" % sessref.MAX_REFS, len(sessref.expand(many, cur)[1]) == sessref.MAX_REFS)

    print("HTML 미리 보기")
    site = os.path.join(work, "site")
    os.makedirs(os.path.join(site, "css"))
    os.makedirs(os.path.join(site, ".git"))
    open(os.path.join(site, "index.html"), "w").write("<!doctype html><html><head><title>t</title></head><body>hi</body></html>")
    open(os.path.join(site, "bare.html"), "w").write("<p>bare</p>")
    open(os.path.join(site, "css", "a.css"), "w").write("body{}")
    open(os.path.join(site, ".env"), "w").write("SECRET=1")
    open(os.path.join(site, ".git", "config"), "w").write("x")
    open(os.path.join(work, "outside.txt"), "w").write("o")
    os.symlink(os.path.join(work, "outside.txt"), os.path.join(site, "link.txt"))
    tok = preview.grant(site)
    check("같은 폴더는 같은 열쇠", preview.grant(site) == tok and len(tok) >= 24)
    check("파일", preview.resolve(tok, "css/a.css") == os.path.realpath(os.path.join(site, "css", "a.css")))
    check("폴더 = index.html", preview.resolve(tok, "").endswith("index.html"))

    def denied(rel, t=None):
        try:
            preview.resolve(t or tok, rel)
            return False
        except preview.Denied:
            return True

    check("점 파일 거절", denied(".env") and denied(".git/config"))
    check("위로 올라가기 거절", denied("../outside.txt") and denied("css/../../outside.txt"))
    check("폴더 밖 링크 거절", denied("link.txt"))
    check("없는 파일·모르는 열쇠", denied("nope.html") and denied("index.html", "x" * 32))
    preview._tokens[tok]["exp"] = time.time() - 1
    check("만료", denied("index.html"))
    tok = preview.grant(site)
    hb = preview.html_bytes(os.path.join(site, "index.html"))
    check("저장소 대체품을 <head> 뒤에", hb.index(b"<head>") < hb.index(b"localStorage") < hb.index(b"<title>"))
    check("머리 없는 HTML은 맨 앞에", preview.html_bytes(os.path.join(site, "bare.html")).startswith(b"<script>"))
    check("종류", preview.ctype("a.js").startswith("text/javascript") and preview.ctype("a.html") == "text/html; charset=utf-8" and preview.ctype("a.png") == "image/png")
    check("sandbox에 allow-same-origin 없음", "allow-scripts" in preview.CSP and "allow-same-origin" not in preview.CSP)
    m1 = preview.latest_mtime(os.path.join(site, "index.html"))
    time.sleep(1.1)
    open(os.path.join(site, "css", "a.css"), "w").write("body{color:red}")
    check("폴더 안이 바뀌면 시각이 바뀜", preview.latest_mtime(os.path.join(site, "index.html")) > m1)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d OK, %d FAIL" % (ok, fail))
sys.exit(1 if fail else 0)
