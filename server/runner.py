"""세션마다 `claude -p --input-format stream-json --output-format stream-json …` 프로세스를 하나씩 띄워 조종한다.

규약(2026-12-06 CLI 2.1.337에서 실측):
- 우리 → CLI: {"type":"user",…}, {"type":"control_request","request":{"subtype":"initialize"|"interrupt"|"set_model"|"set_permission_mode"}}
- CLI → 우리: system(init·status·task_summary·post_turn_summary…), stream_event(부분 글자), assistant/user(완성 블록),
  control_request(can_use_tool — 권한·AskUserQuestion·ExitPlanMode), control_response, rate_limit_event, result(한 턴 끝)
- 권한 우회(bypassPermissions)에서도 AskUserQuestion 은 can_use_tool 로 묻는다(requires_user_interaction).

화면으로 가는 사건은 Hub 하나에 일련번호를 붙여 쌓고, SSE 연결이 그 번호 뒤부터 가져간다.
"""
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from collections import deque

from . import codexuse, config, engines, qwenuse, saferm, store, tasksync, transcript
from . import i18n

# Claude Code 가 요금제 한도에 걸렸을 때 쓰는 글(2.1.346: 「You've hit your limit · resets 3pm (Asia/Seoul)」 등)
LIMIT_RE = re.compile(r"hit your (?:\w+ )?limit|usage limit|limit reached|(?:session|weekly|5-hour|opus|sonnet) limit", re.I)

_NO_TR = {"d", "msg", "blk", "think", "partial_clear", "sess", "state", "hello", "qwen", "rate", "models", "commands", "init"}

# ---------------------------------------------------------------- 사건 허브

