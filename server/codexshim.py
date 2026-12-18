"""Codex 연결기 — OpenAI Codex CLI 를 Bridge 세션 하나로 돌린다(붙잡이 holder.py 가 claude 대신 이 파일을 띄운다).

  python3 -I codexshim.py --sid <세션> --codex <codex 실행 파일> --state <상태 파일> --projects <~/.claude/projects>
                          --mode <권한 방식> [--model M] [--effort E] [--add-dir D]

Bridge 서버(runner.py)는 Claude Code 의 stream-json 줄 형식만 안다. 이 연결기가 그 형식을 흉내 낸다.
  받는 것(stdin)  control_request(initialize · interrupt · set_model · set_permission_mode) · user 메시지
  내는 것(stdout) system/init · 되풀이한 user · assistant(글 · 생각 · 도구 호출) · user(도구 결과) · result
메시지 하나 = `codex exec --json`(첫 턴) 또는 `codex exec resume <스레드> --json`(이어 하기) 한 번. Codex 가 내는 사건
(thread.started · item.started/completed · turn.completed)을 위 형식으로 옮긴다.

대화 기록도 Claude Code 와 같은 자리·같은 형식(<projects>/<폴더>/<세션>.jsonl)으로 남긴다 — 화면 기록·토큰 사용량·링크·
흐름 요약·진행 현황이 엔진을 가리지 않고 그대로 읽는다. Codex 자신의 기록(~/.codex/sessions)도 따로 남으므로
터미널에서 `codex resume <스레드>` 로 이어 할 수 있다.

Codex CLI 의 비대화 실행은 도구마다 묻지 않는다. 그래서 권한 방식을 샌드박스로 옮긴다.
  모두 허용 → danger-full-access · 편집 자동 허용/매번 묻기 → workspace-write(작업 폴더만 쓰기, 네트워크 막힘)
  자동 판단 → workspace-write + Codex 자동 검토 · 계획 먼저/검토만 → read-only
표준 라이브러리만 쓴다(붙잡이와 같은 까닭 — 서버 코드가 배포로 바뀌어도 돌던 것은 영향이 없다).
"""
import argparse
import base64
import json
import os
import queue
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

SANDBOX = {"bypassPermissions": "danger-full-access", "acceptEdits": "workspace-write", "default": "workspace-write",
           "auto": "workspace-write", "plan": "read-only", "readonly": "read-only", "dontAsk": "read-only"}
_out_lock = threading.Lock()


def emit(obj):
    data = json.dumps(obj, ensure_ascii=False) + "\n"
    with _out_lock:
        sys.stdout.write(data)
        sys.stdout.flush()


def log(msg):
    try:
        sys.stderr.write("codexshim: %s\n" % msg)
        sys.stderr.flush()
    except Exception:
        pass


def now_iso():
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int(t % 1 * 1000)


def encode_cwd(path):            # server/transcript.py 와 같은 규칙
    return "".join(c if c.isalnum() else "-" for c in path)


def unwrap(cmd):
    """「/bin/zsh -lc '…'」 껍질을 벗겨 실제 명령만 보인다."""
    try:
        parts = shlex.split(cmd or "")
    except ValueError:
        return cmd or ""
    if len(parts) == 3 and os.path.basename(parts[0]) in ("zsh", "bash", "sh") and parts[1] in ("-lc", "-c"):
        return parts[2]
    return cmd or ""


