"""오늘의 진행 현황 — 오늘 움직인 대화 세션들을 읽고 세션마다 「어디까지 왔나 · 사용자가 정할 것 · 남은 일」을 정리한다.

기본은 로컬 Qwen4(gpu2), Qwen4를 쓸 수 없거나 사용자가 Claude를 고르면 Claude.
Claude는 Messages API(`ant auth login` 로그인 또는 API 키 파일, 크레딧 결제)를 먼저 부르고, 크레딧 부족·인증 실패·연결 실패 등으로
API가 안 되면 `claude -p`(구독 로그인·도구 없음·CLAUDE.md 안 읽음)로 넘어간다.

읽는 양을 줄이는 방법:
  · 대화 파일 목록(index): 파일마다 사람 글이 시작하는 위치·시각, 마지막 글 시각, 마지막 글이 끝난 위치를 기억한다.
    파일이 늘어나면 늘어난 부분만 읽는다(처음 한 번만 전체).
  · 세션 상태: 세션마다 모델이 정리한 상태(JSON)와 「여기까지 읽음」 위치를 저장한다. 다시 돌릴 때 새 글이 없으면 모델을
    부르지 않고, 있으면 「지금까지의 상태 + 새로 오간 대화」만 넘겨 상태를 고친다. 끝낸 일은 새로 끝난 것만 받아 날짜를 붙여 쌓는다.
  · 전체 정리: 세션 상태들만 모아 한 번 더 부른다(입력이 같으면 다시 부르지 않음).
  · 오늘 처음 보는 세션은 오늘 대화 전부 + 그 앞 맥락(앞선 질의 목록·직전 답 끝·대화 흐름 요약이 있으면 그것)만 넘긴다.
  · Bridge 밖에서 프로그램이 띄운 대화(entrypoint sdk-*)는 자동 실행으로 보고 뺀다. 임시 폴더 대화도 뺀다.
자료: ~/bridge-data/digest/{index.json, sessions/<sid>.json, overall.json}, 진행은 사건 {"t": "digest", …}.
"""
import concurrent.futures
import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.request

from . import config, i18n, kofix, store, sumup, taskconv, tasksync

DIR = os.path.join(config.DATA, "digest")
SESS_DIR = os.path.join(DIR, "sessions")
INDEX_FILE = os.path.join(DIR, "index.json")
OVERALL_FILE = os.path.join(DIR, "overall.json")
CLAUDE_MODEL = os.environ.get("BRIDGE_DIGEST_CLAUDE_MODEL", "sonnet")        # claude -p(구독)로 넘어갈 때
API_MODEL = os.environ.get("BRIDGE_DIGEST_API_MODEL", "claude-opus-5-5")      # Messages API. 비우면 API를 쓰지 않음
API_EFFORT = os.environ.get("BRIDGE_DIGEST_API_EFFORT", "medium")
API_KEY_FILE = os.path.expanduser(os.environ.get("BRIDGE_ANTHROPIC_KEY", ""))   # API 키 파일(있으면 ant 로그인보다 먼저)
API_URL = os.environ.get("BRIDGE_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")
ANT_BIN = os.path.expanduser(os.environ.get("BRIDGE_ANT", "") or shutil.which("ant") or "/opt/homebrew/bin/ant")
API_HOLD = 1800              # 인증·크레딧 같은 고칠 때까지 안 풀리는 실패는 이만큼(초) 다시 시도하지 않는다
CHUNK_CHARS = 40000          # 한 번에 넘기는 새 대화 글자 수(넘치면 나눠서 차례로 접는다)
Q_MAX, A_HEAD, A_TAIL, LAST_TAIL = 3000, 600, 2400, 6000
WORKERS = 4
KEEP_DAYS = 10
RANGES = ("today", "24h", "3d")
PUBLISH = None               # app.main이 HUB.publish를 넣어 준다

_idx = None                  # 경로 → 목록 기록
_idx_lock = threading.Lock()
_run_lock = threading.Lock()
_running = None              # 진행 상태(한 번에 하나)
_dirty = False

STATUS = ("waiting", "doing", "blocked", "done")
_WANT = re.compile(rb'"type":\s*"(?:user|assistant|custom-title)"')   # 이 줄만 JSON으로 읽는다(빠르게)

