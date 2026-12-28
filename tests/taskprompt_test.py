"""업무 지도 프롬프트 칸 실기 시험 — 임시 자료 폴더·포트(8294)에 작은 보드를 만들어 gpu2 Qwen4로 돌린다
(예전엔 실제 보드를 복사했는데, 그 보드의 노드가 바뀌면 시험이 깨졌다).

  /opt/homebrew/bin/python3.13 tests/taskprompt_test.py [--keep]

확인: 상태 바꾸기 + 단계 추가(선후 연결) · 되돌리기 · 질문엔 바꾸지 않음 · 지우기 · 돌고 있을 때 두 번째 거절 ·
      범위 밖 op 거름(validate) · 텍스트 칸이 쓰는 /api/tasks/ops 묶음 적용
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8294
data = tempfile.mkdtemp(prefix="bridge-data-")
os.makedirs(os.path.join(data, "tasks"))


def _seed():
    """Forest Fighter 출시(ff) 업무 하나와 딴 업무(saju) 하나 — 시험이 아는 id로."""
    t = time.strftime("%Y-%m-%dT%H:%M:%S")
    rows = [("ff", None, "Forest Fighter 스팀 출시", "doing"), ("saju", None, "사주 앱", "todo"), ("ff-sw", "ff", "Steamworks 가입", "doing"),
            ("ff-fee", "ff", "앱 등록비 내기", "todo"), ("ff-assets", "ff", "스토어 자료 준비", "todo"), ("ff-build", "ff", "출시 빌드 점검", "todo"),
            ("ff-page", "ff", "스토어 페이지 작성·검수", "todo"), ("ff-launch", "ff", "출시", "todo")]
    nodes = {i: {"id": i, "parent": p, "title": n, "detail": "", "status": st, "tags": [], "due": "", "projects": [], "sessions": [], "log": [], "order": k,
                 "created": t, "updated": t} for k, (i, p, n, st) in enumerate(rows)}
    nodes["ff"]["analyzed"] = {"t": t, "sizes": {}}
    edges = [{"from": a, "to": b} for a, b in (("ff-sw", "ff-fee"), ("ff-fee", "ff-page"), ("ff-assets", "ff-page"), ("ff-page", "ff-launch"), ("ff-build", "ff-launch"))]
    with open(os.path.join(data, "tasks", "board.json"), "w", encoding="utf-8") as f:
        json.dump({"rev": 1, "nodes": nodes, "edges": edges, "reads_v": 2}, f, ensure_ascii=False)


_seed()
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data)
env.pop("TASKBOARD_STATE", None)
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()
ok = []
cookie = {}


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:600] if extra and not cond else ""), flush=True)


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    h = {"X-Bridge": "1"}
    if cookie:
        h["Cookie"] = "bridge_s=" + cookie["v"]
    raw = json.dumps(body).encode() if body is not None else None
    if raw:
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


def board():
    return req("GET", "/api/tasks/board")[1]


def prompt(text, focus=None):
    st, r = req("POST", "/api/tasks/prompt", {"node": "ff", "text": text, "focus": focus})
    assert st == 200, (st, r)
    t0 = time.time()
    while time.time() - t0 < 240:
        time.sleep(2)
        j = req("GET", "/api/tasks/job?id=" + r["id"])[1]
        if j.get("state") not in ("queued", "running"):
            print("    [%s %.0f초] %s · ops %s" % (j["state"], time.time() - t0, j.get("summary"),
                  [(o["op"].get("op"), o["op"].get("id") or o["op"].get("title"), o.get("error")) for o in j.get("ops") or []]), flush=True)
            return j
    return {"state": "timeout"}


try:
    for _ in range(60):
        try:
            req("GET", "/login?magic=" + auth.make_magic(5))
            break
        except OSError:
            time.sleep(0.5)
    b0 = board()
    check("보드 불러옴", "ff" in b0.get("nodes", {}), list(b0)[:5])

    # 1) 상태 + 추가
    j = prompt("Steamworks 가입은 승인까지 끝났어. 완료로 바꿔줘. 그리고 「출시」 다음에 「출시 후 리뷰 모니터링」 단계를 추가해줘.")
    b1 = board()
    check("① 적용됨", j["state"] == "applied" and j.get("n_applied", 0) >= 2, j.get("state"))
    check("① Steamworks 완료", b1["nodes"]["ff-sw"]["status"] == "done")
    new = [n for n in b1["nodes"].values() if n.get("parent") == "ff" and "리뷰 모니터링" in n["title"]]
    check("① 새 단계 생김", len(new) == 1, [n["title"] for n in b1["nodes"].values() if n.get("parent") == "ff"])
    if new:
        check("① 출시 → 새 단계 연결", any(e["from"] == "ff-launch" and e["to"] == new[0]["id"] for e in b1["edges"]))
    check("① 읽은 위치(analyzed) 그대로", b1["nodes"]["ff"].get("analyzed") == b0["nodes"]["ff"].get("analyzed"))

    # 2) 두 번째 거절(돌고 있을 때)
    st, r = req("POST", "/api/tasks/prompt", {"node": "ff", "text": "스토어 자료 준비를 진행으로"})
    st2, r2 = req("POST", "/api/tasks/prompt", {"node": "ff", "text": "또 하나"})
    check("② 처리 중엔 두 번째 거절", st == 200 and st2 == 400, (st, st2, r2))
    while req("GET", "/api/tasks/job?id=" + r["id"])[1].get("state") in ("queued", "running"):
        time.sleep(2)
    check("② 스토어 자료 준비 진행", board()["nodes"]["ff-assets"]["status"] == "doing")

    # 3) 되돌리기
    st, rv = req("POST", "/api/tasks/job/revert", {"id": r["id"]})
    check("③ 되돌리기", st == 200 and board()["nodes"]["ff-assets"]["status"] == "todo", rv)

    # 4) 질문 → 바꾸지 않음
    rev = board()["rev"]
    j = prompt("지금 막혀 있는 단계가 있어? 알려만 줘.")
    check("④ 질문엔 바꾸지 않음", j["state"] == "nochange" and board()["rev"] == rev and j.get("summary"), j.get("state"))

    # 5) 고른 노드(focus) + 지우기
    nid = new[0]["id"] if new else None
    j = prompt("이 단계는 필요 없으니 지워줘.", focus=nid)
    check("⑤ 고른 노드 지움", nid and nid not in board()["nodes"], j.get("ops"))

    # 6) validate가 범위 밖·맨 위 지우기를 거름
    from server import tasks, tasksync  # noqa: E402
    tasks.STATE_DIR = os.path.join(data, "tasks")
    bd = board()
    v = tasksync.validate(bd, "ff", [{"op": "remove", "id": "ff"}, {"op": "remove", "id": "saju"}, {"op": "move", "id": "ff-build", "parent": "saju"},
                                     {"op": "status", "id": "ff-build", "status": "doing"}], allow=tasksync.PROMPT_OPS)
    check("⑥ 맨 위·범위 밖은 오류, 범위 안은 통과", [bool(x["error"]) for x in v] == [True, True, True, False], v)
    v = tasksync.validate(bd, "ff", [{"op": "remove", "id": "ff-build"}])
    check("⑥ 자동 동기화에는 remove 불허", v[0]["error"] == "허용하지 않는 op", v)

    # 7) 텍스트 칸 묶음(원자 적용)
    st, r = req("POST", "/api/tasks/ops", {"ops": [{"op": "add", "ref": "new1", "parent": "ff", "title": "보도자료"},
                                                    {"op": "edge", "from": "ff-page", "to": "new1"}, {"op": "reorder", "id": "new1", "order": 2.5},
                                                    {"op": "status", "id": "ff-fee", "status": "doing"}], "note": "텍스트로 고침", "src": "텍스트"})
    b7 = board()
    check("⑦ 텍스트 묶음 적용", st == 200 and b7["nodes"]["ff-fee"]["status"] == "doing" and any(n["title"] == "보도자료" for n in b7["nodes"].values()), r)
    st, r = req("POST", "/api/tasks/ops", {"ops": [{"op": "status", "id": "ff-build", "status": "done"}, {"op": "edge", "from": "ff-launch", "to": "ff-sw"}]})
    check("⑦ 순환이면 통째로 거절", st == 400 and board()["nodes"]["ff-build"]["status"] != "done", r)
finally:
    srv.terminate()
    try:
        srv.wait(5)
    except Exception:
        srv.kill()
    subprocess.run(["tmux", "-L", "bridge-%d" % PORT, "kill-server"], capture_output=True)
    if "--keep" not in sys.argv:
        shutil.rmtree(data, ignore_errors=True)
    print("통과 %d / %d" % (sum(ok), len(ok)))
    sys.exit(0 if all(ok) else 1)