class Shim:
    def __init__(self, a):
        self.a = a
        self.sid = a.sid
        self.cwd = os.getcwd()
        self.model = a.model or ""
        self.effort = a.effort or ""
        self.mode = a.mode or "bypassPermissions"
        self.q = queue.Queue()
        self._done = threading.Event()
        self.proc = None
        self.stopped = False          # 이번 턴을 사용자가 중단함
        self.closing = False
        self.thread = ""
        self.leaf = None
        self.hold = None              # 아직 기록에 쓰지 않은 마지막 답(턴 끝의 사용량을 붙여서 쓴다)
        self.tmp = tempfile.mkdtemp(prefix="bridge-codex-")
        self.tx = os.path.join(a.projects, encode_cwd(self.cwd), self.sid + ".jsonl")
        self._load()
        self.version = self._version()
        self.cfg_model, self.windows = self._codex_info()

    # ---- 상태·기록
    def _load(self):
        try:
            with open(self.a.state, encoding="utf-8") as f:
                d = json.load(f)
            self.thread = d.get("thread") or ""
            if d.get("tx") and os.path.exists(d["tx"]):
                self.tx = d["tx"]
        except (OSError, ValueError):
            pass
        try:                          # 이어 쓰기 — 마지막 줄의 uuid 를 부모로
            with open(self.tx, "rb") as f:
                f.seek(max(0, os.path.getsize(self.tx) - 400_000))
                for line in f.read().decode("utf-8", "replace").splitlines():
                    if line.startswith("{"):
                        try:
                            u = json.loads(line).get("uuid")
                        except ValueError:
                            continue
                        if u:
                            self.leaf = u
        except OSError:
            pass

    def _save(self):
        os.makedirs(os.path.dirname(self.a.state), exist_ok=True)
        tmp = self.a.state + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"thread": self.thread, "tx": self.tx, "cwd": self.cwd, "t": time.time()}, f)
        os.replace(tmp, self.a.state)

    def _version(self):
        try:
            return subprocess.run([self.a.codex, "--version"], capture_output=True, text=True, timeout=10,
                                  stdin=subprocess.DEVNULL).stdout.strip()
        except Exception:
            return "codex"

    def _codex_info(self):
        """Codex 설정의 기본 모델과, 모델마다의 맥락 크기(화면의 맥락 % 표시용)."""
        home = os.path.expanduser(os.environ.get("CODEX_HOME", "~/.codex"))
        model, wins = "", {}
        try:
            import tomllib
            with open(os.path.join(home, "config.toml"), "rb") as f:
                model = str(tomllib.load(f).get("model") or "")
        except Exception:
            pass
        try:
            with open(os.path.join(home, "models_cache.json"), encoding="utf-8") as f:
                for m in json.load(f).get("models") or []:
                    if m.get("slug") and m.get("context_window"):
                        wins[m["slug"]] = int(m["context_window"])
        except Exception:
            pass
        return model, wins

    def model_name(self):
        return self.model or self.cfg_model or "codex"

    def _write_tx(self, entry):
        os.makedirs(os.path.dirname(self.tx), exist_ok=True)
        with open(self.tx, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def record(self, typ, message, hold=False, replay=False):
        """화면(stdout)과 기록 파일에 메시지 하나. hold = 기록 쓰기를 미뤄 둔다(다음 메시지나 턴 끝에 쓴다).
        replay = 받은 사용자 글을 되풀이하는 줄(isReplay) — runner 가 「보낸 글이 처리되기 시작함」으로 센다."""
        u = str(uuid.uuid4())
        emit({"type": typ, "message": message, "parent_tool_use_id": None, "session_id": self.sid, "uuid": u,
              **({"isReplay": True} if replay else {})})
        entry = {"parentUuid": self.leaf, "isSidechain": False, "userType": "external", "cwd": self.cwd, "sessionId": self.sid,
                 "version": "bridge-codex", "type": typ, "message": message, "uuid": u, "timestamp": now_iso()}
        self.leaf = u
        self.flush_hold()
        if hold:
            self.hold = entry
        else:
            self._write_tx(entry)

    def flush_hold(self, usage=None):
        if self.hold is not None:
            if usage:
                self.hold["message"]["usage"] = usage
            self._write_tx(self.hold)
            self.hold = None

    def assistant(self, blocks, hold=False):
        self.record("assistant", {"id": "msg_cx_" + uuid.uuid4().hex[:20], "type": "message", "role": "assistant",
                                  "model": self.model_name(), "content": blocks, "stop_reason": None, "usage": None}, hold)

    def tool_result(self, tid, text, is_error=False):
        self.record("user", {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid,
                                                           "content": text if isinstance(text, str) else json.dumps(text, ensure_ascii=False),
                                                           "is_error": bool(is_error)}]})

    def init(self):
        emit({"type": "system", "subtype": "init", "cwd": self.cwd, "session_id": self.sid, "model": self.model_name(),
              "permissionMode": self.mode, "tools": ["shell", "apply_patch", "web_search"], "mcp_servers": [], "slash_commands": [],
              "claude_code_version": self.version, "apiKeySource": "codex", "codex_thread": self.thread})

    # ---- 입력
    def serve(self):
        signal.signal(signal.SIGTERM, self._term)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        threading.Thread(target=self._work, daemon=True).start()
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            t = o.get("type")
            if t == "user":
                self.q.put((o.get("message") or {}).get("content"))
            elif t == "control_request":
                self._control(o)
        self.closing = True            # 입력이 닫힘 — 줄 선 메시지까지 마치고 끝낸다
        self.q.put(None)
        self._done.wait()

    def _term(self, *_):
        self.closing = True
        self._kill()
        os._exit(143)

    def _control(self, o):
        rid = o.get("request_id")
        req = o.get("request") or {}
        st = req.get("subtype")
        body = {}
        if st == "initialize":
            body = {"commands": [], "models": []}
            self.init()
        elif st == "interrupt":
            self.stopped = True
            self._kill()
        elif st == "set_model":
            m = req.get("model") or ""
            self.model = "" if m == "default" else m
        elif st == "set_permission_mode":
            self.mode = req.get("mode") or self.mode
        else:
            emit({"type": "control_response", "response": {"subtype": "error", "request_id": rid,
                                                           "error": "codex: 지원하지 않는 요청 %s" % st}})
            return
        emit({"type": "control_response", "response": {"subtype": "success", "request_id": rid, "response": body}})

    def _kill(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                p.terminate()
            except Exception:
                pass
            threading.Timer(5, lambda: p.poll() is None and p.kill()).start()

    # ---- 턴
    def _work(self):
        while True:
            content = self.q.get()
            if content is None:
                break
            try:
                self.turn(content)
            except Exception as e:
                import traceback
                log(traceback.format_exc())
                self._result(time.time(), "", "Codex 연결기 오류: %s" % e, None)
        self._done.set()

    def _prompt(self, content):
        if isinstance(content, str):
            return content, []
        texts, images = [], []
        for b in content or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                texts.append(b.get("text") or "")
            elif b.get("type") == "image":
                src = b.get("source") or {}
                if src.get("type") == "base64" and src.get("data"):
                    ext = {"image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}.get(src.get("media_type"), ".png")
                    path = os.path.join(self.tmp, "img-%s%s" % (uuid.uuid4().hex[:10], ext))
                    try:
                        with open(path, "wb") as f:
                            f.write(base64.b64decode(src["data"]))
                        images.append(path)
                    except Exception as e:
                        log("그림을 넘기지 못함: %s" % e)
        return "\n\n".join(x for x in texts if x), images

    def _args(self, images):
        a = [self.a.codex, "exec"]
        if self.thread:
            a += ["resume", self.thread]
        a += ["--json", "--skip-git-repo-check"]
        if self.model:
            a += ["-m", self.model]
        sb = SANDBOX.get(self.mode, "workspace-write")
        a += ["-c", 'sandbox_mode="%s"' % sb]
        if self.mode == "auto":         # Codex 자동 검토가 승인 요청을 대신 본다
            a += ["-c", 'approval_policy="on-request"', "-c", 'approvals_reviewer="auto_review"']
        else:
            a += ["-c", 'approval_policy="never"']
        if self.effort:
            a += ["-c", 'model_reasoning_effort="%s"' % self.effort]
        for p in images:
            a += ["-i", p]
        return a + ["-"]                 # 요청 글은 stdin 으로

    def turn(self, content):
        t0 = time.time()
        self.stopped = False
        text, images = self._prompt(content)
        self.record("user", {"role": "user", "content": content}, replay=True)
        emit({"type": "system", "subtype": "status", "status": "requesting", "session_id": self.sid})
        try:
            self.proc = subprocess.Popen(self._args(images), cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE)
        except OSError as e:
            return self._result(t0, "", "Codex CLI 를 띄우지 못했습니다: %s" % e, None)
        p = self.proc
        err_tail = []

        def pump_err():
            for raw in p.stderr:
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    err_tail.append(line)
                    del err_tail[:-30]
                    log(line)
        te = threading.Thread(target=pump_err, daemon=True)
        te.start()
        try:
            p.stdin.write(text.encode("utf-8"))
            p.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        st = {"last": "", "err": "", "usage": None, "open": {}, "todo": None, "turn": uuid.uuid4().hex[:8]}
        for raw in p.stdout:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            try:
                self._event(ev, st)
            except Exception as e:
                log("사건 처리 실패 %s: %s" % (ev.get("type"), e))
        rc = p.wait()
        te.join(timeout=2)
        self.proc = None
        for tid in list(st["open"]):                 # 끝나지 않은 채 남은 도구 호출 — 결과 없이 두지 않는다
            self.tool_result(tid, "(끝나기 전에 멈춤)", True)
        if self.stopped:
            self.record("user", {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]})
            return self._result(t0, st["last"], "", st["usage"])
        err = st["err"]
        if rc != 0 and not err:
            err = "Codex 가 오류로 끝났습니다(코드 %s)%s" % (rc, ": " + " / ".join(err_tail[-3:])[:600] if err_tail else "")
        self._result(t0, st["last"], err, st["usage"])

    def _event(self, ev, st):
        t = ev.get("type")
        if t == "thread.started":
            tid = ev.get("thread_id") or ""
            if tid and tid != self.thread:
                self.thread = tid
                self._save()
                self.init()                           # 스레드 id 를 서버에 알린다(터미널에서 이어 하는 명령에 쓴다)
            return
        if t == "turn.completed":
            st["usage"] = ev.get("usage") or {}
            return
        if t == "turn.failed":
            st["err"] = ((ev.get("error") or {}).get("message") or "Codex 턴 실패")[:3000]
            return
        if t == "error":
            st["err"] = (ev.get("message") or "Codex 오류")[:3000]
            return
        if t not in ("item.started", "item.updated", "item.completed"):
            return
        it = ev.get("item") or {}
        kind = it.get("type")
        tid = "cx_%s_%s" % (st["turn"], it.get("id") or uuid.uuid4().hex[:6])
        done = t == "item.completed"
        if kind == "agent_message":
            if done and it.get("text"):
                st["last"] = it["text"]
                self.assistant([{"type": "text", "text": it["text"]}], hold=True)
        elif kind == "reasoning":
            if done and it.get("text"):
                self.assistant([{"type": "thinking", "thinking": it["text"], "signature": ""}])
        elif kind == "command_execution":
            if tid not in st["open"]:
                st["open"][tid] = 1
                self.assistant([{"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": unwrap(it.get("command"))}}])
            if done:
                st["open"].pop(tid, None)
                code = it.get("exit_code")
                out = it.get("aggregated_output") or ""
                self.tool_result(tid, out if code in (0, None) else (out + "\n[exit %s]" % code).lstrip(), code not in (0, None))
        elif kind == "file_change":
            if done:
                lines = ["%s %s" % (c.get("kind") or "update", c.get("path") or "") for c in it.get("changes") or [] if isinstance(c, dict)]
                self.assistant([{"type": "tool_use", "id": tid, "name": "apply_patch", "input": {"changes": "\n".join(lines)}}])
                self.tool_result(tid, it.get("status") or "completed", it.get("status") == "failed")
        elif kind == "mcp_tool_call":
            if tid not in st["open"]:
                st["open"][tid] = 1
                self.assistant([{"type": "tool_use", "id": tid, "name": "mcp__%s__%s" % (it.get("server") or "mcp", it.get("tool") or "tool"),
                                 "input": it.get("arguments") if isinstance(it.get("arguments"), dict) else {}}])
            if done:
                st["open"].pop(tid, None)
                err = it.get("error") or {}
                res = it.get("result") or {}
                parts = [c.get("text") or "" for c in (res.get("content") or []) if isinstance(c, dict)] if isinstance(res, dict) else []
                self.tool_result(tid, (err.get("message") if isinstance(err, dict) and err else "\n".join(parts)) or it.get("status") or "",
                                 bool(err) or it.get("status") == "failed")
        elif kind == "web_search":
            if done:
                self.assistant([{"type": "tool_use", "id": tid, "name": "WebSearch", "input": {"query": it.get("query") or ""}}])
                self.tool_result(tid, "")
        elif kind == "todo_list":
            todos = [{"content": x.get("text") or "", "activeForm": x.get("text") or "", "status": "completed" if x.get("completed") else "pending"}
                     for x in it.get("items") or [] if isinstance(x, dict)]
            if todos and todos != st["todo"]:
                st["todo"] = todos
                tid += "_%d" % int(time.time() * 1000 % 100000)
                self.assistant([{"type": "tool_use", "id": tid, "name": "TodoWrite", "input": {"todos": todos}}])
                self.tool_result(tid, "ok")
        elif kind == "error":
            if it.get("severity") == "warning":
                log("warning: %s" % it.get("message"))
            elif done and it.get("message"):
                emit({"type": "system", "subtype": "error", "error": it["message"], "session_id": self.sid})

    def _result(self, t0, last, err, usage):
        u = usage or {}
        cached = int(u.get("cached_input_tokens") or 0)
        cu = {"input_tokens": max(0, int(u.get("input_tokens") or 0) - cached), "cache_read_input_tokens": cached,
              "cache_creation_input_tokens": int(u.get("cache_write_input_tokens") or 0),
              "output_tokens": int(u.get("output_tokens") or 0)} if u else None
        self.flush_hold(cu)                                   # 마지막 답 줄에 이 턴의 사용량을 붙여 기록한다
        name = self.model_name()
        mu = {}
        if cu:
            mu[name] = {"inputTokens": cu["input_tokens"], "outputTokens": cu["output_tokens"],
                        "cacheReadInputTokens": cu["cache_read_input_tokens"], "cacheCreationInputTokens": cu["cache_creation_input_tokens"]}
            if self.windows.get(name):
                mu[name]["contextWindow"] = self.windows[name]
        emit({"type": "result", "subtype": "error_during_execution" if err else "success", "is_error": bool(err),
              "duration_ms": int((time.time() - t0) * 1000), "num_turns": 1, "result": err or last, "session_id": self.sid,
              "total_cost_usd": 0, "usage": cu, "modelUsage": mu, "permission_denials": []})


def main():
    ap = argparse.ArgumentParser()
    for k in ("sid", "codex", "state", "projects"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--mode", default="bypassPermissions")
    ap.add_argument("--model", default="")
    ap.add_argument("--effort", default="")
    ap.add_argument("--add-dir", default="")       # 첨부 폴더 — 읽기는 모든 샌드박스에서 되므로 따로 넘기지 않는다
    Shim(ap.parse_args()).serve()


if __name__ == "__main__":
    main()