def _audit(msg):
    try:
        with open(os.path.join(config.DATA, "logs", "audit.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


class Hub:
    def __init__(self):
        self.cond = threading.Condition()
        self.seq = 0
        self.buf = deque(maxlen=8000)
        self.watch = {}       # 클라이언트 id → 보고 있는 세션 id
        self.seen = {}        # 클라이언트 id → 마지막으로 연결된 시각
        self.hooks = []       # 사건마다 부르는 함수(푸시 알림 등) — 발행을 막지 않게 밖에서 처리

    def publish(self, ev, sid=None):
        if ev.get("t") not in _NO_TR:            # 화면이 영어면 서버가 만든 알림 글도 영어로(server/i18n.py)
            for k in ("text", "note", "error", "reason"):
                if isinstance(ev.get(k), str):
                    ev[k] = i18n.tr(ev[k])
        with self.cond:
            self.seq += 1
            ev["seq"] = self.seq
            self.buf.append((self.seq, sid, json.dumps(ev, ensure_ascii=False)))
            self.cond.notify_all()
            seq = self.seq
        for fn in self.hooks:
            try:
                fn(ev)
            except Exception as e:
                print("hub hook", type(e).__name__, e, flush=True)
        return seq

    def collect(self, cid, last):
        """last 다음 사건 중 이 클라이언트에 줄 것. (사건들, 새 last, 다시 맞춤 필요?)"""
        watch = self.watch.get(cid)
        out = []
        resync = False
        with self.cond:   # 다른 스레드(턴·업무 지도 Qwen)가 publish하는 중에 돌면 deque가 바뀌었다는 오류가 났다
            buf, seq_now = list(self.buf), self.seq
        if buf and last < buf[0][0] - 1:
            resync = True
        for seq, sid, data in buf:
            if seq <= last:
                continue
            if sid is None or sid == watch:
                out.append(data)
        return out, seq_now, resync

    def watching(self, sid):
        now = time.time()
        return any(w == sid and now - self.seen.get(c, 0) < 60 for c, w in self.watch.items())


HUB = Hub()
RATE = {"five_hour": None, "seven_day": None, "ts": 0}
RATE_PATH = os.path.join(config.DATA, "rate.json")   # 다시 떠도 마지막 한도·초기화 시각을 바로 보이게


def load_rate():
    try:
        with open(RATE_PATH) as f:
            d = json.load(f)
        for k in RATE:
            if k in d:
                RATE[k] = d[k]
    except Exception:
        pass


def save_rate():
    try:
        tmp = RATE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(RATE, f)
        os.replace(tmp, RATE_PATH)
    except Exception:
        pass


def set_rate(info):
    """Claude Code 가 알려 준 한도(rate_limit_info) → RATE. 5시간·7일 창이 들어 있을 때만 True."""
    win = (info or {}).get("unifiedWindows") or {}
    if not (win.get("five_hour") or win.get("seven_day")):
        return False
    RATE["five_hour"] = win.get("five_hour")
    RATE["seven_day"] = win.get("seven_day")
    RATE["ts"] = time.time()
    save_rate()
    HUB.publish({"t": "rate", "rate": RATE})
    return True


def rate_stale(now=None):
    """한도 값이 없거나, 알고 있는 창이 모두 초기화 시각을 지났나(= 지금 값이 아님)."""
    now = now or time.time()
    wins = [w for w in (RATE.get("five_hour"), RATE.get("seven_day")) if w]
    return not wins or all((w.get("resetsAt") or 0) <= now for w in wins)


_rate_probe = threading.Lock()
LAST_PROBE = {}   # 마지막 확인 결과: ts · answered(답이 옴) · status(allowed·rejected…) · error — 한도 초기화 감지(server/sched.py)가 읽는다
LIMIT_HOOK = None  # app.main 이 sched.on_limit 을 넣어 준다: (sid, rate_limit_info, 결과 글) — 턴이 한도 때문에 끝났을 때


def probe_rate(timeout=60):
    """Claude 한도를 지금 확인한다 — 가장 싼 모델(Haiku)에 한 단어를 보내고, 응답에 딸려 오는 한도 값만 읽는다.
    한도는 Claude 가 응답할 때만 알 수 있어, Bridge 에서 Claude 를 아직 안 쓴 Mac(데스크톱 앱·터미널에서만 쓴 경우)은 칸이 비어 있다.
    도구 없음 · 대화 기록 안 남김. 돌려주는 것: (됐나, 못 했을 때 까닭)"""
    if not os.path.isfile(config.CLAUDE_BIN):
        return False, "Claude Code CLI를 찾지 못했습니다: %s" % (config.CLAUDE_BIN or "claude")
    if not _rate_probe.acquire(blocking=False):
        return False, "이미 확인하는 중입니다"
    try:
        args = [config.CLAUDE_BIN, "-p", "hi", "--model", "haiku", "--tools", "", "--no-session-persistence",
                "--output-format", "stream-json", "--verbose", "--system-prompt", "Reply with one word."]
        try:
            p = subprocess.Popen(args, cwd=config.DATA, env=backend_env("claude"), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            return False, "Claude Code CLI 실행 실패: %s" % e
        timer = threading.Timer(timeout, lambda: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
        timer.start()
        ok, why = False, ""
        lp = {"ts": time.time(), "answered": False, "status": "", "error": ""}
        try:
            for line in p.stdout:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if o.get("type") == "rate_limit_event":
                    ok = set_rate(o.get("rate_limit_info")) or ok
                    lp["status"] = (o.get("rate_limit_info") or {}).get("status") or lp["status"]
                elif o.get("type") == "result":
                    if o.get("is_error"):
                        why = str(o.get("result") or "")[:300]
                        lp["error"] = why or str(o.get("subtype") or "error")
                    else:
                        lp["answered"] = True
        finally:
            LAST_PROBE.clear()
            LAST_PROBE.update(lp)
            timer.cancel()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
        return ok, "" if ok else (why or "Claude 가 한도 값을 알려 주지 않았습니다(구독 계정이 아니면 값이 없습니다)")
    finally:
        _rate_probe.release()

# ---------------------------------------------------------------- 모델 목록
# 고르기 칸은 CLI가 initialize 응답으로 알려 주는 목록을 그대로 쓴다(이름·판 번호·설명·지원 effort 단계).
# CLI가 올라가면 목록도 따라 바뀐다 — 세션이 뜰 때마다 갱신하고, 서버가 뜰 때 오래됐으면 CLI를 잠깐 띄워 받아 둔다.

MODELS = []
_MODEL_KEYS = ("value", "resolvedModel", "displayName", "description", "overflow", "supportsEffort",
               "supportedEffortLevels", "supportsFastMode")


def _models_path():
    return os.path.join(config.DATA, "models.json")


def _cli_id():
    """지금 설정된 CLI 실행 파일(심볼릭 링크를 따라간 실제 파일) — CLI 를 올리면 바뀐다."""
    try:
        return os.path.realpath(config.CLAUDE_BIN) if config.CLAUDE_BIN else ""
    except OSError:
        return ""


def _resolved(lst):
    return {m.get("resolvedModel") or m.get("value") for m in lst or []}


def _saved_cli():
    try:
        with open(_models_path(), encoding="utf-8") as f:
            return json.load(f).get("cli") or ""
    except (OSError, ValueError):
        return ""


def set_models(lst, publish=True, save=True, src="session"):
    """src: probe(지금 설정된 CLI 에 직접 물음 — 늘 믿음) · session(세션 CLI 의 initialize) · file(저장본).
    CLI 를 올린 뒤에도 옛 판으로 떠 있던 세션이 다시 붙으면 옛 목록(새 모델이 빠진 것)을 알려 온다(12-25 Opus 5.6) —
    세션이 알려 준 목록이 지금 목록의 진부분집합이면 옛 CLI 로 보고 받지 않는다."""
    global MODELS
    new = [{k: m[k] for k in _MODEL_KEYS if m.get(k) is not None}
           for m in lst or [] if isinstance(m, dict) and m.get("value")]
    if not new:
        return
    if src == "session" and not MODELS:
        load_models()          # 서버가 막 떠서 저장본을 아직 안 읽었으면 먼저(다시 붙은 옛 세션이 빈자리를 차지하지 않게)
    if src == "session" and MODELS and _resolved(new) < _resolved(MODELS):
        return
    changed = new != MODELS
    MODELS = new
    if save:
        try:
            tmp = _models_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": time.time(), "models": new, "cli": _cli_id() if src == "probe" else _saved_cli()},
                          f, ensure_ascii=False)
            os.replace(tmp, _models_path())
        except OSError:
            pass
    if changed and publish:
        HUB.publish({"t": "models", "models": engines.claude_models(MODELS)})


def load_models():
    """저장해 둔 목록을 읽는다. 돌려주는 값 = 몇 초 묵었는지(없으면 None). CLI 를 바꿨으면 None(다시 물어야 함)."""
    try:
        with open(_models_path(), encoding="utf-8") as f:
            d = json.load(f)
        set_models(d.get("models"), publish=False, save=False, src="file")
        if (d.get("cli") or "") != _cli_id():
            return None
        return time.time() - float(d.get("ts") or 0)
    except (OSError, ValueError):
        return None


def probe_models(timeout=45):
    """CLI를 잠깐 띄워 initialize 응답의 모델 목록만 받는다 — 모델 호출 없음, 대화 기록도 남기지 않음."""
    args = [config.CLAUDE_BIN, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--no-session-persistence"]
    try:
        p = subprocess.Popen(args, cwd=config.DATA, env=backend_env("claude"), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        print("모델 목록 받기 실패:", e, flush=True)
        return False
    timer = threading.Timer(timeout, lambda: p.poll() is None and os.killpg(p.pid, signal.SIGKILL))
    timer.start()
    ok = False
    try:
        p.stdin.write((json.dumps({"type": "control_request", "request_id": "models-initialize",
                                   "request": {"subtype": "initialize", "hooks": None}}) + "\n").encode())
        p.stdin.flush()
        for line in p.stdout:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("type") == "control_response":
                body = (o.get("response") or {}).get("response") or {}
                if body.get("models"):
                    set_models(body["models"], src="probe")
                    ok = True
                break
    except Exception as e:
        print("모델 목록 받기 실패:", e, flush=True)
    finally:
        timer.cancel()
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
    print("모델 목록 %s(%d개)" % ("받음" if ok else "못 받음", len(MODELS)), flush=True)
    return ok


# Qwen4 effort: CLI는 --effort를 output_config.effort로 보내고 LiteLLM이 reasoning_effort로 바꿔 vLLM에 넘긴다.
# Qwen4가 받는 값은 low · high · xhigh(그 밖에 off — CLI로는 보낼 수 없음), 기본 high. medium은 400 오류로 턴이 깨지고
# max는 LiteLLM이 high로 낮춘다(12-07 실측) → 기본값 설정에서 물려받은 값도 가까운 단계로 바꿔 보낸다.
# → 모델마다 되는 단계는 engines.gateway_efforts(설정 · 관문에 물어 본 결과 · 예비 값), 바꾸기는 engines.cli_effort 가 맡는다.
# 심층·울트라 = 그 모델의 가장 높은 단계 + 검토(·갈래) — server/deep.py
# 「검토만」(읽기 전용) 권한 방식 — Bridge가 만든 방식(12-09 사용자 「검토만 하라는 질문에도 코딩을 같이 한다 … plan 같은 것」).
# CLI에는 dontAsk(묻지 않고 거절)로 띄우고, 편집 도구는 거부 목록으로 한 겹 더 막는다(프로젝트 설정의 허용 규칙보다 거부가 앞섬).
# 읽기·검색·읽기 전용 명령은 그대로 된다. 거부 목록·덧붙인 지시는 띄울 때만 들어가므로 이 방식으로/에서 바꾸면 다시 띄운다.
READONLY = "readonly"
READONLY_DENY = ["Edit", "Write", "MultiEdit", "NotebookEdit"]
READONLY_SYS = ("[Bridge 「검토만」 방식] 이 세션은 읽기 전용입니다. 파일을 만들거나 고치거나 지우지 않습니다 — 편집 도구는 막혀 있고, "
                "셸 명령도 읽기·조회·시험 실행만 씁니다(리다이렉트·sed -i·git commit 같은 변경 금지). "
                "요청이 수정처럼 보여도 고치지 말고 검토 의견·원인·고칠 위치와 방법(필요하면 diff 예시)을 답으로 제시합니다.")
# 「검토만」을 푼 뒤 첫 메시지에 붙인다 — 앞 대화의 읽기 전용 지시가 남아 있어 Claude가 계속 거절했다(12-09 시험)
READONLY_OFF_TAG = ("<bridge-readonly-off>[「검토만」(읽기 전용) 방식이 풀렸습니다 — 이제 파일을 고쳐도 됩니다]</bridge-readonly-off>\n")
READONLY_TAG = ("<bridge-readonly>[검토만 — 읽기 전용: 파일을 고치지 말고, 읽고 확인한 뒤 검토 의견과 수정 제안만 답하세요]</bridge-readonly>\n")


def cli_mode(mode):
    return "dontAsk" if mode == READONLY else (mode or "bypassPermissions")


HOLD_RESTART = set()   # 울트라 갈래가 도는 세션 — 서버 스레드라 재시작하면 끊기므로 예약 재시작을 미룬다


# 모델마다 맥락 한도(CLI 결과 modelUsage.contextWindow에서 배움) — Bridge에서 아직 응답이 없던 세션도 %를 보이게
CTX_WIN = {"claude-opus-5-5": 1000000}   # 12-07 CLI 2.1.337 실측


def _ctx_path():
    return os.path.join(config.DATA, "ctx_windows.json")


def load_ctx_windows():
    try:
        with open(_ctx_path(), encoding="utf-8") as f:
            CTX_WIN.update({k: int(v) for k, v in json.load(f).items()})
    except (OSError, ValueError):
        pass


def learn_ctx_window(model, n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return
    if not model or n <= 0 or CTX_WIN.get(model) == n:
        return
    CTX_WIN[model] = n
    try:
        tmp = _ctx_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(CTX_WIN, f)
        os.replace(tmp, _ctx_path())
    except OSError:
        pass


def gateway_ctx_window(model):
    """관문 모델의 맥락 한도: 설정(BRIDGE_QWEN_CTX) → 관문이 알려 준 값(/v1/models 의 max_input_tokens) → 모름(0)."""
    return config.QWEN_CTX.get(model or "") or config.QWEN_CTX.get("*") or qwenuse.ctx_window(model) or 0


_probing = threading.Lock()
_cli_try = {"cli": "", "t": 0.0}     # 받기에 실패했으면 같은 CLI 는 10분 뒤에 다시


def refresh_models_if_cli_changed():
    """설정된 CLI 실행 파일이 목록을 받은 때와 다르면(자동 업데이트로 링크가 바뀜) 다시 묻는다."""
    cur = _cli_id()
    if not cur or cur == _saved_cli() or not os.path.exists(cur):
        return False
    if _cli_try["cli"] == cur and time.time() - _cli_try["t"] < 600:
        return False
    if not _probing.acquire(blocking=False):
        return False
    try:
        _cli_try.update(cli=cur, t=time.time())
        print("CLI 가 바뀜 → 모델 목록 다시 받기:", cur, flush=True)
        return probe_models()
    finally:
        _probing.release()


def refresh_models_if_stale(max_age=6 * 3600):
    load_ctx_windows()
    age = load_models()
    if age is None or age > max_age:
        probe_models()


# ---------------------------------------------------------------- 실행 환경

_ENV = None
_DROP_PREFIX = ("CLAUDE", "ANTHROPIC", "MCP_", "CCD_", "TERM_SESSION", "ITERM", "TMUX", "VSCODE", "CURSOR_")
_DROP = {"PS1", "PS2", "PROMPT", "RPROMPT", "SHLVL", "PWD", "OLDPWD", "_", "TERM", "COLORTERM", "LINES", "COLUMNS",
         "BRIDGE_HOST", "BRIDGE_PORT", "BRIDGE_DATA", "BRIDGE_WEB"}


def base_env():
    """사용자 로그인 셸의 환경(PATH·conda·nvm 등)을 한 번 받아 둔다 — Bash 도구가 터미널과 같은 명령을 찾게."""
    global _ENV
    if _ENV is not None:
        return dict(_ENV)
    env = {}
    try:
        mini = {"HOME": config.HOME, "USER": os.environ.get("USER") or os.path.basename(config.HOME), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "LANG": "ko_KR.UTF-8"}
        r = subprocess.run(["/bin/zsh", "-lic", 'printf "\\n__BRIDGE_ENV__\\n"; env -0'], capture_output=True,
                           timeout=20, stdin=subprocess.DEVNULL, env=mini)
        data = r.stdout.split(b"\n__BRIDGE_ENV__\n", 1)
        if len(data) == 2:
            for kv in data[1].decode("utf-8", "replace").split("\0"):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    env[k] = v
    except Exception as e:
        print("login env capture failed:", e, flush=True)
    env = {k: v for k, v in env.items() if not k.startswith(_DROP_PREFIX) and k not in _DROP}
    env.setdefault("HOME", config.HOME)
    env.setdefault("USER", os.environ.get("USER") or os.path.basename(config.HOME))
    env.setdefault("LANG", "ko_KR.UTF-8")
    path = env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin").split(":")
    for extra in (os.path.join(config.HOME, ".local/bin"), "/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin"):
        if extra not in path:
            path.insert(0, extra)
    env["PATH"] = ":".join(path)
    _ENV = env
    return dict(env)


def backend_env(backend, model=None):
    env = base_env()
    # 데스크톱 앱이 켜 주는 것과 같은 기능 스위치
    env["CLAUDE_CODE_ENABLE_ASK_USER_QUESTION_TOOL"] = "true"
    env["MCP_CONNECTION_NONBLOCKING"] = "true"
    env["CLAUDE_CODE_EAGER_FLUSH"] = "1"
    env["BRIDGE_SESSION"] = "1"
    if backend == "qwen":
        key = config.read_key(config.QWEN_KEY_FILE)
        m = engines.model_for({"backend": "qwen", "model": model or ""})     # 관문에 등록한 모델 가운데 이 세션이 고른 것
        env.update({
            "ANTHROPIC_BASE_URL": config.QWEN_BASE_URL,
            "ANTHROPIC_AUTH_TOKEN": key,
            "ANTHROPIC_MODEL": m,
            "ANTHROPIC_SMALL_FAST_MODEL": m,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": m,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": m,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": m,
            "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",   # vLLM 접두사 캐시 보호(claude-qwen4 와 같음)
            "CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY": "1",
        })
        # CLI는 모르는 모델을 1M 창으로 보고 그 근처에서야 자동 압축한다 → 서버 맥락이 더 작으면 압축 전에 400이 난다.
        # 정해 둔 한도(BRIDGE_QWEN_CTX 등)가 있으면 그 크기에서 압축하게 알려 준다(CLI 최솟값 100000).
        win = gateway_ctx_window(m)
        if win >= 100000:
            env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(win)
    return env


# ---------------------------------------------------------------- 붙잡이(holder) 하나 = tmux 안의 claude
# 12-07 사용자 「Bridge 시스템이 종료되거나 대화세션이 이유없이 종료되면 작업중이던 claude cli도 프로세스가 종료 … tmux 상에서」
# → claude 를 서버의 자식(파이프)이 아니라 tmux 세션 안의 server/holder.py 가 붙잡고, 서버와는 파일(in/out.jsonl)로 주고받는다.

HOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "holder.py")
CODEX_SHIM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "codexshim.py")


def _pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def tmux(*args, timeout=10):
    return subprocess.run([config.TMUX_BIN, "-L", config.TMUX_SOCKET, "-f", "/dev/null", *args],
                          capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)


class Held:
    """subprocess.Popen 대신 — 실행 폴더의 pid.json·rc 로 살아 있는지 보고, in.jsonl 에 덧붙여 보낸다."""

    def __init__(self, rundir):
        self.dir = rundir
        self.inp = os.path.join(rundir, "in.jsonl")
        self.outp = os.path.join(rundir, "out.jsonl")
        meta = _read_json(os.path.join(rundir, "pid.json")) or {}
        self.pid = int(meta.get("claude") or 0)
        self.holder = int(meta.get("holder") or 0)
        self.spec = _read_json(os.path.join(rundir, "spec.json")) or {}
        self.returncode = None
        self._fd = None

    @property
    def tmux_name(self):
        return self.spec.get("tmux") or ""

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        try:
            with open(os.path.join(self.dir, "rc")) as f:
                self.returncode = int(f.read().strip() or -1)
                return self.returncode
        except (OSError, ValueError):
            pass
        if not _pid_alive(self.pid) and not _pid_alive(self.holder):
            self.returncode = -1        # 붙잡이째 죽음(rc 를 못 남김)
            return self.returncode
        return None

    def wait(self, timeout=None):
        t0 = time.time()
        while self.poll() is None:
            if timeout is not None and time.time() - t0 > timeout:
                raise subprocess.TimeoutExpired("holder", timeout)
            time.sleep(0.1)
        return self.returncode

    def write(self, data):
        if self._fd is None:
            self._fd = os.open(self.inp, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        mv = memoryview(data)
        while mv:
            n = os.write(self._fd, mv)
            mv = mv[n:]

    def close_input(self):
        self.write(b'{"type": "bridge_close"}\n')

    def detach(self):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


def launch_holder(sid, args, cwd, env, errlog, what="Claude Code"):
    """실행 폴더를 만들고 tmux 세션(없으면 분리된 프로세스) 안에 붙잡이를 띄운 뒤 claude pid 가 나올 때까지 기다린다."""
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-%03d" % (int(time.time() * 1000) % 1000)
    rundir = os.path.join(config.RUNS, "%s.%s" % (sid, stamp))
    os.makedirs(rundir, mode=0o700)
    name = "b-%s-%s" % (sid[:8], stamp[-10:].replace("-", ""))
    _write_json(os.path.join(rundir, "spec.json"),
                {"sid": sid, "args": args, "cwd": cwd, "env": env, "errlog": errlog, "tmux": name if config.TMUX_BIN else ""})
    for fn in ("in.jsonl", "out.jsonl"):
        open(os.path.join(rundir, fn), "ab").close()
    py = sys.executable
    if config.TMUX_BIN:
        r = tmux("new-session", "-d", "-s", name, "-x", "200", "-y", "50", "-c", cwd,
                 shlex.join([py, "-I", HOLDER, rundir]))
        if r.returncode != 0:
            raise RuntimeError("tmux 세션을 띄우지 못했습니다: %s" % (r.stderr or r.stdout).strip()[:300])
    else:
        subprocess.Popen([py, "-I", HOLDER, rundir], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    t0 = time.time()
    while time.time() - t0 < 15:
        if os.path.exists(os.path.join(rundir, "pid.json")):
            return Held(rundir)
        if os.path.exists(os.path.join(rundir, "rc")):
            break
        time.sleep(0.05)
    try:
        why = open(os.path.join(rundir, "holder.log")).read().strip().splitlines()[-1]
    except (OSError, IndexError):
        why = "15초 안에 시작하지 못함"
    raise RuntimeError("%s 를 띄우지 못했습니다: %s" % (what, why))


# ---------------------------------------------------------------- 실행 하나

class Run:
    def __init__(self, sid):
        self.sid = sid
        self.proc = None
        self.state = "stopped"          # stopped | starting | idle | busy | error
        self.wlock = threading.Lock()
        self.pending = {}               # 권한·질문 요청 id → 정보
        self.partial = {}               # (mid, idx) → {"type","text","name","n"}
        self.cur_mid = None
        self.cur_model = ""             # 지금 받고 있는 응답의 모델(message_start)
        self.unechoed = 0
        self.turn_active = False
        self.turn_started = 0.0
        self.last_activity = time.time()
        self.activity = ""
        self.init = {}
        self.commands = []
        self.err_tail = deque(maxlen=80)
        self.stopping = False
        self.run_cost = 0.0
        self.exit_info = ""
        self._delta_t = {}
        self._delta_buf = {}
        self._ctl_seq = 0
        self.model_now = ""
        self.relaunch = False           # 「검토만」으로/에서 바꿈 — 이번 턴이 끝나면 내리고 다음 메시지에서 새 설정으로 띄움
        self.relaunch_why = ""          # 내릴 때 남길 까닭(비면 권한 방식)
        self.started_at = 0.0           # 이 서버가 Claude Code를 띄운 시각(다시 붙은 것은 0) — MCP 설정 변경 뒤 다시 시작 판단
        self.silent = False             # 다시 붙을 때 이미 처리했던 줄을 조용히 다시 읽는 중(화면 사건·기록 갱신 없음)
        self._off = 0                   # out.jsonl 에서 처리한 위치
        self._off_t = 0.0
        self.limit_info = None          # 이번 턴에 Claude Code 가 「한도 막힘(rejected)」을 알렸나(rate_limit_info)
        self.limit_msg = ""             # 이번 턴에 한도 오류 글(가짜 assistant 응답)이 왔나

    def _pub(self, ev, sid=None):
        if self.silent:
            return 0
        return HUB.publish(ev, sid)

    # ---- 공개 상태
    def summary(self):
        st, ex = self.state, self.exit_info
        if st == "stopped" and not ex and not self.alive():
            st, ex = _interrupted(self.sid, st, ex)
        return {
            "state": st,
            "pending": len(self.pending),
            "activity": i18n.tr(self.activity),
            "turn_started": self.turn_started if self.state == "busy" else 0,
            "queued": max(0, self.unechoed - (1 if self.turn_active else 0)),
            "exit_info": i18n.tr(ex),
            "model_now": self.model_now,
            "pid": self.proc.pid if self.proc and self.proc.poll() is None else None,
        }

    def snapshot(self):
        """화면이 세션을 열 때: 진행 중인 부분 글자·대기 중인 요청·init 정보.

        seq 이하의 부분 글자(d) 사건은 이 스냅숏에 이미 들어 있다 — 화면은 seq 이후 것만 이어 붙인다.
        아직 내보내지 않은 버퍼 글자는 빼 둔다(곧 seq 뒤 사건으로 온다)."""
        with HUB.cond:
            seq = HUB.seq
            parts = []
            for (mid, idx), p in sorted(self.partial.items(), key=lambda kv: (kv[1].get("t0", 0))):
                d = {"mid": mid, "idx": idx, **{k: v for k, v in p.items() if k != "t0"}}
                pend = self._delta_buf.get((mid, idx), "")
                if pend and d.get("type") != "tool_use" and d.get("text", "").endswith(pend):
                    d["text"] = d["text"][: len(d["text"]) - len(pend)]
                parts.append(d)
            # summary()의 pending(개수)이 목록을 덮지 않게 목록을 뒤에 둔다
            return {**self.summary(), "seq": seq, "partial": parts, "pending": list(self.pending.values()),
                    "commands": self.commands, "init": self.init}

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    # ---- 시작·종료
    def start(self):
        if self.alive():
            return
        s = store.session(self.sid)
        if not s:
            raise RuntimeError("세션이 없습니다")
        proj = store.project(s.get("project")) if s.get("project") else None
        cwd = s.get("cwd") or (proj["path"] if proj else config.HOME)
        if not os.path.isdir(cwd):
            raise RuntimeError("작업 폴더가 없습니다: %s" % cwd)
        updir = os.path.join(config.DATA, "uploads", self.sid)
        os.makedirs(updir, exist_ok=True)
        self.relaunch = False
        self.relaunch_why = ""
        self.started_at = time.time()
        eff = engines.cli_effort(s)         # 그 모델이 받는 단계로(없는 단계는 가까운 것, Bridge가 만든 심층·울트라는 가장 높은 단계)
        if engines.kind(s.get("backend")) == "codex":
            # Codex CLI 는 붙잡이 안에서 server/codexshim.py 가 대신 돌린다 — Claude Code 와 같은 줄 형식으로 주고받는다
            ok, why = engines.codex_ready()
            if not ok:
                raise RuntimeError(why)
            args = [sys.executable, "-I", CODEX_SHIM, "--sid", self.sid, "--codex", config.CODEX_BIN,
                    "--state", os.path.join(config.DATA, "codex", self.sid + ".json"),
                    "--projects", config.CLAUDE_PROJECTS, "--mode", s.get("mode") or "bypassPermissions",
                    "--add-dir", updir]
            if s.get("model"):
                args += ["--model", s["model"]]
            if eff:
                args += ["--effort", eff]
        else:
            args = [config.CLAUDE_BIN, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                    "--verbose", "--include-partial-messages", "--replay-user-messages",
                    "--permission-prompt-tool", "stdio", "--allow-dangerously-skip-permissions",
                    "--permission-mode", cli_mode(s.get("mode")),
                    "--add-dir", updir]
            if s.get("mode") == READONLY:
                args += ["--disallowedTools", *READONLY_DENY, "--append-system-prompt", READONLY_SYS]
            has_tx = bool(transcript.find(self.sid, cwd))
            if s.get("started") or has_tx:
                args += ["--resume", self.sid, *transcript.rewind_args(self.sid, cwd)]   # 앞 지점으로 되돌렸으면 거기서부터
            else:
                args += ["--session-id", self.sid]
                if s.get("worktree"):
                    args += ["--worktree", s["worktree"]]
            if engines.is_claude(s) and s.get("model"):
                args += ["--model", s["model"]]
            if eff:
                args += ["--effort", eff]
        env = backend_env(s.get("backend"), s.get("model"))
        logf = os.path.join(config.DATA, "logs", "sessions")
        os.makedirs(logf, exist_ok=True)
        self.err_tail.clear()
        self.exit_info = ""
        self.stopping = False
        self.pending.clear()
        self.partial.clear()
        self.unechoed = 0
        self.turn_active = False
        self.run_cost = 0.0
        self.state = "starting"
        codex = engines.kind(s.get("backend")) == "codex"
        self.activity = "Codex 시작 중" if codex else "Claude Code 시작 중"
        errlog = os.path.join(logf, self.sid + ".log")
        try:
            self.proc = launch_holder(self.sid, args, cwd, env, errlog, "Codex" if codex else "Claude Code")
        except Exception:
            self.state = "error"
            self.activity = ""
            raise
        self._off = 0
        self._off_t = 0.0
        self._ctl_seq = 0
        store.update_session(self.sid, started=True, interrupted="")
        self._errlog = open(errlog, "a", encoding="utf-8")
        self._errlog.write("\n==== %s start pid=%d tmux=%s %s\n" % (time.strftime("%F %T"), self.proc.pid,
                                                                    self.proc.tmux_name or "-",
                                                                    " ".join(a if " " not in a else repr(a) for a in args)))
        self._errlog.flush()
        threading.Thread(target=self._follow, args=(self.proc, 0), daemon=True).start()
        self._ctl("initialize", {"hooks": None})
        self.publish_sess()

    def adopt(self, held):
        """서버가 다시 떴을 때 — 아직 살아 있는(또는 서버가 없는 동안 끝난) 붙잡이에 다시 붙는다.
        out.jsonl 을 처음부터 조용히 다시 읽어 상태(돌던 턴·대기 중인 권한 카드·부분 글자)를 되살리고,
        지난번에 처리한 위치 뒤부터는 평소처럼 처리한다."""
        b = _read_json(os.path.join(held.dir, "bridge.json")) or {}
        done = int(b.get("off") or 0)
        sent_users, answered = 0, set()
        try:
            with open(held.inp, "rb") as f:
                for line in f:
                    if line.startswith(b'{"type": "user"'):
                        sent_users += 1
                    elif line.startswith(b'{"type": "control_response"'):
                        try:
                            answered.add(json.loads(line)["response"]["request_id"])
                        except Exception:
                            pass
        except OSError:
            pass
        self.proc = held
        self.err_tail.clear()
        self.exit_info = ""
        self.stopping = False
        self.pending.clear()
        self.partial.clear()
        self.unechoed = sent_users
        self.turn_active = False
        self.run_cost = 0.0
        self.state = "starting"
        self.activity = ""
        self._ctl_seq = int(time.time()) % 1000000 * 10
        self._answered = answered
        self.turn_started = float(b.get("turn_started") or 0)
        self.last_activity = time.time()
        self._errlog = open(held.spec.get("errlog") or os.path.join(held.dir, "err.log"), "a", encoding="utf-8")
        self._errlog.write("==== %s 다시 붙음(서버 재시작) pid=%d\n" % (time.strftime("%F %T"), held.pid))
        self._errlog.flush()
        store.update_session(self.sid, interrupted="")
        threading.Thread(target=self._follow, args=(held, done, True), daemon=True).start()

    def _adopted(self):
        """조용히 다시 읽기를 마친 순간 — 이미 답한 권한 요청을 빼고 상태를 정한다."""
        for rid in list(self.pending):
            if rid in getattr(self, "_answered", ()):
                self.pending.pop(rid, None)
        self._answered = set()
        if self.state != "starting" or self.init:
            self.state = "busy" if (self.turn_active or self.unechoed or self.pending) else "idle"
        if self.state == "busy" and not self.activity:
            self.activity = "작업 중(서버 재시작 뒤 다시 붙음)"
        if self.state != "busy":
            self.turn_started = 0
        elif not self.turn_started:
            self.turn_started = time.time()
        print("다시 붙음 %s: %s, 권한 대기 %d" % (self.sid[:8], self.state, len(self.pending)), flush=True)
        self.publish_sess()

    def stop(self, why="사용자가 끔"):
        p = self.proc
        if not p or p.poll() is not None:
            self.state = "stopped"
            self.publish_sess()
            return
        self.stopping = True
        self.exit_info = why
        try:
            p.close_input()
        except Exception:
            pass

        def reap():
            try:
                p.wait(timeout=6)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(timeout=5)
                except Exception:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except Exception:
                        pass
        threading.Thread(target=reap, daemon=True).start()

    def kill(self):
        p = self.proc
        if p and p.poll() is None:
            self.stopping = True
            self.exit_info = "강제 종료"
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass

    # ---- 쓰기
    def _write(self, obj):
        if not self.alive():
            raise RuntimeError("프로세스가 없습니다")
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self.wlock:
            self.proc.write(data)

    def _ctl(self, subtype, extra=None):
        self._ctl_seq += 1
        rid = "bridge-%d-%s" % (self._ctl_seq, subtype)
        req = {"subtype": subtype}
        if extra:
            req.update(extra)
        self._write({"type": "control_request", "request_id": rid, "request": req})
        return rid

    def _effort_stale(self):
        """떠 있는 관문 세션의 CLI 가 지금 정해지는 값과 다른 effort 로 떠 있나 — 모델이 받는 단계를 새로 알게 됐을 때
        (bridge models --probe · 설정 변경). 그대로 두면 안 받는 단계를 계속 보내 답마다 400 으로 깨진다."""
        try:
            s = store.session(self.sid) or {}
            if engines.kind(s.get("backend")) != "gateway":
                return False
            args = (getattr(self.proc, "spec", None) or {}).get("args") or []
            if not args:
                return False
            cur = args[args.index("--effort") + 1] if "--effort" in args else ""
            return cur != engines.cli_effort(s)
        except Exception:
            return False

    def send_user(self, content):
        if self.alive() and self.state == "idle" and not self.unechoed and self._effort_stale():
            self.stop("생각 세기 설정이 바뀜 — 새 설정으로 다시 시작")
            t0 = time.time()
            while self.alive() and time.time() - t0 < 12:
                time.sleep(0.1)
        if not self.alive():
            self.start()
        self._write({"type": "user", "message": {"role": "user", "content": content},
                     "parent_tool_use_id": None, "session_id": self.sid})
        self.unechoed += 1
        if self.state != "busy":
            self.turn_started = time.time()
        # 새 턴을 보냈으면 지난 「한도에 걸려 멈춤」 표시를 지운다 — 예전엔 한도 없이 끝난 턴이 나와야만 지워져,
        # 한도가 풀린 뒤 긴 턴이 도는 내내 안내 띠가 남았다(12-25). 아직 막혀 있으면 이번 턴 결과가 다시 표시한다.
        if (store.session(self.sid) or {}).get("limit_hit"):
            store.update_session(self.sid, limit_hit=None, limit_reset=None)
        self.state = "busy"
        self.last_activity = time.time()
        if not self.activity or self.activity.startswith(("Claude Code 시작", "Codex 시작")):
            self.activity = "요청 보냄"
        self.publish_sess()

    def interrupt(self):
        if self.alive():
            self._ctl("interrupt")
            self.activity = "중단 요청"
            self.publish_sess()

    def set_mode(self, mode):
        if self.alive():
            self._ctl("set_permission_mode", {"mode": cli_mode(mode)})

    def set_model(self, model):
        if self.alive():
            self._ctl("set_model", {"model": model or "default"})

    def respond(self, rid, behavior, updated_input=None, message="", permissions=None, interrupt=False):
        info = self.pending.pop(rid, None)
        if info is None:
            raise KeyError("이미 처리된 요청입니다")
        if behavior == "allow":
            resp = {"behavior": "allow", "updatedInput": updated_input if updated_input is not None else info["input"]}
            if permissions:
                resp["updatedPermissions"] = permissions
        else:
            resp = {"behavior": "deny", "message": message or "사용자가 거부했습니다"}
            if interrupt:
                resp["interrupt"] = True
        self._write({"type": "control_response",
                     "response": {"subtype": "success", "request_id": rid, "response": resp}})
        self._pub({"t": "perm_done", "sid": self.sid, "rid": rid, "behavior": behavior}, self.sid)
        self.publish_sess()

    # ---- 읽기
    def _follow(self, held, done, adopting=False):
        """out.jsonl 을 따라 읽는다. done(바이트)까지는 이미 처리했던 줄 — 조용히 다시 읽어 상태만 되살린다."""
        self.silent = done > 0
        if adopting and not self.silent:
            self._adopted()
        off = 0
        buf = b""
        f = open(held.outp, "rb")
        while True:
            rc = held.poll()
            chunk = f.read(1 << 16)
            if chunk:
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    off += len(raw) + 1
                    self._off = off             # 먼저 옮겨 둔다 — _line 안에서 저장하는 위치에 이 줄이 들어가게
                    line = raw.decode("utf-8", "replace").strip()
                    if line:
                        self._line(line)
                    if self.silent and off >= done:
                        self.silent = False
                        self._adopted()
                    elif not self.silent:
                        self._save_off()
                continue
            if self.silent:                  # 기억한 위치가 파일보다 뒤(있을 수 없지만) — 여기서 다시 붙음
                self.silent = False
                self._adopted()
            if rc is not None:
                break
            time.sleep(0.04)
        f.close()
        self._save_off(force=True)
        self._on_exit(held, rc)

    def _save_off(self, force=False):
        now = time.time()
        if not force and now - self._off_t < 1.0:
            return
        self._off_t = now
        p = self.proc
        if not isinstance(p, Held) or not os.path.isdir(p.dir):
            return
        try:
            _write_json(os.path.join(p.dir, "bridge.json"), {"off": self._off, "turn_started": self.turn_started})
        except OSError:
            pass

    def _line(self, line):
        try:
            o = json.loads(line)
        except Exception:
            self.err_tail.append(line[:500])
            return
        try:
            self._handle(o)
        except Exception as e:  # 한 줄의 처리 오류로 읽기가 멈추지 않게
            print("handle error", self.sid, e, flush=True)
            import traceback
            traceback.print_exc()
        if not self.silent and o.get("type") in ("result", "control_request", "user"):
            self._save_off(force=True)

    def _err_from_log(self, n=12):
        """이번 실행의 stderr 마지막 몇 줄(붙잡이가 세션 기록에 「ERR 」로 남김)."""
        p = self.proc
        path = (p.spec.get("errlog") if isinstance(p, Held) else "") or ""
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - 200000))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return []
        out = []
        for ln in reversed(lines):
            if ln.startswith("==== ") and " start pid=" in ln:
                break
            if ln.startswith("ERR "):
                out.append(ln[4:])
        return list(reversed(out))[-n:]

    def _on_exit(self, proc, rc):
        if proc is not self.proc:
            return
        for rid in list(self.pending):
            self._pub({"t": "perm_done", "sid": self.sid, "rid": rid, "behavior": "gone"}, self.sid)
        self.pending.clear()
        self._flush_deltas()
        self.partial.clear()
        self._pub({"t": "partial_clear", "sid": self.sid}, self.sid)
        was_busy = self.state == "busy"
        if self.stopping or rc == 0:
            self.state = "stopped"
            if was_busy and not self.stopping:
                self.exit_info = "턴 도중 프로세스가 끝남"
        else:
            self.state = "error"
            tail = "\n".join((list(self.err_tail) + self._err_from_log())[-12:])
            self.exit_info = "종료 코드 %s%s" % (rc, ("\n" + tail) if tail else "")
        self.activity = ""
        self.turn_active = False
        self.unechoed = 0
        try:
            self._errlog.write("==== %s exit rc=%s\n" % (time.strftime("%F %T"), rc))
            self._errlog.close()
        except Exception:
            pass
        if isinstance(proc, Held):
            proc.detach()
            shutil.rmtree(proc.dir, ignore_errors=True)
        self.publish_sess(why="error" if self.state == "error" else None)

    def _flush_deltas(self, key=None):
        with HUB.cond:   # 스냅숏과 엇갈리지 않게(버퍼 비우기 + 사건 번호 매기기를 한 번에)
            keys = [key] if key else list(self._delta_buf.keys())
            for k in keys:
                buf = self._delta_buf.pop(k, None)
                if not buf:
                    continue
                mid, idx = k
                p = self.partial.get(k, {})
                ev = {"t": "d", "sid": self.sid, "mid": mid, "idx": idx, "kind": p.get("type")}
                if p.get("type") == "tool_use":
                    ev["n"] = p.get("n", 0)
                else:
                    ev["text"] = buf
                self._pub(ev, self.sid)
                self._delta_t[k] = time.time()

    def _handle(self, o):
        t = o.get("type")
        self.last_activity = time.time()
        if t == "stream_event":
            self._stream(o)
            return
        if t != "control_request":
            self._flush_deltas()
        if t == "system":
            st = o.get("subtype")
            if st == "init":
                self.init = {k: o.get(k) for k in ("cwd", "model", "permissionMode", "tools", "mcp_servers",
                                                   "slash_commands", "claude_code_version", "apiKeySource")}
                self.model_now = o.get("model") or ""
                s = store.session(self.sid)
                if s and o.get("cwd") and o.get("cwd") != s.get("cwd"):
                    store.update_session(self.sid, cwd=o["cwd"])
                if s and o.get("codex_thread") and o.get("codex_thread") != s.get("codex_thread"):
                    store.update_session(self.sid, codex_thread=o["codex_thread"])
                if self.state == "starting":
                    self.state = "busy" if self.unechoed else "idle"
                    self.activity = "" if self.state == "idle" else self.activity
                self._pub({"t": "init", "sid": self.sid, "init": self.init}, self.sid)
                self.publish_sess()
            elif st == "status":
                if o.get("status") == "requesting":
                    self.activity = "모델에 요청 중"
                    self.publish_sess(quiet=True)
                elif o.get("status") == "compacting":
                    # 맥락이 자동 압축 기준(이 계정 약 37만 토큰)에 닿으면 Claude Code가 먼저 대화를 요약한다(보통 1~2분).
                    # 그동안 보낸 메시지는 기다린다 — 까닭이 화면에 보이게.
                    if not self.activity.startswith("대화 압축 중"):
                        self.compact_t = time.time()
                    n = o.get("compact_output_chars") or 0
                    self.activity = "대화 압축 중(맥락 정리 · 보통 1~2분)" + (" · 요약 %d자" % n if n else "")
                    self.publish_sess(quiet=True)
                elif o.get("compact_result") and self.activity.startswith("대화 압축 중"):
                    secs = int(time.time() - getattr(self, "compact_t", time.time()))
                    self.activity = "압축 끝(%d초) — 이어서 처리" % secs if o.get("compact_result") == "success" else "압축 실패 — 이어서 처리"
                    self.publish_sess(quiet=True)
            elif st == "thinking_tokens":
                self._pub({"t": "think", "sid": self.sid, "n": o.get("estimated_tokens")}, self.sid)
            elif st == "task_summary":
                if o.get("detail"):
                    self.activity = o["detail"]
                    self.publish_sess(quiet=True)
            elif st == "post_turn_summary":
                store.update_session(self.sid, summary=o.get("status_detail") or "",
                                     needs_action=o.get("needs_action") or "",
                                     status_category=o.get("status_category") or "")
                self.publish_sess(quiet=True)
            elif st == "compact_boundary":
                m = transcript.norm_entry(o)
                if m:
                    self._pub({"t": "msg", "sid": self.sid, "msg": m}, self.sid)
            elif st in ("api_error", "error", "api_retry"):
                txt = o.get("error") or o.get("content") or o.get("message") or st
                self._pub({"t": "note", "sid": self.sid, "level": "warn", "text": str(txt)[:1500]}, self.sid)
            return
        if t in ("assistant", "user"):
            m = transcript.norm_entry(o)
            if t == "user" and o.get("isReplay") and self._is_prompt(o):
                # --replay-user-messages: 우리가 보낸 사용자 글이 처리되기 시작함
                if self.unechoed > 0:
                    self.unechoed -= 1
                self.turn_active = True
                if m:
                    m["echo"] = True
            if t == "assistant":
                mid = (o.get("message") or {}).get("id")
                if o.get("error") == "rate_limit" or o.get("isApiErrorMessage"):
                    txt = " ".join(b.get("text") or "" for b in (o.get("message") or {}).get("content") or [] if isinstance(b, dict))
                    if o.get("error") == "rate_limit" or LIMIT_RE.search(txt):
                        self.limit_msg = txt[:300] or "rate_limit"
                self._drop_partial(mid, m)
                self._note_usage(o)
                if m and not m.get("ptu"):
                    for b in m["blocks"]:
                        if b["type"] == "tool_use":
                            self.activity = tool_label(b["name"], b.get("input") or {})
                    self.publish_sess(quiet=True)
            if m:
                self._pub({"t": "msg", "sid": self.sid, "msg": m}, self.sid)
            return
        if t == "result":
            self._on_result(o)
            return
        if t == "control_request":
            self._on_control(o)
            return
        if t == "control_cancel_request":
            rid = o.get("request_id")
            if self.pending.pop(rid, None) is not None:
                self._pub({"t": "perm_done", "sid": self.sid, "rid": rid, "behavior": "cancelled"}, self.sid)
                self.publish_sess()
            return
        if t == "control_response":
            r = o.get("response") or {}
            rid = r.get("request_id", "")
            body = r.get("response") or {}
            if rid.endswith("-initialize") and isinstance(body, dict):
                self.commands = [{"name": c.get("name"), "description": (c.get("description") or "")[:200],
                                  "hint": c.get("argumentHint") or ""} for c in body.get("commands") or []]
                self._pub({"t": "commands", "sid": self.sid, "commands": self.commands}, self.sid)
                if engines.is_claude(store.session(self.sid)) and body.get("models"):
                    set_models(body["models"])
            if r.get("subtype") == "error":
                self._pub({"t": "note", "sid": self.sid, "level": "warn",
                             "text": "제어 요청 실패: %s" % r.get("error")}, self.sid)
            return
        if t == "rate_limit_event":
            if not self.silent:         # 다시 붙으며 다시 읽는 옛 값으로 덮지 않는다
                set_rate(o.get("rate_limit_info"))
                info = o.get("rate_limit_info") or {}
                if info.get("status") == "rejected" and not info.get("isUsingOverage"):
                    self.limit_info = info
            return

    @staticmethod
    def _is_prompt(o):
        c = (o.get("message") or {}).get("content")
        if isinstance(c, str):
            return True
        if isinstance(c, list):
            return not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)
        return False

    def _note_usage(self, o):
        if o.get("parent_tool_use_id"):
            return
        u = (o.get("message") or {}).get("usage") or {}
        ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
        model = (o.get("message") or {}).get("model")
        if ctx:
            store.update_session(self.sid, ctx_tokens=ctx, **({"ctx_model": model} if model else {}))
        if model:
            self.model_now = model

    def _note_final_usage(self, u, ptu):
        """응답 끝(message_delta)의 usage. 관문(LiteLLM → vLLM)은 입력 토큰 수를 응답 맨 앞이 아니라 여기에만 싣는다 —
        앞쪽 값(assistant 줄의 usage)은 0 이라 그것만 읽으면 맥락 크기가 비어 보인다(12-16 사내 게이트웨이 실측)."""
        if self.silent:                 # 다시 붙으며 다시 읽는 줄은 이미 셌다
            return
        cached = (u.get("cache_read_input_tokens") or 0)
        ctx = (u.get("input_tokens") or 0) + cached + (u.get("cache_creation_input_tokens") or 0)
        model = self.cur_model or self.model_now
        s = store.session(self.sid) or {}
        if engines.kind(s.get("backend")) == "gateway":
            qwenuse.note(model or engines.model_for(s), ctx, u.get("output_tokens") or 0, cached)
        if ctx and not ptu and ctx != s.get("ctx_tokens"):
            store.update_session(self.sid, ctx_tokens=ctx, **({"ctx_model": model} if model else {}))
            self.publish_sess(quiet=True)

    def _drop_partial(self, mid, m):
        if not mid or not m:
            return
        types = [b["type"] for b in m["blocks"]]
        for (pm, idx), p in sorted(self.partial.items(), key=lambda kv: kv[0][1]):
            if pm == mid and p.get("done") and p.get("type") in types:
                self.partial.pop((pm, idx), None)
                self._delta_buf.pop((pm, idx), None)
                types.remove(p["type"])

    def _stream(self, o):
        ev = o.get("event") or {}
        et = ev.get("type")
        ptu = o.get("parent_tool_use_id")
        if et == "message_start":
            self.cur_mid = (ev.get("message") or {}).get("id")
            self.cur_model = (ev.get("message") or {}).get("model") or ""
            return
        if et == "message_delta":
            self._note_final_usage(ev.get("usage") or {}, ptu)
            return
        mid = self.cur_mid
        if et == "content_block_start":
            idx = ev.get("index", 0)
            cb = ev.get("content_block") or {}
            ty = cb.get("type")
            if ty in ("redacted_thinking",):
                ty = "thinking"
            if ty == "server_tool_use":
                ty = "tool_use"
            p = {"type": ty, "text": cb.get("text") or cb.get("thinking") or "", "name": cb.get("name"),
                 "id": cb.get("id"), "n": 0, "t0": time.time(), "ptu": ptu}
            self.partial[(mid, idx)] = p
            if ty == "tool_use" and not ptu:
                self.activity = tool_label(cb.get("name") or "", {}) + " 준비"
            self._pub({"t": "blk", "sid": self.sid, "mid": mid, "idx": idx, "type": ty, "name": cb.get("name"),
                         "id": cb.get("id"), "ptu": ptu}, self.sid)
        elif et == "content_block_delta":
            idx = ev.get("index", 0)
            d = ev.get("delta") or {}
            key = (mid, idx)
            p = self.partial.get(key)
            if not p:
                return
            dt = d.get("type")
            if dt == "text_delta":
                chunk = d.get("text", "")
            elif dt == "thinking_delta":
                chunk = d.get("thinking", "")
            elif dt == "input_json_delta":
                chunk = d.get("partial_json", "")
                p["n"] += len(chunk)
                self._delta_buf[key] = self._delta_buf.get(key, "") + " "
                if time.time() - self._delta_t.get(key, 0) > 0.4:
                    self._flush_deltas(key)
                return
            else:
                return
            if not chunk:
                return
            with HUB.cond:
                p["text"] += chunk
                self._delta_buf[key] = self._delta_buf.get(key, "") + chunk
            if time.time() - self._delta_t.get(key, 0) > 0.07 or len(self._delta_buf[key]) > 600:
                self._flush_deltas(key)
        elif et == "content_block_stop":
            idx = ev.get("index", 0)
            key = (mid, idx)
            self._flush_deltas(key)
            if key in self.partial:
                self.partial[key]["done"] = True

    def _on_control(self, o):
        rid = o.get("request_id")
        req = o.get("request") or {}
        st = req.get("subtype")
        if st == "can_use_tool":
            tool = req.get("tool_name") or ""
            kind = "question" if tool == "AskUserQuestion" else "plan" if tool == "ExitPlanMode" else "tool"
            info = {"rid": rid, "kind": kind, "tool": tool, "input": req.get("input") or {},
                    "suggestions": req.get("permission_suggestions") or [], "description": req.get("description") or "",
                    "blocked_path": req.get("blocked_path"), "tool_use_id": req.get("tool_use_id"), "ts": time.time(),
                    "reason": req.get("decision_reason") or "", "reason_type": req.get("decision_reason_type") or ""}
            if kind == "tool" and not self.silent and self._auto_allow(rid, info):
                return
            self.pending[rid] = info
            self.activity = "응답 기다림: " + ("질문" if kind == "question" else "계획 승인" if kind == "plan" else tool)
            self._pub({"t": "perm", "sid": self.sid, "req": info}, self.sid)
            self.publish_sess(why="ask")
            return
        # 훅·SDK MCP 는 쓰지 않는다 — 모르는 요청은 오류로 돌려 CLI가 기다리지 않게
        if self.silent:                 # 그때 이미 답했다
            return
        try:
            self._write({"type": "control_response",
                         "response": {"subtype": "error", "request_id": rid, "error": "bridge: 지원하지 않는 요청 %s" % st}})
        except Exception:
            pass

    def _auto_allow(self, rid, info):
        """「모두 허용」 세션에서 CLI가 따로 묻는 도구 권한 요청을 Bridge가 대신 허용한다.

        CLI는 bypassPermissions에서도 안전 확인(decision_reason_type = safetyCheck — `bash -c '… rm …'`, `rm $(…)`,
        .git·설정 파일 쓰기 등)은 따로 묻고, 이것은 허용 규칙으로 끌 수 없다. 그래서 여기서 답한다.
        - 설정 auto_allow_bypass(기본 켬): 모두 허용. 단 rm 대상이 / · ~ · $HOME · /Users 처럼 뿌리 경로를 글자 그대로
          가리키면(saferm.catastrophic) 카드로 묻는다.
        - 그것을 끄면 예전처럼 auto_safe_rm: /tmp·프로젝트 폴더 안 고정 경로의 rm 만(saferm.check).
        질문(AskUserQuestion)·계획 승인(ExitPlanMode)은 여기로 오지 않는다(kind != tool)."""
        try:
            s = store.session(self.sid) or {}
            if (s.get("mode") or "bypassPermissions") != "bypassPermissions":
                return False
            st = store.settings()
            cmd = info["input"].get("command") if info["tool"] == "Bash" else None
            if st.get("auto_allow_bypass") is not False:
                bad = saferm.catastrophic(cmd) if cmd else None
                if bad:
                    info["auto_why"] = bad             # 묻게 되면 카드에 「자동 허용하지 않은 까닭」으로 보인다
                    return False
                if cmd:
                    why = saferm.rm_parts(str(cmd)) or " ".join(str(cmd).split())[:160]
                else:
                    why = "%s %s" % (info["tool"], info["input"].get("file_path") or info["input"].get("path") or "")
                    why = why.strip()[:160]
                tag = "bypass"
            else:
                if (info["tool"] != "Bash" or info["reason_type"] != "safetyCheck" or not saferm.REASON.search(info["reason"])
                        or st.get("auto_safe_rm") is False):
                    return False
                proj = store.project(s.get("project")) or {}
                ok, why = saferm.check(cmd, s.get("cwd") or proj.get("path") or "", proj.get("path") or "")
                info["auto_why"] = why
                if not ok:
                    return False
                tag = "safe-rm"
            self._write({"type": "control_response",
                         "response": {"subtype": "success", "request_id": rid,
                                      "response": {"behavior": "allow", "updatedInput": info["input"]}}})
            _audit("auto-allow %s %s %s [%s] %s" % (self.sid, info["tool"], tag, info["reason_type"] or "-", why))
            self._pub({"t": "perm_auto", "sid": self.sid, "tool_use_id": info["tool_use_id"], "why": why}, self.sid)
            return True
        except Exception:
            traceback.print_exc()
            return False

    def _on_result(self, o):
        self._flush_deltas()
        self.turn_active = False
        cost = o.get("total_cost_usd") or 0.0
        add = max(0.0, cost - self.run_cost)
        self.run_cost = cost
        s = store.session(self.sid) or {}
        upd = {"turns": (s.get("turns") or 0) + 1, "updated": time.time()}
        if engines.is_claude(s):       # 관문 모델·Codex 는 CLI 가 셈한 값이 실제 요금이 아니다
            upd["cost"] = round((s.get("cost") or 0.0) + add, 6)
        # 맥락 한도: CLI가 결과의 modelUsage에 모델마다 contextWindow를 알려 준다(Opus 5.5 = 1M 등)
        mu = o.get("modelUsage") or {}
        gateway = engines.kind(s.get("backend")) == "gateway"
        if engines.kind(s.get("backend")) == "codex" and not self.silent:
            codexuse.poke()             # Codex 가 방금 제 기록에 한도 값을 적었다 — 아래 상태 줄을 바로 고친다
        main = mu.get(self.model_now) or (max(mu.values(), key=lambda v: v.get("inputTokens", 0) + v.get("cacheReadInputTokens", 0))
                                           if mu else None)
        if gateway:
            # 관문 모델은 CLI 가 한도를 모른다(모르는 모델에는 100만을 적어 준다 — 그대로 쓰면 맥락 %가 실제보다 훨씬 낮다).
            # 설정(BRIDGE_QWEN_CTX, *= 가능) → 관문이 알려 준 입력 한도 순으로 채우고, 둘 다 없으면 한도 없이 토큰 수만 보인다.
            upd["ctx_window"] = gateway_ctx_window(self.model_now or engines.model_for(s))
        else:
            for k, v in mu.items():
                if isinstance(v, dict) and v.get("contextWindow"):
                    learn_ctx_window(k, v["contextWindow"])
            if isinstance(main, dict) and main.get("contextWindow"):
                upd["ctx_window"] = int(main["contextWindow"])
        # 한도에 걸려 끝난 턴인가(server/sched.py 이어 하기) — 아니면 지난번 「한도에 걸려 멈춤」 표시를 지운다
        is_err0 = bool(o.get("is_error")) or (o.get("subtype") not in (None, "success"))
        res_txt = str(o.get("result") or "")
        limited = bool(self.limit_msg) or (is_err0 and (self.limit_info is not None or bool(LIMIT_RE.search(res_txt[:500]))))
        if not limited and s.get("limit_hit"):
            upd["limit_hit"], upd["limit_reset"] = None, None
        upd["turn_end"] = "limit" if limited else "error" if is_err0 else "ok"     # 페르소나 자동 선택이 턴 끝을 가릴 때(server/autopick.py)
        if not self.silent:             # 다시 붙으며 다시 읽는 결과는 이미 셌다
            if not HUB.watching(self.sid):
                upd["unread"] = True
            store.update_session(self.sid, **upd)
            tasksync.on_turn(self.sid, upd["turns"])   # 업무 지도: 첫 턴이면 자리 정하기, 연결돼 있으면 진행 동기화(뒤에서)
        is_err = bool(o.get("is_error")) or (o.get("subtype") not in (None, "success"))
        self._pub({"t": "result", "sid": self.sid, "is_error": is_err, "subtype": o.get("subtype"),
                     "result": (o.get("result") or "")[:4000] if is_err else "",
                     "duration_ms": o.get("duration_ms"), "cost": add if engines.is_claude(s) else None,
                     "usage": o.get("usage"), "num_turns": o.get("num_turns"),
                     "denials": o.get("permission_denials") or []}, self.sid)
        if self.unechoed > 0:
            self.state = "busy"
        else:
            self.state = "idle"
            self.activity = ""
            self.turn_started = 0
        self.partial.clear()
        self.publish_sess(why="error" if is_err else "done")
        # 한도에 걸려 끝난 턴 → 초기화 뒤 이어 하기 예약(server/sched.py, 설정 auto_resume)
        info, lmsg = self.limit_info, self.limit_msg
        self.limit_info, self.limit_msg = None, ""
        if limited and not self.silent and LIMIT_HOOK:
            threading.Thread(target=LIMIT_HOOK, args=(self.sid, info, lmsg or res_txt[:300]), daemon=True).start()
        # 심층·울트라: 사용자 요청 턴이 끝나면(뒤에 줄 선 메시지가 없을 때) 자동 검토를 한 번 보낸다
        if not self.silent and self.unechoed == 0 and s.get("review_due"):
            store.update_session(self.sid, review_due=False)
            if not is_err and s.get("backend") == "qwen" and (s.get("effort") or "") in ("deep", "ultra"):
                threading.Timer(0.3, self._send_review).start()
        if not self.silent and self.relaunch and self.unechoed == 0:
            threading.Timer(1.0, self._relaunch_if_idle).start()

    def _relaunch_if_idle(self):
        if self.relaunch and self.alive() and self.state == "idle" and not self.unechoed:
            self.relaunch = False
            self.stop(self.relaunch_why or "권한 방식 바뀜 — 다음 메시지에서 새 방식으로 다시 시작")

    def _send_review(self):
        from . import deep
        if self.unechoed or self.state == "busy" or not self.alive():
            return
        self.activity = "심층: 자동 검토"
        self.send_user(deep.review_content((store.session(self.sid) or {}).get("mode") == READONLY))

    def publish_sess(self, why=None, quiet=False):
        self._pub({"t": "sess", "sid": self.sid, "run": self.summary(), "sess": public_session(self.sid),
                     "why": why, "quiet": quiet})


def tool_label(name, inp):
    short = {
        "Bash": lambda i: "명령 실행: " + (i.get("description") or i.get("command") or "")[:60],
        "Read": lambda i: "읽기: " + os.path.basename(i.get("file_path") or ""),
        "Edit": lambda i: "고치기: " + os.path.basename(i.get("file_path") or ""),
        "MultiEdit": lambda i: "고치기: " + os.path.basename(i.get("file_path") or ""),
        "Write": lambda i: "쓰기: " + os.path.basename(i.get("file_path") or ""),
        "Grep": lambda i: "찾기: " + (i.get("pattern") or "")[:40],
        "Glob": lambda i: "파일 찾기: " + (i.get("pattern") or "")[:40],
        "WebSearch": lambda i: "웹 검색: " + (i.get("query") or "")[:40],
        "WebFetch": lambda i: "웹 읽기",
        "Task": lambda i: "하위 에이전트: " + (i.get("description") or "")[:40],
        "Agent": lambda i: "하위 에이전트: " + (i.get("description") or "")[:40],
    }
    f = short.get(name)
    try:
        return f(inp) if f else name
    except Exception:
        return name


# ---------------------------------------------------------------- 실행 관리

RUNS = {}
_runs_lock = threading.Lock()


def get_run(sid, create=True):
    with _runs_lock:
        r = RUNS.get(sid)
        if r is None and create:
            r = RUNS[sid] = Run(sid)
        return r


def activity_of(sid):
    """정리(server/tidy.py)가 묻는다: 이 세션이 지금 작업 중("busy")·켜져 있거나 응답 대기("alive")·아니면 ""."""
    r = RUNS.get(sid)
    if not r:
        return ""
    if r.state in ("busy", "starting") or r.turn_active:
        return "busy"
    return "alive" if (r.alive() or r.pending) else ""


def public_session(sid):
    s = store.session(sid)
    if not s:
        return None
    d = dict(s)
    if engines.kind(s.get("backend")) == "gateway":
        d["ctx_window"] = gateway_ctx_window(engines.model_for(s))
    if (s.get("autopick") or {}).get("note"):
        d["autopick"] = dict(s["autopick"], note=i18n.tr(s["autopick"]["note"]))
    r = RUNS.get(sid)
    if r:
        d["run"] = r.summary()
    else:
        st, ex = _interrupted(sid, "stopped", "")
        d["run"] = {"state": st, "pending": 0, "activity": "", "turn_started": 0,
                    "queued": 0, "exit_info": i18n.tr(ex), "model_now": "", "pid": None}
    return d


def _interrupted(sid, st, ex):
    """서버가 턴 도중에 내려가 끊긴 세션은 다음에 보낼 때까지 「멈춤」으로 보여 준다(아무 말 없이 조용해지지 않게)."""
    s = store.session(sid) or {}
    return ("error", s["interrupted"]) if s.get("interrupted") else (st, ex)


def _mark_interrupted(sid, why):
    if store.session(sid):
        store.update_session(sid, interrupted="%s(%s) — 다시 보내면 이어집니다" % (why, time.strftime("%m-%d %H:%M")))


_caff = None


def reaper():
    """조용한 프로세스 내리기 + 작업 중에는 Mac이 잠들지 않게(caffeinate)."""
    global _caff
    while True:
        time.sleep(5)
        try:
            idle_s = max(5, int(store.settings().get("idle_minutes") or 30)) * 60
            busy = False
            active = False
            for r in list(RUNS.values()):
                if r.state == "busy" or r.state == "starting":
                    busy = True
                if r.alive() and (r.state in ("busy", "starting") or r.pending or r.turn_active):
                    active = True
                if r.alive() and r.state == "idle" and not r.pending and time.time() - r.last_activity > idle_s:
                    r.stop("쉼 %d분 — 자동으로 내림(대화는 남음)" % (idle_s // 60))
            if busy and (_caff is None or _caff.poll() is not None):
                _caff = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
            elif not busy and _caff is not None and _caff.poll() is None:
                _caff.terminate()
                _caff = None
            # claude 는 tmux 안의 붙잡이가 살려 두므로 서버가 다시 떠도 턴이 끊기지 않는다(12-07) — 기다리지 않고 처리.
            restart_if_requested()
        except Exception as e:
            print("reaper error", e, flush=True)


def restart_if_requested():
    """deploy_mac.sh restart 가 Bridge 안(세션의 Bash·웹 터미널)에서 불려 남긴 요청을, 돌고 있는 턴이 없을 때 처리한다.
    restart = launchctl kickstart -k(같은 plist, 실패해도 launchd가 KeepAlive로 되살림),
    reload  = plist가 바뀜 → bootout 후 bootstrap(이 서버와 다른 세션의 도우미 셸이 한다)."""
    if not config.LAUNCHD_LABEL or not os.path.exists(config.RESTART_REQUEST) or HOLD_RESTART:
        return False
    try:
        with open(config.RESTART_REQUEST) as f:
            mode = (f.read().split() or ["restart"])[0]
        os.remove(config.RESTART_REQUEST)
    except OSError:
        return False
    import shlex
    dom = "gui/%d" % os.getuid()
    job = shlex.quote(dom + "/" + config.LAUNCHD_LABEL)
    if mode == "reload":
        plist = shlex.quote(os.path.join(config.HOME, "Library", "LaunchAgents", config.LAUNCHD_LABEL + ".plist"))
        script = ("sleep 1; launchctl bootout {job}; i=0; "
                  "while launchctl print {job} >/dev/null 2>&1 && [ $i -lt 15 ]; do sleep 1; i=$((i+1)); done; "
                  "launchctl bootstrap {dom} {plist} || {{ sleep 3; launchctl bootstrap {dom} {plist}; }} && rm -f {pend}"
                  ).format(job=job, dom=dom, plist=plist, pend=shlex.quote(os.path.join(config.DATA, "plist.pending")))
    else:
        script = "sleep 1; launchctl kickstart -k %s" % job
    print("재시작 요청(%s) 처리 — 돌고 있는 턴 없음" % mode, flush=True)
    log = open(os.path.join(config.DATA, "logs", "server.log"), "a")
    subprocess.Popen(["/bin/sh", "-c", script], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                     start_new_session=True, close_fds=True)
    return True


def stop_all():
    """서버가 내려갈 때 — 붙잡이(tmux) 안의 claude 는 그대로 둔다. 다시 뜬 서버가 adopt_all()로 이어서 붙는다."""
    for r in list(RUNS.values()):
        if isinstance(r.proc, Held):
            r.proc.detach()
    if _caff is not None and _caff.poll() is None:
        _caff.terminate()


def adopt_all():
    """서버가 뜰 때: 실행 폴더(~/bridge-data/runs/*)의 붙잡이에 다시 붙는다. 세션이 지워졌으면 끄고 치운다.
    돌려주는 값 = 다시 붙은 claude pid 집합."""
    pids = set()
    try:
        names = sorted(os.listdir(config.RUNS))
    except OSError:
        return pids
    by_sid = {}
    for n in names:
        d = os.path.join(config.RUNS, n)
        if not os.path.isdir(d):
            continue
        sid = n.split(".", 1)[0]
        h = Held(d)
        if not h.pid:              # 시작하다 만 폴더
            if h.poll() is not None or time.time() - os.path.getmtime(d) > 60:
                shutil.rmtree(d, ignore_errors=True)
            continue
        by_sid.setdefault(sid, []).append(h)
    for sid, hs in by_sid.items():
        *old, h = hs               # 같은 세션의 실행이 둘이면 가장 새것만 — 나머지는 끈다
        for o in old:
            if o.poll() is None:
                try:
                    os.killpg(o.pid, signal.SIGTERM)
                except Exception:
                    pass
            shutil.rmtree(o.dir, ignore_errors=True)
        if not store.session(sid):
            if h.poll() is None:
                try:
                    os.killpg(h.pid, signal.SIGTERM)
                except Exception:
                    pass
            shutil.rmtree(h.dir, ignore_errors=True)
            continue
        get_run(sid).adopt(h)
        if h.poll() is None:
            pids.update((h.pid, h.holder))
    if by_sid:
        print("붙잡이 %d개에 다시 붙음(살아 있는 claude %d개)" % (len(by_sid), len(pids) // 2), flush=True)
    return pids


def reap_orphans():
    """서버가 뜰 때: 먼저 붙잡이에 다시 붙고(adopt_all), 그 밖에 남은 claude 프로세스(예전 파이프 방식의 고아 —
    서버가 죽어 권한 응답을 기다리며 멈춰 있는 것)만 정리한다(같은 세션이 둘로 도는 것 방지)."""
    keep = adopt_all()
    mark = "--add-dir " + os.path.join(config.DATA, "uploads") + os.sep
    try:
        out = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,ppid=,command="], capture_output=True, text=True,
                             timeout=10).stdout
    except Exception:
        return 0
    n = 0
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit():
            continue
        pid, ppid, cmd = int(parts[0]), int(parts[1]) if parts[1].isdigit() else 0, parts[2]
        if pid == os.getpid() or pid in keep or ppid in keep or mark not in cmd or "--input-format stream-json" not in cmd:
            continue
        if HOLDER in cmd:
            continue
        sid = cmd.split(mark, 1)[1].split(None, 1)[0].rstrip("/")   # --add-dir …/uploads/<세션 id>
        if get_run(sid, create=False) and get_run(sid).alive():
            continue           # 다시 붙은 세션(예: 붙잡이 pid 기록이 늦음)
        _mark_interrupted(sid, "서버가 다시 시작되면서 턴이 끊겼습니다")
        try:
            os.killpg(pid, signal.SIGTERM)      # start_new_session=True 라 프로세스 묶음 id == pid
        except Exception:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                continue
        n += 1
    if n:
        print("고아 CLI 프로세스 %d개를 정리했습니다" % n, flush=True)
    return n
