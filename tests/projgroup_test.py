"""프로젝트 그룹 · 인스턴스 별칭 · 프로젝트 창(12-23) API 시험 — 임시 자료 폴더·포트로 서버를 띄운다(모델은 부르지 않음).

  BRIDGE_DATA=/tmp/bridge-pg-t/data python3 tests/projgroup_test.py

확인: 설정(project_view·project_groups·instance_name) 다듬기 · 「활동순」 설정이 사라짐 · 프로젝트 칸(group·todos·roadmap·plan_docs·links)
      저장·다듬기 · /api/projects/<id>/info(할 일·기획 문서 후보·지정 문서·고정 주소).
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8297
data = os.environ.get("BRIDGE_DATA") or tempfile.mkdtemp(prefix="bridge-pg-")
if not data.startswith(("/tmp", "/private/tmp", tempfile.gettempdir())):
    sys.exit("BRIDGE_DATA는 임시 폴더여야 합니다(실제 자료를 건드리지 않게)")
shutil.rmtree(data, ignore_errors=True)
os.makedirs(data)
work = tempfile.mkdtemp(prefix="bridge-pg-work-")
os.makedirs(os.path.join(work, "docs"))
for f, txt in (("README.md", "# x"), ("docs/기획서.md", "plan"), ("docs/notes.txt", "n"), ("main.py", "print(1)")):
    with open(os.path.join(work, f), "w") as fh:
        fh.write(txt)
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data, TASKBOARD_STATE=os.path.join(data, "tasks"))
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()

ok = []
cookie = {}


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra) if extra and not cond else ""), flush=True)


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


for _ in range(50):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
        break
    except Exception:
        time.sleep(0.2)

try:
    req("GET", "/login?magic=" + auth.make_magic(5))
    st, s = req("GET", "/api/state")
    check("상태 읽기", st == 200, st)
    sett = s["settings"]
    check("「활동순」 설정 없음 · 보기 기본 전체", "project_sort" not in sett and sett.get("project_view") == "all", sett)
    st, r = req("POST", "/api/settings", {"project_view": "activity"})
    check("모르는 보기 값은 무시", r["settings"]["project_view"] == "all", r)
    st, r = req("POST", "/api/settings", {"project_view": "group", "instance_name": "  집   Mac  " + "x" * 60,
                                          "project_groups": [{"id": "g1", "name": " 앱 "}, {"id": "g1", "name": "중복"}, {"id": "g2", "name": ""}, "bad", {"id": "g3", "name": "게임", "collapsed": 1}]})
    se = r["settings"]
    check("보기 = 그룹", se["project_view"] == "group")
    check("별칭 공백 정리·40자", se["instance_name"].startswith("집 Mac x") and len(se["instance_name"]) == 40, se["instance_name"])
    check("그룹 다듬기(중복·빈 이름·잘못된 값 뺌)", se["project_groups"] == [{"id": "g1", "name": "앱", "collapsed": False}, {"id": "g3", "name": "게임", "collapsed": True}], se["project_groups"])

    st, pr = req("POST", "/api/projects", {"path": work, "name": "시험"})
    pid = pr["id"]
    st, _ = req("POST", "/api/projects/" + pid, {
        "group": "g3", "roadmap": "다음: 로그인",
        "todos": [{"id": "a", "text": " 첫 일 ", "done": False}, {"text": ""}, "x", {"text": "끝난 일", "done": True, "done_at": 5}],
        "plan_docs": ["docs/기획서.md", "docs/기획서.md", "", "/없는/파일.md"],
        "links": [{"url": "https://example.com/app", "label": "서비스"}, {"url": "javascript:alert(1)"}, {"url": "ftp://x"}]})
    check("프로젝트 칸 저장", st == 200, _)
    st, s = req("GET", "/api/state")
    p = [x for x in s["projects"] if x["id"] == pid][0]
    check("그룹 저장", p.get("group") == "g3")
    check("할 일 다듬기", [(t["text"], t["done"]) for t in p["todos"]] == [("첫 일", False), ("끝난 일", True)] and p["todos"][0]["id"] == "a", p.get("todos"))
    check("기획 문서 중복·빈 값 뺌", p["plan_docs"] == ["docs/기획서.md", "/없는/파일.md"], p.get("plan_docs"))
    check("주소는 http(s)만", p["links"] == [{"url": "https://example.com/app", "label": "서비스"}], p.get("links"))
    check("추가 개발 예정", p.get("roadmap") == "다음: 로그인")

    st, info = req("GET", "/api/projects/%s/info" % pid)
    check("프로젝트 창 정보", st == 200, info)
    pin = {d["key"]: d for d in info["plan"]["pinned"]}
    check("지정 문서: 있는 것·없는 것", pin["docs/기획서.md"]["exists"] and not pin["/없는/파일.md"]["exists"], info["plan"]["pinned"])
    sug = [d["rel"] for d in info["plan"]["suggest"]]
    check("후보: README·docs 문서, 지정한 것과 코드 파일은 뺌", "README.md" in sug and "docs/notes.txt" in sug and "docs/기획서.md" not in sug and "main.py" not in sug, sug)
    check("고정 주소·할 일 돌려줌", info["links"]["pinned"][0]["url"] == "https://example.com/app" and len(info["todos"]) == 2)
    check("업무 지도·만든 파일 칸", "items" in info["tasks"] and info["written"] == [], info["tasks"])
    st, _ = req("GET", "/api/projects/p0000000000/info")
    check("없는 프로젝트 → 404", st == 404)
    st, _ = req("POST", "/api/projects/" + pid, {"group": ""})
    st, s = req("GET", "/api/state")
    check("그룹 빼기", [x for x in s["projects"] if x["id"] == pid][0]["group"] == "")
finally:
    srv.terminate()
    srv.wait(5)
    shutil.rmtree(work, ignore_errors=True)

print("%d/%d" % (sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