SYSTEM_FOLD = """너는 사용자가 동시에 돌리는 여러 개발 대화 세션의 진행 상황을 추적하는 비서다. 사용자는 여러 세션을 오가느라
각 세션이 어디까지 왔는지, 자기가 무엇을 정해 줘야 다음으로 넘어가는지 놓치기 쉽다.
한 세션(사용자와 AI 코딩 도우미 Claude 또는 Qwen의 대화)의 「지금까지의 상태」와 그 뒤에 새로 오간 대화를 받는다.
새 대화까지 반영해 상태를 갱신한다. 지금까지의 상태가 없으면 받은 대화만으로 새로 만든다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"topic": "이 세션이 다루는 일 — 짧은 제목(25자 안팎)",
 "goal": "사용자가 이 세션에서 이루려는 것 한 문장",
 "status": "waiting | doing | blocked | done 가운데 하나",
 "now": "가장 최근 상태 1~2문장 — 무엇을 끝냈고 지금 어디에 멈춰 있는지",
 "done_new": ["새 대화에서 새로 끝난 일(지금까지의 상태의 done에 이미 있는 것은 적지 않는다)"],
 "decisions": [{"q": "사용자가 정하거나 답해야 할 것", "options": ["도우미가 내놓은 선택지(없으면 빈 배열)"], "why": "정하지 않으면 무엇이 멈추는지"}],
 "next": ["앞으로 남은 일 — 할 순서대로, 끝난 것은 빼고 최대 6개"],
 "issues": ["알려 둘 문제·위험·확인이 필요한 것(없으면 빈 배열)"]}

status 고르는 법:
- waiting: 도우미의 마지막 답이 사용자에게 묻거나, 고르게 하거나, 허락·확인을 구하며 끝났고 그 뒤 사용자 답이 없다. 또는 사용자 결정 대기라고 적었다.
- doing: 작업이 이어지는 중이거나, 할 일이 정해져 있어 사용자의 결정 없이 바로 이어 갈 수 있다.
- blocked: 오류·외부 요인(서버 꺼짐, 권한, 자원 부족 등)으로 막혀 진행하지 못한다.
- done: 사용자가 요청한 일이 끝났고 남은 일이 없거나 사용자가 마무리했다.
규칙:
- 기록에 있는 것만 쓴다. 추측하지 않는다.
- decisions에는 사용자가 실제로 정해야 하는 것만 넣는다(최대 5개). 사용자가 이미 답한 질문, 도우미 혼자 결정할 수 있는 것은 빼고, 지금까지의 상태에 있던 것이라도 새 대화에서 풀렸으면 뺀다.
- 도우미가 물은 뒤에 사용자가 새 요청·지시를 보냈으면 그 질문은 답한 것으로 보고 decisions에서 뺀다(새 요청이 곧 답이다).
- 「다음 할 일을 알려 주세요」처럼 열린 질문으로 끝나고 그 뒤 사용자 글이 없으면 decisions에 「다음 작업 지시」로 적는다.
- 사용자가 직접 말한 「대기」「보류」「나중에」도 decisions나 next에 남긴다."""

SYSTEM_OVERALL = """너는 사용자가 동시에 돌리는 여러 개발 대화 세션을 한눈에 정리해 주는 비서다.
세션마다 정리된 상태(상태·지금·결정할 것·남은 일·문제)와 실시간 표시(권한 요청 대기·작업 중 등)를 받는다.
사용자가 지금 무엇부터 봐야 하는지 알려 준다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"headline": "전체 상황 2~3문장 — 몇 개 세션이 사용자 결정을 기다리고, 무엇이 진행 중이고, 무엇이 끝났는지",
 "priorities": [{"s": "세션 표시(s1 등)", "what": "사용자가 할 일 — 정할 것·답할 것·확인할 것", "why": "왜 먼저인지 한 줄"}]}
- priorities는 최대 7개, 급한 순. 사용자 결정·답을 기다려 멈춘 세션(특히 권한·질문 카드가 떠 있는 세션)을 먼저,
  막힌 세션, 결정 없이도 이어 갈 수 있는 세션 순. 끝난 세션은 넣지 않는다.
- priorities의 s에는 받은 세션 표시(s1 등)를 그대로 쓴다. 하지만 headline·what·why 글에는 s1 같은 표시를 쓰지 말고
  세션의 「주제」로 부른다(사용자는 s1이 무엇인지 모른다).
- 받은 정보에 없는 일을 지어내지 않는다."""


class QwenDown(Exception):
    pass


def _pub(ev):
    if PUBLISH:
        try:
            PUBLISH(ev)
        except Exception:
            pass


def _load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _epoch(ts):
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def _hm(ep):
    return time.strftime("%m-%d %H:%M", time.localtime(ep)) if ep else ""


def since_of(rng):
    now = time.time()
    mid = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
    if rng == "24h":
        return now - 86400
    if rng == "3d":
        return mid - 2 * 86400
    return mid


# ======================================================================== 대화 파일 목록

def _index():
    global _idx
    if _idx is None:
        _idx = _load_json(INDEX_FILE, {}) or {}
    return _idx


def _save_index():
    global _dirty
    with _idx_lock:
        if not _dirty:
            return
        cut = time.time() - KEEP_DAYS * 86400
        data = {p: r for p, r in _index().items() if (r.get("mtime") or 0) >= cut}
        _dirty = False
    _save_json(INDEX_FILE, data)


