"""Qwen 심층·울트라 — Qwen4 effort는 xhigh가 끝이라(모델이 xhigh·high·low·off만 받음) 그 위 단계를 호출 횟수로 만든다.

심층(deep)  = xhigh + 턴이 끝나면 Bridge가 같은 세션에 「자동 검토」 메시지를 한 번 보낸다(스스로 점검·수정).
울트라(ultra) = 심층 + 본 턴 앞에 읽기 전용 갈래 N개를 동시에 돌려(관점을 나눠) 독립 초안을 받고,
               그 초안을 사용자 메시지 끝 <bridge-drafts> 안에 붙여 본 세션이 비교·종합해 실행하게 한다.
갈래 = btw와 같은 방식: claude -p --resume <세션> --fork-session --no-session-persistence, 도구는 Read·Grep·Glob만.
Qwen4는 gpu2에서 동시에 16개까지 처리하므로 갈래 3개는 거의 같은 시간에 끝난다(돈 안 듦).
갈래는 서버 스레드에서 돈다 — 그동안 예약 재시작은 미룬다(runner.HOLD_RESTART). 세션 effort 값은 'deep'·'ultra'.
"""
import json
import os
import signal
import subprocess
import threading
import time

from . import config, engines, runner, store, transcript

HUB = runner.HUB
N = 3
BRANCH_TIMEOUT = 15 * 60
DRAFT_MAX = 12000
LEVELS = ("deep", "ultra")

ANGLES = [
    ("직접", "가장 직접적이고 단순한 해법을 찾는 관점. 꼭 필요한 것만 하고, 가장 확실한 방법을 고른다."),
    ("비판", "함정·예외·실패 경우·잘못된 전제를 먼저 찾는 관점. 요청이나 지금 코드에 숨은 문제가 있는지 의심한다."),
    ("대안", "처음 떠오르는 방법 말고 다른 접근을 탐색하는 관점. 구조를 달리하면 더 낫거나 더 안전한지 비교한다."),
]

BRANCH_FRAME = ("[Bridge 울트라 갈래 {i}/{n} — 관점: {name}]\n"
                "본 세션이 실행하기 전에, 아래 요청을 이 관점으로 독립적으로 먼저 분석하는 갈래입니다. {desc}\n"
                "파일은 읽기만(Read·Grep·Glob) 됩니다 — 고치지 말고, 필요한 파일을 직접 읽어 근거를 확인하세요.\n"
                "끝에 다음을 간결하게 쓰세요: 1) 핵심 판단 2) 구체적인 해법(고칠 파일·위치·내용, 또는 질문의 답) "
                "3) 위험·확인할 점. 확인하지 못한 것은 추측이라고 밝히세요.\n"
                "[요청]\n")

SYNTH_HEAD = ("[Bridge 울트라 — 이 요청을 읽기 전용 갈래 {n}개가 서로 다른 관점(직접·비판·대안)으로 먼저 독립 분석한 초안입니다. "
              "초안은 틀릴 수 있습니다. 서로 비교해 맞는 판단을 고르고, 엇갈리는 부분은 직접 파일을 확인해 정한 뒤 위 요청을 수행하세요. "
              "답 끝에 어느 초안의 무엇을 채택·기각했는지 한두 줄로 밝히세요.]")

REVIEW = ("<bridge-review>\n[Bridge 심층 검토 — 자동으로 보낸 메시지입니다]\n"
          "방금 끝낸 응답·작업을 처음 요청에 비추어 비판적으로 다시 검토하세요.\n"
          "- 요청한 것을 빠짐없이 했는지, 틀린 사실·계산·논리가 없는지\n"
          "- 코드를 고쳤다면: 바뀐 부분을 다시 읽고, 빠뜨린 호출처·예외 경우·문법 오류가 없는지, 가능하면 시험·실행으로 확인\n"
          "- 문제가 있으면 바로 고치세요. 처음부터 다시 하지는 마세요.\n"
          "마지막에 「검토 결과: 문제 없음」 또는 「검토 결과: 고친 것 — …」 형식으로 짧게 보고하세요.\n"
          "</bridge-review>")