def _index_file(path):
    """파일 목록 기록을 최신으로 — 늘어난 부분만 읽는다."""
    global _dirty
    st = os.stat(path)
    with _idx_lock:
        rec = _index().get(path)
    if rec and rec["size"] == st.st_size:
        return rec
    if not rec or st.st_size < rec["size"]:
        rec = {"size": 0, "mtime": 0, "entry": "", "cwd": "", "title": "", "turns": [], "last_ts": 0.0, "last_end": 0}
    else:
        rec = dict(rec, turns=list(rec["turns"]))
    with open(path, "rb") as f:
        f.seek(rec["size"])
        data = f.read(st.st_size - rec["size"])
    cut = data.rfind(b"\n")
    if cut < 0:
        return rec            # 아직 끝나지 않은 줄 하나뿐
    data = data[:cut + 1]
    off = rec["size"]
    for raw in data.split(b"\n")[:-1]:
        pos = off
        off += len(raw) + 1
        if not raw.strip():
            continue
        want = bool(_WANT.search(raw)) or not rec["entry"] or not rec["cwd"]
        if not want:
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if not rec["entry"] and d.get("entrypoint"):
            rec["entry"] = d["entrypoint"]
        if not rec["cwd"] and d.get("cwd"):
            rec["cwd"] = d["cwd"]
        if d.get("type") == "custom-title" and d.get("customTitle"):
            rec["title"] = d["customTitle"]
            continue
        if d.get("isCompactSummary"):
            continue
        u = taskconv._user_text(d)
        if u is not None:
            u = sumup.clean_user(u)
            if u is None:
                continue
            ep = _epoch(d.get("timestamp"))
            rec["turns"].append([pos, ep])
            if not rec.get("title_q"):
                rec["title_q"] = u.split("\n")[0][:80]
            rec["last_ts"], rec["last_end"] = max(rec["last_ts"], ep), off
            continue
        if taskconv._assistant_text(d):
            rec["last_ts"], rec["last_end"] = max(rec["last_ts"], _epoch(d.get("timestamp"))), off
    rec["size"] = off
    rec["mtime"] = st.st_mtime
    with _idx_lock:
        _index()[path] = rec
        _dirty = True
    return rec


def candidates(since):
    """범위 안에 사람·도우미 글이 있는 대화. (목록, 자동 실행이라 뺀 수)"""
    out, auto = [], 0
    for path in glob.glob(os.path.join(config.CLAUDE_PROJECTS, "*", "*.jsonl")):
        if taskconv.TEMP_PAT.search(os.path.basename(os.path.dirname(path))):
            continue
        try:
            if os.path.getmtime(path) < since:
                continue
            rec = _index_file(path)
        except OSError:
            continue
        if rec["last_ts"] < since or not rec["turns"]:
            continue
        sid = os.path.basename(path)[:-6]
        s = store.session(sid)
        if not s and (rec.get("entry") or "").startswith("sdk"):
            auto += 1     # 프로그램이 띄운 claude -p(Bridge 세션이 아님)
            continue
        out.append((sid, path, rec, s))
    _save_index()
    out.sort(key=lambda x: x[2]["last_ts"], reverse=True)
    return out, auto


# ======================================================================== 대화 읽기

def _read_turns(path, start, end):
    """start~end(줄 경계) 사이의 턴. 첫 항목은 앞 턴 응답이 이어진 것일 수 있다(q=None)."""
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(max(0, end - start))
    turns = []
    for raw in data.split(b"\n"):
        if not raw.strip():
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if d.get("isCompactSummary"):
            continue
        u = taskconv._user_text(d)
        if u is not None:
            u = sumup.clean_user(u)
            if u is not None:
                turns.append({"t": _epoch(d.get("timestamp")), "q": u, "a": []})
            continue
        a = taskconv._assistant_text(d)
        if a:
            if not turns:
                turns.append({"t": _epoch(d.get("timestamp")), "q": None, "a": []})
            turns[-1]["a"].append(a)
    return turns


def _turn_text(tr, last):
    q = tr["q"]
    if q is not None and len(q) > Q_MAX:
        q = q[:Q_MAX] + "…(줄임)"
    a = "\n".join(tr["a"]).strip()
    tail = LAST_TAIL if last else A_TAIL
    if len(a) > A_HEAD + tail + 20:
        a = a[:A_HEAD] + "\n…(가운데 줄임)…\n" + a[-tail:]
    head = "\n### %s" % _hm(tr["t"])
    if q is None:
        return "%s (앞 턴 응답의 이어짐)\n[도우미]\n%s\n" % (head, a or "(글 없음)")
    return "%s\n[사용자]\n%s\n[도우미]\n%s\n" % (head, q, a or "(아직 글 답 없음 — 도구만 썼거나 작업 중·끊김)")


def _chunks(turns):
    out, cur, n = [], [], 0
    for i, tr in enumerate(turns):
        txt = _turn_text(tr, i == len(turns) - 1)
        if cur and n + len(txt) > CHUNK_CHARS:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(txt)
        n += len(txt)
    if cur:
        out.append("".join(cur))
    return out


def _prior_context(sid, path, rec, start_off):
    """처음 보는 세션: 범위 앞의 맥락(앞선 질의 몇 개·직전 답 끝·대화 흐름 요약)."""
    older = [t for t in rec["turns"] if t[0] < start_off]
    if not older:
        return ""
    parts = []
    sm = sumup.load(sid)
    if sm and sm.get("overview"):
        parts.append("[대화 흐름 요약(%s 기준)]\n%s" % ((sm.get("t") or "")[:16].replace("T", " "), sm["overview"]))
        if sm.get("open"):
            parts.append("그때 남은 일: " + " / ".join(sm["open"][:8]))
    qs = []
    with open(path, "rb") as f:
        for off, ep in older[-20:]:
            f.seek(off)
            try:
                d = json.loads(f.readline())
            except ValueError:
                continue
            u = sumup.clean_user(taskconv._user_text(d) or "")
            if u:
                qs.append("- (%s) %s" % (_hm(ep), u.replace("\n", " ")[:200]))
    if qs:
        parts.append("[앞선 사용자 질의 %d개 중 최근 %d개]\n%s" % (len(older), len(qs), "\n".join(qs)))
    last = _read_turns(path, older[-1][0], start_off)
    if last:
        a = "\n".join(last[-1]["a"]).strip()
        if a:
            parts.append("[범위 직전 마지막 도우미 답의 끝]\n" + a[-2000:])
    return "\n\n".join(parts)