_lock = threading.Lock()
_jobs = {}       # sid -> {"procs": [Popen], "cancel": bool, "t0": ts}


def level(s):
    """세션의 심층 단계 — Qwen 세션만."""
    s = s or {}
    e = s.get("effort") or ""
    return e if s.get("backend") == "qwen" and e in LEVELS else ""


def busy(sid=None):
    with _lock:
        return bool(_jobs.get(sid)) if sid else bool(_jobs)


def cancel(sid):
    with _lock:
        j = _jobs.get(sid)
        if not j:
            return False
        j["cancel"] = True
        procs = list(j["procs"])
    for p in procs:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except Exception:
                pass
    return True


# ---------------------------------------------------------------- 심층 검토
def review_content(readonly=False):
    t = REVIEW
    if readonly:   # 「검토만」 세션 — 고치지 말고 보고만
        t = t.replace("- 문제가 있으면 바로 고치세요. 처음부터 다시 하지는 마세요.\n",
                      "- 이 세션은 「검토만」(읽기 전용)입니다. 고치지 말고 빠진 점·틀린 점과 고칠 방법만 보고하세요.\n")
        t = t.replace("「검토 결과: 고친 것 — …」", "「검토 결과: 바로잡을 것 — …」")
    return [{"type": "text", "text": t}]


# ---------------------------------------------------------------- 울트라 갈래
def _branch(sid, s, cwd, i, content, out):
    name, desc = ANGLES[i % len(ANGLES)]
    frame = BRANCH_FRAME.format(i=i + 1, n=N, name=name, desc=desc)
    blocks = [{"type": "text", "text": frame}] + [b for b in content if b.get("type") != "text"] + \
             [{"type": "text", "text": "\n".join(b.get("text", "") for b in content if b.get("type") == "text")}]
    args = [config.CLAUDE_BIN, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", "--permission-mode", "dontAsk", "--allowedTools", "Read", "Grep", "Glob",
            "--max-turns", "40"]
    eff = engines.cli_effort(s)          # 심층·울트라 = 그 모델의 가장 높은 단계
    if eff:
        args += ["--effort", eff]
    if transcript.find(sid, cwd):
        args += ["--resume", sid, "--fork-session", *transcript.rewind_args(sid, cwd)]
    res = {"i": i, "name": name, "text": "", "err": "", "ms": 0, "tools": 0}
    out[i] = res
    t0 = time.time()
    try:
        proc = subprocess.Popen(args, cwd=cwd, env=runner.backend_env("qwen", s.get("model")), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        res["err"] = "시작 실패: %s" % e
        return
    with _lock:
        j = _jobs.get(sid)
        if j is not None:
            j["procs"].append(proc)
    killer = threading.Timer(BRANCH_TIMEOUT, lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGTERM))
    killer.daemon = True
    killer.start()
    try:
        msg = {"type": "user", "message": {"role": "user", "content": blocks}, "parent_tool_use_id": None}
        proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode())
        proc.stdin.close()
        last_text = ""
        for line in proc.stdout:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            t = o.get("type")
            if t == "assistant":
                txt = []
                for b in (o.get("message") or {}).get("content") or []:
                    if b.get("type") == "tool_use":
                        res["tools"] += 1
                    elif b.get("type") == "text" and (b.get("text") or "").strip():
                        txt.append(b["text"])
                if txt:
                    last_text = "\n".join(txt)
            elif t == "result":
                res["text"] = (o.get("result") or last_text or "").strip()
                if o.get("is_error") or o.get("subtype") not in (None, "success"):
                    res["err"] = (o.get("subtype") or "오류")[:200]
                    if o.get("subtype") == "error_max_turns" and last_text:
                        res["text"] = last_text.strip()
        rc = proc.wait()
        if not res["text"]:
            res["text"] = last_text.strip()
        if rc and not res["text"] and not res["err"]:
            res["err"] = "멈춤" if rc in (-15, -9, 143) else "종료 코드 %s" % rc
    finally:
        killer.cancel()
        res["ms"] = int((time.time() - t0) * 1000)