# ======================================================================== 모델 부르기

def _models_url():
    u = tasksync.llm_url()
    return u.split("/chat/completions")[0] + "/models" if "/chat/completions" in u else u


def helper_down():
    """보조 모델을 못 쓰는 까닭 한 줄(화면에 보인다)."""
    if config.HELPER == "off":
        return config.HELPER_OFF_MSG
    if config.HELPER == "claude":
        return "Claude Code CLI를 찾지 못했습니다: %s" % config.CLAUDE_BIN
    return "Qwen4(%s)에 닿지 않습니다" % _models_url()


def qwen_ok():
    """보조 모델을 지금 쓸 수 있나(이름은 예전 그대로 — 보조 모델이 Qwen4 하나뿐이던 때의 것)."""
    if config.HELPER == "off":
        return False
    if config.HELPER == "claude":
        return os.path.isfile(config.CLAUDE_BIN)
    try:
        with urllib.request.urlopen(urllib.request.Request(_models_url(), headers=config.llm_headers(tasksync.llm_url())), timeout=4) as r:
            return r.status == 200
    except Exception:
        return False


def _ask_qwen(system, prompt, acc):
    rec = {}
    try:
        data = tasksync.ask_json(system, prompt, rec)
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
        raise QwenDown(str(e))
    u = rec.get("usage") or {}
    acc["prompt"] += u.get("prompt_tokens") or 0
    acc["completion"] += u.get("completion_tokens") or 0
    acc["calls"] += 1
    return data


def _ask_cli(system, prompt, acc):
    """claude -p — 구독 로그인으로 부른다(API가 안 될 때)."""
    from . import runner
    args = [config.CLAUDE_BIN, "-p", "--output-format", "json", "--model", CLAUDE_MODEL,
            "--system-prompt", system + "\n\n출력은 JSON 객체 하나만. 앞뒤 설명·코드 울타리(```) 없이.",
            "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence", "--max-turns", "1"]
    os.makedirs(DIR, exist_ok=True)
    r = subprocess.run(args, input=prompt, capture_output=True, text=True, timeout=900, cwd=DIR,
                       env=runner.backend_env("claude"))
    try:
        o = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("Claude 응답을 읽지 못했습니다(종료 코드 %s): %s" % (r.returncode, (r.stderr or r.stdout)[-300:]))
    if o.get("is_error"):
        raise RuntimeError("Claude 오류: %s" % str(o.get("result"))[:300])
    txt = (o.get("result") or "").strip()
    a, b = txt.find("{"), txt.rfind("}")
    if a < 0 or b < a:
        raise RuntimeError("Claude 답에 JSON이 없습니다: " + txt[:200])
    data = json.loads(txt[a:b + 1])
    u = o.get("usage") or {}
    acc["prompt"] += (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
    acc["completion"] += u.get("output_tokens") or 0
    acc["cost"] += o.get("total_cost_usd") or 0.0
    acc["calls"] += 1
    return data


# ---------------------------------------------------------------- Claude Messages API(표준 라이브러리 HTTP)

class ApiFail(Exception):
    """API로는 안 됨 — claude -p로 넘어간다. hold면 한동안 API를 다시 시도하지 않는다."""

    def __init__(self, msg, hold=False):
        super().__init__(msg)
        self.hold = hold


_api_lock = threading.Lock()
_api_off = {"until": 0.0, "why": ""}      # 인증·크레딧 실패 기억(서버 안에서만)
_tok = {"v": "", "t": 0.0}

# 단가(USD / 100만 토큰): 입력, 출력, 캐시 읽기. 캐시 쓰기는 입력의 1.25배
_PRICE = {"claude-opus-5-5": (4.0, 20.0, 0.20), "claude-opus-5": (5.0, 25.0, 0.50), "claude-opus-4-8": (5.0, 25.0, 0.50),
          "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-sonnet-5": (2.0, 10.0, 0.20), "claude-haiku-5-5": (0.10, 0.50, 0.01),
          "claude-fable-5-2": (8.0, 40.0, 0.20)}

_STRS = {"type": "array", "items": {"type": "string"}}


def _obj(props, req=None):
    return {"type": "object", "properties": props, "required": list(req if req is not None else props), "additionalProperties": False}


SCHEMA_FOLD = _obj({"topic": {"type": "string"}, "goal": {"type": "string"},
                    "status": {"type": "string", "enum": list(STATUS)}, "now": {"type": "string"},
                    "done_new": _STRS,
                    "decisions": {"type": "array", "items": _obj({"q": {"type": "string"}, "options": _STRS, "why": {"type": "string"}})},
                    "next": _STRS, "issues": _STRS})
SCHEMA_OVERALL = _obj({"headline": {"type": "string"},
                       "priorities": {"type": "array", "items": _obj({"s": {"type": "string"}, "what": {"type": "string"}, "why": {"type": "string"}})}})


def api_ready():
    """API를 시도할지 — (예/아니오, 안 하는 까닭)"""
    if not API_MODEL:
        return False, "API 끔(BRIDGE_DIGEST_API_MODEL 비움)"
    with _api_lock:
        if _api_off["until"] > time.time():
            return False, _api_off["why"]
    return True, ""


def _auth_headers():
    if API_KEY_FILE:
        try:
            with open(API_KEY_FILE, encoding="utf-8") as f:
                key = f.read().strip()
        except OSError as e:
            raise ApiFail("API 키 파일을 읽지 못했습니다(%s)" % e.strerror, hold=True)
        if key:
            return {"x-api-key": key}
    with _api_lock:
        if _tok["v"] and time.time() - _tok["t"] < 300:
            return {"Authorization": "Bearer " + _tok["v"]}
    try:   # ant가 만료가 가까우면 스스로 갱신해 준다
        r = subprocess.run([ANT_BIN, "auth", "print-credentials", "--access-token"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ApiFail("ant 로그인을 읽지 못했습니다(%s)" % type(e).__name__, hold=True)
    tok = r.stdout.strip()
    if r.returncode != 0 or not tok or "\n" in tok:
        raise ApiFail("ant 로그인이 없습니다(`ant auth login` 필요)", hold=True)
    with _api_lock:
        _tok.update(v=tok, t=time.time())
    return {"Authorization": "Bearer " + tok}


def _api_error(code, raw):
    try:
        e = (json.loads(raw) or {}).get("error") or {}
    except ValueError:
        e = {}
    et, msg = e.get("type") or "", (e.get("message") or raw.decode("utf-8", "replace"))[:200]
    if code == 400 and "credit" in msg.lower():
        return ApiFail("API 크레딧 부족", hold=True)
    if code in (401, 402, 403) or et in ("authentication_error", "billing_error", "permission_error"):
        if code == 401:
            with _api_lock:
                _tok.update(v="", t=0.0)
        return ApiFail("API %s(%s)" % ({401: "인증 실패", 402: "결제 문제", 403: "권한 없음"}.get(code, et), msg), hold=True)
    if code == 429 or code >= 500:
        return ApiFail("API 일시 실패 %s(%s)" % (code, et or msg))
    return ApiFail("API 요청 거절 %s(%s)" % (code, msg), hold=True)


def _ask_api(system, prompt, acc, schema):
    body = {"model": API_MODEL, "max_tokens": 16000,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "output_config": {"effort": API_EFFORT, "format": {"type": "json_schema", "schema": schema}},
            "fallbacks": "default",
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(API_URL, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers={
        "Content-Type": "application/json", "anthropic-version": "2026-10-21",
        "anthropic-beta": "server-side-fallback-2026-07-01", **_auth_headers()})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            o = json.load(r)
    except urllib.error.HTTPError as e:
        raise _api_error(e.code, e.read() or b"")
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ApiFail("API 연결 실패(%s)" % type(e).__name__)
    u = o.get("usage") or {}
    pin, pout, pcache = _PRICE.get(o.get("model") or API_MODEL, (0.0, 0.0, 0.0))
    cin, cr, cw, out = (u.get("input_tokens") or 0), (u.get("cache_read_input_tokens") or 0), (u.get("cache_creation_input_tokens") or 0), (u.get("output_tokens") or 0)
    acc["prompt"] += cin + cr + cw
    acc["completion"] += out
    acc["cost"] += (cin * pin + cw * pin * 1.25 + cr * pcache + out * pout) / 1e6
    acc["calls"] += 1
    if o.get("stop_reason") == "refusal":
        raise ApiFail("API가 답을 거절함(%s)" % ((o.get("stop_details") or {}).get("category") or "refusal"))
    if o.get("stop_reason") == "max_tokens":
        raise ApiFail("API 답이 길이 한도에서 끊김")
    txt = "".join(b.get("text") or "" for b in o.get("content") or [] if b.get("type") == "text").strip()
    try:
        data = json.loads(txt)
    except ValueError:
        a, b = txt.find("{"), txt.rfind("}")
        try:
            data = json.loads(txt[a:b + 1]) if 0 <= a < b else None
        except ValueError:
            data = None
    if not isinstance(data, dict):
        raise ApiFail("API 답에 JSON이 없습니다")
    return data


def _ask_claude(system, prompt, acc, eng):
    """API 먼저, 안 되면 claude -p. 돌려줌: (data, "claude-api" | "claude")"""
    if not eng.api_off:
        ok, why = api_ready()
        if ok:
            schema = SCHEMA_OVERALL if system == SYSTEM_OVERALL else SCHEMA_FOLD
            try:
                return _ask_api(system + i18n.llm_rule(), prompt + i18n.user_rule(), acc, schema), "claude-api"
            except ApiFail as e:
                why = str(e)
                if e.hold:
                    with _api_lock:
                        _api_off.update(until=time.time() + API_HOLD, why=why)
        eng.api_off = True    # 이번 실행의 나머지는 구독으로
        eng.api_note = "Claude API를 쓰지 못해 구독(claude -p)으로 분석했습니다 — " + why
    return _ask_cli(system + i18n.llm_rule(), prompt + i18n.user_rule(), acc), "claude"


class _Engine:
    """mode: auto(Qwen4 → 안 되면 Claude) · qwen(Qwen4만) · claude"""

    def __init__(self, mode):
        self.mode = mode
        self.lock = threading.Lock()
        self.acc = {"calls": 0, "prompt": 0, "completion": 0, "cost": 0.0}
        self.used = set()
        self.note = ""
        self.api_off = False
        self.api_note = ""
        self.qwen_down = mode == "claude"
        if mode in ("auto", "qwen") and not qwen_ok():
            if mode == "qwen":
                raise QwenDown(helper_down())
            self.qwen_down, self.note = True, "Qwen4에 닿지 않아 Claude로 분석했습니다"

    @property
    def now(self):
        """지금 쓰는 엔진(진행 표시용)"""
        if not self.qwen_down:
            return "qwen"
        return "claude" if self.api_off or not api_ready()[0] else "claude-api"

    def notes(self):
        return " · ".join(x for x in (self.note, self.api_note) if x)

    def ask(self, system, prompt):
        acc = {"calls": 0, "prompt": 0, "completion": 0, "cost": 0.0}
        for attempt in range(2):
            if self.qwen_down:
                break
            try:
                data = _ask_qwen(system, prompt, acc)
                self._add(acc, "qwen")
                return data, "qwen"
            except QwenDown:
                if self.mode == "qwen":
                    raise
                self.qwen_down, self.note = True, "Qwen4가 도중에 응답하지 않아 나머지는 Claude로 분석했습니다"
            except ValueError:   # JSON이 깨짐 — 한 번 더, 그래도 깨지면 Qwen만 고른 게 아니면 Claude로
                if attempt == 1 and self.mode == "qwen":
                    raise
        try:
            data, used = _ask_claude(system, prompt, acc, self)
        finally:
            self._add(acc, None)      # 실패한 API 호출 토큰·비용도 센다
        with self.lock:
            self.used.add(used)
        return data, used

    def _add(self, acc, eng):
        with self.lock:
            for k in self.acc:
                self.acc[k] += acc[k]
                acc[k] = 0 if k != "cost" else 0.0
            if eng:
                self.used.add(eng)


def _strs(v, n):
    return [str(x).strip() for x in (v if isinstance(v, list) else []) if str(x).strip()][:n]


def _norm_state(m):
    st = str(m.get("status") or "").strip().lower()
    decs = []
    for d in (m.get("decisions") if isinstance(m.get("decisions"), list) else [])[:5]:
        if isinstance(d, dict) and str(d.get("q") or "").strip():
            decs.append({"q": str(d["q"]).strip(), "options": _strs(d.get("options"), 6), "why": str(d.get("why") or "").strip()})
        elif isinstance(d, str) and d.strip():
            decs.append({"q": d.strip(), "options": [], "why": ""})
    return {"topic": str(m.get("topic") or "").strip()[:60], "goal": str(m.get("goal") or "").strip(),
            "status": st if st in STATUS else "doing", "now": str(m.get("now") or "").strip(),
            "done_new": _strs(m.get("done_new"), 12), "decisions": decs, "next": _strs(m.get("next"), 6),
            "issues": _strs(m.get("issues"), 5)}


def _fix_hanja(obj):
    """Qwen 답에 남은 한자·간체자를 한국어 정제(server/kofix.py)로 — 한 번에 모아서."""
    strs = []

    def walk(o):
        if isinstance(o, str):
            strs.append(o)
        elif isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            for x in o.values():
                walk(x)
    walk(obj)
    joined = "\n".join(strs)
    if not kofix.count(joined):
        return obj
    try:
        mp = kofix.fix(joined).get("mapping") or {}
    except Exception:
        return obj
    if not mp:
        return obj

    def rep(o):
        if isinstance(o, str):
            return kofix._replace(o, mp)
        if isinstance(o, list):
            return [rep(x) for x in o]
        if isinstance(o, dict):
            return {k: rep(v) for k, v in o.items()}
        return o
    return rep(obj)


# ======================================================================== 세션 하나

def _sess_path(sid):
    return os.path.join(SESS_DIR, sid + ".json")


def load_session(sid):
    return _load_json(_sess_path(sid))


def _start_off(rec, since):
    for off, ep in rec["turns"]:
        if ep >= since:
            return off
    return rec["turns"][-1][0]     # 범위 안에는 도우미 글만 있음(어제 시작한 턴이 오늘 이어짐)


def needs_update(sid, path, rec, since, fresh=False):
    st = load_session(sid)
    if fresh or not st or st.get("path") != path or st.get("read_to", 0) > rec["size"]:
        return "fresh"
    if _start_off(rec, since) < st.get("start_off", 0):
        return "fresh"    # 범위를 넓혀 아직 안 읽은 앞부분이 생김
    if rec["last_end"] > st.get("read_to", 0):
        return "delta"
    return None


def _analyze(eng, sid, path, rec, s, since, fresh):
    how = needs_update(sid, path, rec, since, fresh)
    old = load_session(sid)
    if not how:
        return old
    title = (s or {}).get("title") or rec.get("title") or rec.get("title_q") or ""
    head = "## 세션\n이름: %s\n작업 폴더: %s\n" % (title or "(없음)", rec.get("cwd") or "")
    if how == "fresh":
        start = _start_off(rec, since)
        prev, done = None, []
        ctx = _prior_context(sid, path, rec, start)
    else:
        start = old["read_to"]
        prev, done = old["state"], list(old.get("done") or [])
        ctx = ""
    end = rec["size"]
    turns = _read_turns(path, start, end)
    if not turns:   # 늘어난 부분에 글이 없음(도구 기록만) — 읽은 위치만 옮긴다
        if old and how == "delta":
            old["read_to"] = end
            _save_json(_sess_path(sid), old)
        return old
    state, engines = prev, set()
    chunks = _chunks(turns)
    for i, body in enumerate(chunks):
        parts = [head]
        if ctx and i == 0:
            parts.append("## 앞선 맥락(분석 범위 앞)\n" + ctx)
        if state:
            shown = {k: v for k, v in state.items() if k != "done_new"}
            shown["done"] = [d["t"] for d in done[-15:]]
            parts.append("## 지금까지의 상태\n" + json.dumps(shown, ensure_ascii=False))
        else:
            parts.append("## 지금까지의 상태\n(없음 — 아래 대화로 새로 만든다)")
        parts.append("## 새로 오간 대화%s\n%s" % (" (%d/%d 묶음)" % (i + 1, len(chunks)) if len(chunks) > 1 else "", body))
        parts.append("## 할 일\n새 대화까지 반영해 상태를 갱신하라." + (" 이 묶음 뒤에도 대화가 더 있다." if i < len(chunks) - 1 else " 이것이 가장 최근까지의 대화다."))
        m, used = eng.ask(SYSTEM_FOLD, "\n\n".join(parts))
        engines.add(used)
        n = _norm_state(m)
        if used == "qwen":
            n = _fix_hanja(n)
        now = time.time()
        have = {d["t"] for d in done}
        done += [{"t": x, "at": now} for x in n["done_new"] if x not in have]
        state = n
    data = {"sid": sid, "path": path, "start_off": start if how == "fresh" else old.get("start_off", start),
            "read_to": end, "state": state, "done": done[-40:], "updated": time.time(),
            "last_ts": rec["last_ts"], "engine": "+".join(sorted(engines)), "n_turns": len(rec["turns"])}
    _save_json(_sess_path(sid), data)
    return data


# ======================================================================== 실시간 표시(Bridge 세션)

def _live(sid):
    from . import runner
    r = runner.RUNS.get(sid)
    s = store.session(sid)
    if not s:
        return None
    out = {"state": "stopped", "pending": [], "activity": ""}
    if r:
        sm = r.summary()
        out.update(state=sm["state"], activity=sm.get("activity") or "")
        try:
            pend = list(r.pending.values())
        except RuntimeError:     # 다른 스레드가 바꾸는 중
            pend = []
        for p in pend:
            if p.get("kind") == "question":
                qs = [q.get("question") or "" for q in (p.get("input") or {}).get("questions") or [] if isinstance(q, dict)]
                out["pending"].append({"kind": "question", "text": " / ".join(x for x in qs if x) or "질문"})
            elif p.get("kind") == "plan":
                out["pending"].append({"kind": "plan", "text": "계획 승인"})
            else:
                out["pending"].append({"kind": "tool", "text": "권한 요청: " + (p.get("tool") or "")})
    elif s.get("interrupted"):
        out["state"] = "error"
    out["unread"] = bool(s.get("unread"))
    return out


# ======================================================================== 전체

def _overall(eng, items):
    if not items:
        return {"headline": "이 범위에 움직인 대화 세션이 없습니다.", "priorities": [], "key": ""}
    lines, keys = [], {}
    for i, it in enumerate(items):
        k = "s%d" % (i + 1)
        keys[k] = it["sid"]
        st = it.get("state") or {}
        lv = it.get("live") or {}
        lines.append({"s": k, "주제": st.get("topic") or it["title"][:40], "세션 이름": it["title"][:80], "폴더": it.get("project") or "", "마지막 활동": _hm(it["last_ts"]),
                      "상태": st.get("status"), "지금": st.get("now"), "결정할 것": [d["q"] for d in st.get("decisions") or []],
                      "남은 일": st.get("next"), "문제": st.get("issues"),
                      "실시간": ("응답 대기 카드: " + ", ".join(p["text"] for p in lv["pending"])) if lv.get("pending")
                      else ("작업 중" if lv.get("state") in ("busy", "starting") else "")})
    body = json.dumps(lines, ensure_ascii=False)
    key = hashlib.sha1(body.encode()).hexdigest()[:16]
    old = _load_json(OVERALL_FILE) or {}
    if old.get("key") == key:
        return old
    m, used = eng.ask(SYSTEM_OVERALL, "## 세션들(%d개)\n%s\n\n## 할 일\n전체 상황과 우선순위를 정리하라." % (len(lines), body))
    pr = []
    for p in (m.get("priorities") if isinstance(m.get("priorities"), list) else [])[:7]:
        if isinstance(p, dict) and keys.get(str(p.get("s") or "").strip()):
            pr.append({"sid": keys[str(p["s"]).strip()], "what": str(p.get("what") or "").strip(), "why": str(p.get("why") or "").strip()})
    names = {k: (next((x.get("state") or {}).get("topic") for x in items if x["sid"] == v) or "") for k, v in keys.items()}

    def unkey(t):   # 그래도 남은 「s3」 표시는 주제로, 「(s1, s2)」 같은 목록 괄호는 지운다
        t = re.sub(r"\s*\((?:s\d+\s*[,·/]?\s*)+\)", "", t)
        return re.sub(r"(?<![A-Za-z0-9_])s(\d+)(?![0-9])", lambda mm: "「%s」" % names.get("s" + mm.group(1)) if names.get("s" + mm.group(1)) else mm.group(0), t)
    for p in pr:
        p["what"], p["why"] = unkey(p["what"]), unkey(p["why"])
    out = {"headline": unkey(str(m.get("headline") or "").strip()), "priorities": pr}
    if used == "qwen":
        out = _fix_hanja(out)
    out.update(key=key, engine=used, t=time.time())
    _save_json(OVERALL_FILE, out)
    return out


def _item(sid, path, rec, s, since):
    d = load_session(sid) or {}
    p = store.project(s["project"]) if s else None
    stale = needs_update(sid, path, rec, since) is not None
    return {"sid": sid, "bridge": bool(s), "title": (s or {}).get("title") or rec.get("title") or rec.get("title_q") or "(제목 없음)",
            "project": (p or {}).get("name") or os.path.basename((rec.get("cwd") or "").rstrip("/")),
            "pid": (p or {}).get("id") or "", "cwd": rec.get("cwd") or "", "entry": rec.get("entry") or "", "last_ts": rec["last_ts"],
            "backend": (s or {}).get("backend") or "claude", "model": (s or {}).get("model") or "", "archived": bool((s or {}).get("archived")),
            "state": d.get("state"), "done": [x for x in d.get("done") or [] if x.get("at", 0) >= since][-12:],
            "done_all": len(d.get("done") or []), "updated": d.get("updated"), "engine": d.get("engine"),
            "stale": stale, "live": _live(sid) if s else None}


def view(rng="today"):
    """화면에 보낼 것 — 모델을 부르지 않는다(파일 목록 갱신만)."""
    rng = rng if rng in RANGES else "today"
    since = since_of(rng)
    cands, auto = candidates(since)
    items = [_item(*c, since) for c in cands]
    ov = _load_json(OVERALL_FILE) or None
    with _run_lock:
        run = dict(_running) if _running else None
    return {"range": rng, "since": since, "items": items, "skipped_auto": auto, "overall": ov, "running": run,
            "stale": sum(1 for x in items if x["stale"]), "claude_model": CLAUDE_MODEL, "api_model": API_MODEL, "api_off": api_ready()[1], "now": time.time()}


def start(rng="today", engine="auto", sid=None, fresh=False):
    global _running
    rng = rng if rng in RANGES else "today"
    engine = engine if engine in ("auto", "qwen", "claude") else "auto"
    with _run_lock:
        if _running:
            return dict(_running), False
        _running = {"state": "running", "range": rng, "engine": engine, "done": 0, "total": 0, "note": "대화 목록 확인 중",
                    "t0": time.time(), "sid": sid}
        snap = dict(_running)
    threading.Thread(target=_run, args=(rng, engine, sid, fresh), daemon=True).start()
    return snap, True       # 실행이 바로 끝나(예: Qwen4 꺼짐) _running이 비어도 괜찮게 미리 떠 둔다


def _progress(**kw):
    with _run_lock:
        if _running is not None:
            _running.update(kw)
            ev = dict(_running)
        else:
            ev = dict(kw)
    _pub({"t": "digest", **ev})


def _run(rng, mode, only_sid, fresh):
    global _running
    t0 = time.time()
    try:
        since = since_of(rng)
        eng = _Engine(mode)
        cands, _ = candidates(since)
        todo = [c for c in cands if (not only_sid or c[0] == only_sid) and needs_update(c[0], c[1], c[2], since, fresh) is not None]
        _progress(total=len(todo) + 1, done=0, note=("새 내용이 있는 세션 %d개" % len(todo)) if todo else "새 내용 없음",
                  engine_now=eng.now)
        errors = []
        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = {ex.submit(_analyze, eng, c[0], c[1], c[2], c[3], since, fresh): c for c in todo}
            for f in concurrent.futures.as_completed(futs):
                c = futs[f]
                try:
                    f.result()
                except QwenDown:
                    raise
                except Exception as e:
                    traceback.print_exc()
                    errors.append({"sid": c[0], "error": "%s: %s" % (type(e).__name__, e)})
                done += 1
                _progress(done=done, engine_now=eng.now)
        items = [_item(*c, since) for c in cands]
        _progress(note="전체 정리 중")
        ov = _overall(eng, [x for x in items if x.get("state")])
        info = {"t": time.time(), "elapsed": round(time.time() - t0, 1), "range": rng, "mode": mode,
                "engines": sorted(eng.used), "usage": eng.acc, "note": eng.notes(), "errors": errors, "analyzed": len(todo)}
        ov = dict(ov, last_run=info)
        _save_json(OVERALL_FILE, ov)
        _prune()
        with _run_lock:
            _running = None
        _pub({**info, "t": "digest", "state": "done", "at": info["t"]})   # 사건 종류 t를 덮지 않게 뒤에
    except Exception as e:   # noqa — 화면에 그대로
        if not isinstance(e, QwenDown):
            traceback.print_exc()
        with _run_lock:
            _running = None
        msg = str(e) if isinstance(e, QwenDown) else "%s: %s" % (type(e).__name__, e)
        _pub({"t": "digest", "state": "error", "error": msg, "qwen_down": isinstance(e, QwenDown)})


def _prune():
    cut = time.time() - KEEP_DAYS * 86400
    for p in glob.glob(os.path.join(SESS_DIR, "*.json")):
        try:
            if os.path.getmtime(p) < cut:
                os.remove(p)
        except OSError:
            pass


def warm():
    """서버가 뜰 때 파일 목록을 미리 만들어 둔다(처음 한 번은 큰 파일을 다 읽는다)."""
    try:
        candidates(since_of("3d"))
    except Exception:
        traceback.print_exc()