def _synth_text(results):
    parts = ["<bridge-drafts>", SYNTH_HEAD.format(n=len(results))]
    for r in results:
        head = "## 초안 %d (%s 관점, %d초, 도구 %d번)" % (r["i"] + 1, r["name"], r["ms"] // 1000, r["tools"])
        body = r["text"][:DRAFT_MAX] if r["text"] else "(답 없음: %s)" % (r["err"] or "?")
        if r["text"] and len(r["text"]) > DRAFT_MAX:
            body += "\n…(줄임)"
        parts += [head, body]
    parts.append("</bridge-drafts>")
    return "\n\n".join(parts)


def ultra_send(run, content):
    """갈래 N개를 돌린 뒤 초안을 붙여 본 세션에 보낸다(스레드에서). 취소되면 보내지 않는다."""
    sid = run.sid
    s = store.session(sid) or {}
    proj = store.project(s.get("project")) if s.get("project") else None
    cwd = s.get("cwd") or (proj["path"] if proj else config.HOME)
    with _lock:
        if _jobs.get(sid):
            raise RuntimeError("울트라 갈래가 이미 돌고 있습니다 — 끝난 뒤 보내 주세요")
        _jobs[sid] = {"procs": [], "cancel": False, "t0": time.time()}
        runner.HOLD_RESTART.add(sid)
    prev_state, prev_act = run.state, run.activity
    run.state = "busy"
    if not run.turn_started:
        run.turn_started = time.time()
    run.activity = "울트라: 갈래 %d개가 따로 분석 중" % N
    run.publish_sess()

    def work():
        out = {}
        try:
            ths = [threading.Thread(target=_branch, args=(sid, s, cwd, i, content, out), daemon=True) for i in range(N)]
            for t in ths:
                t.start()
            while any(t.is_alive() for t in ths):
                time.sleep(1)
                done = sum(1 for r in out.values() if r["ms"])
                act = "울트라: 갈래 %d개 분석 중 — %d개 끝" % (N, done)
                if act != run.activity or run.state != "busy":   # 앞 턴이 그사이 끝나 idle로 바뀌어도 바쁨 유지
                    run.state = "busy"
                    run.activity = act
                    run.publish_sess()
            with _lock:
                cancelled = (_jobs.get(sid) or {}).get("cancel")
            results = [out[i] for i in sorted(out)]
            if cancelled:
                run.state = "busy" if run.turn_active else ("idle" if run.alive() else "stopped")
                run.activity = prev_act if run.state == "busy" else ""
                if run.state != "busy":
                    run.turn_started = 0
                HUB.publish({"t": "deep", "sid": sid, "op": "cancel"}, sid)
                HUB.publish({"t": "note", "sid": sid, "level": "warn",
                             "text": "울트라 갈래 분석을 멈췄습니다 — 메시지를 보내지 않았습니다"}, sid)
                run.publish_sess()
                return
            ok = [r for r in results if r["text"]]
            new = [dict(b) for b in content]
            if ok:
                txt = _synth_text(results)
                for b in reversed(new):
                    if b.get("type") == "text":
                        b["text"] = (b.get("text") or "") + "\n\n" + txt
                        break
                else:
                    new.append({"type": "text", "text": txt})
            else:
                HUB.publish({"t": "note", "sid": sid, "level": "warn",
                             "text": "울트라 갈래가 모두 답을 내지 못해 초안 없이 보냅니다(%s)" %
                                     ", ".join(r["err"] or "?" for r in results)}, sid)
            run.activity = "울트라: 초안 %d개 종합 중" % len(ok)
            store.update_session(sid, review_due=True)
            run.send_user(new)
        except Exception as e:
            HUB.publish({"t": "note", "sid": sid, "level": "error", "text": "울트라 처리 실패: %s" % e}, sid)
            HUB.publish({"t": "deep", "sid": sid, "op": "cancel"}, sid)
            run.state = "busy" if run.turn_active else ("idle" if run.alive() else "stopped")
            run.activity = ""
            run.publish_sess()
        finally:
            with _lock:
                _jobs.pop(sid, None)
                runner.HOLD_RESTART.discard(sid)

    threading.Thread(target=work, daemon=True).start()
