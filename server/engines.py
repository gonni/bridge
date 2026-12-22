"""세션 엔진 목록 — 어느 CLI · 어느 모델 · 어느 effort 로 돌릴지.

엔진은 세 갈래다(세션의 backend 값).
  claude  Claude Code CLI + Anthropic 계정.   모델·effort 목록 = CLI 가 알려 주는 것(runner.MODELS)
  qwen    Claude Code CLI + Anthropic 형식 관문(내 GPU 서버 · 회사 LLM 게이트웨이).  모델 = 설정(BRIDGE_QWEN_MODELS),
          effort 단계 = 설정(BRIDGE_QWEN_EFFORTS) → 관문에 직접 물어 본 결과(`bridge models --probe`) → 예비 값
  codex   OpenAI Codex CLI(server/codexshim.py).   모델·effort 목록 = Codex 가 받아 둔 것(~/.codex/models_cache.json)

화면은 /api/state 의 engines(catalog())를 그대로 그린다 — 모델 이름·모델마다 되는 effort 단계가 코드에 박혀 있지 않다.
"""
import json
import os
import shlex
import threading
import time
import urllib.error
import urllib.request

from . import config

KINDS = {"claude": "claude", "qwen": "gateway", "codex": "codex"}
RANK = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent"]   # 낮은 것부터
BRIDGE_LEVELS = ("deep", "ultra")       # 관문 모델에서 Bridge 가 만든 단계(server/deep.py) — 모델에는 가장 높은 단계로 보낸다
PROBE_LEVELS = ["low", "medium", "high", "xhigh", "max"]    # Claude Code CLI 가 --effort 로 보낼 수 있는 값
CLI_DEFAULT_EFFORT = "high"             # --effort 를 안 주면 Claude Code CLI 가 관문 모델에 보내는 값
_lock = threading.Lock()


def kind(backend):
    return KINDS.get(backend or "claude", "claude")


def is_claude(s):
    return kind((s or {}).get("backend")) == "claude"


def label(s):
    """기록·보관 글에 적는 엔진 이름 — 「Qwen · qwen3.8-27b」「Codex · gpt-…」「Claude」."""
    s = s or {}
    k = kind(s.get("backend"))
    if k == "claude":
        return "Claude"
    m = model_for(s)
    return (config.QWEN_LABEL if k == "gateway" else "Codex") + (" · " + m if m else "")


def known(backend):
    """지금 고를 수 있는 엔진인가(설정에서 끈 엔진은 아니다)."""
    if backend not in KINDS:
        return False
    return {"claude": not config.CLAUDE_OFF, "qwen": config.QWEN_ON, "codex": not config.CODEX_OFF}[backend]


_login = {"t": 0.0, "bin": "", "ok": None, "busy": False}
_login_lock = threading.Lock()
NEED_LOGIN = "Claude 로그인이 필요합니다 — 터미널에서 claude auth login"


def _login_probe():
    """`claude auth status` — 로그인돼 있으면 True, 아니면 False, 알 수 없으면(옛 CLI 등) None. 토큰을 쓰지 않는다."""
    import subprocess
    from . import runner
    ok = None
    try:
        r = subprocess.run([config.CLAUDE_BIN, "auth", "status"], capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, env=runner.backend_env("claude"))
        d = json.loads(r.stdout)
        v = d.get("loggedIn")
        # Bedrock · Vertex 처럼 Anthropic 로그인을 쓰지 않는 길은 이 값으로 알 수 없다 — 그때는 「모름」으로 둔다
        ok = v if isinstance(v, bool) and (v or d.get("apiProvider") in (None, "firstParty")) else None
    except Exception:
        ok = None
    with _login_lock:
        _login.update(t=time.time(), bin=config.CLAUDE_BIN, ok=ok, busy=False)
    return ok


def claude_login(wait=False):
    """Claude Code CLI 가 로그인돼 있나 — True · False · None(아직 모름). 화면을 그릴 때마다 묻지 않도록 기억해 두고
    (로그인 안 됨 1분, 그 밖 10분) 뒤에서 다시 확인한다. wait=True 면 지금 확인하고 돌아온다(설정의 「확인」)."""
    if not os.path.isfile(config.CLAUDE_BIN):
        return None
    if wait:
        return _login_probe()
    with _login_lock:
        fresh = _login["bin"] == config.CLAUDE_BIN and time.time() - _login["t"] < (60 if _login["ok"] is False else 600)
        if not fresh and not _login["busy"]:
            _login["busy"] = True
            threading.Thread(target=_login_probe, daemon=True).start()
        return _login["ok"] if _login["bin"] == config.CLAUDE_BIN else None


CLAUDE_EXTRA_LEVELS = ["low", "medium", "high"]      # 직접 등록한 Claude 모델에 보일 effort 단계(CLI 목록에 없어 알 수 없다)


def claude_models(base):
    """Claude 모델 고르기 목록 = CLI 가 알려 준 것 + 설정에서 직접 등록한 것(BRIDGE_CLAUDE_MODELS)."""
    out = list(base or [])
    have = {m.get("value") for m in out} | {m.get("resolvedModel") for m in out}
    for mid, label in config.CLAUDE_MODELS:
        if mid not in have:
            out.append({"value": mid, "displayName": label, "description": "직접 등록한 모델", "supportsEffort": True,
                        "supportedEffortLevels": list(CLAUDE_EXTRA_LEVELS), "custom": True})
    return out


def helper():
    """보조 모델(제목·요약·업무 지도 …)이 무엇인지 — 화면이 이름을 보이고, 꺼져 있으면 관련 단추를 흐리게 한다."""
    mode = config.HELPER
    if config.HELPER_LABEL:
        name = config.HELPER_LABEL
    elif mode == "claude":
        name = "Claude " + config.HELPER_CLAUDE_MODEL.capitalize()
    elif mode == "llm" and len(config.LOCAL_LLMS) > 1:
        from . import i18n
        name = i18n.tr("로컬 모델")   # 여럿을 번갈아 쓴다 — 기능마다 지금 쓰는 모델은 llm_routes 에
    elif mode == "llm":
        mid = config.LLM_MODEL
        name = next((l for m, l in config.QWEN_MODELS if m == mid and l != m), "") or ("Qwen4" if mid.lower().startswith("qwen4") else mid)
    else:
        name = ""
    from . import llmroute
    on = any(llmroute.choice(k) != "off" for k, _, _ in llmroute.FEATURES)   # 기능 하나라도 모델을 정해 두었나
    return {"mode": mode, "on": mode != "off" or on, "name": name, "kofix": llmroute.choice("kofix") != "off",
            "model": config.HELPER_CLAUDE_MODEL if mode == "claude" else config.LLM_MODEL if mode == "llm" else ""}


# ---------------------------------------------------------------- 관문 모델(qwen)

def _probe_path():
    return os.path.join(config.DATA, "efforts.json")


def probed():
    try:
        with open(_probe_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _guess(model):
    """설정도 물어 본 결과도 없을 때 — Qwen4 는 low · high · xhigh 만 받는다고 재 둔 값(runner 의 옛 대응표), 그 밖은 흔한 세 단계."""
    return ["low", "high", "xhigh"] if model.lower().startswith("qwen4") else ["low", "medium", "high"]


def gateway_efforts(model):
    """(단계 목록, 출처) — 출처: env(설정) · probe(관문에 물어 봄) · guess(예비 값)."""
    if model in config.QWEN_EFFORTS:
        return list(config.QWEN_EFFORTS[model]), "env"
    p = probed().get(model)
    if isinstance(p, dict) and isinstance(p.get("levels"), list):
        return list(p["levels"]), "probe"
    if "*" in config.QWEN_EFFORTS:
        return list(config.QWEN_EFFORTS["*"]), "env"
    return _guess(model), "guess"


def gateway_models():
    out = []
    for mid, label in config.QWEN_MODELS:
        levels, src = gateway_efforts(mid)
        out.append({"value": mid, "displayName": label, "description": mid if label != mid else "",
                    "supportsEffort": bool(levels), "supportedEffortLevels": levels, "effortSource": src,
                    "bridgeLevels": list(BRIDGE_LEVELS) if levels else []})
    return out


# ---------------------------------------------------------------- Codex

_codex_cache = {"key": None, "models": [], "default": ""}


def _codex_default():
    try:
        import tomllib
        with open(os.path.join(config.CODEX_HOME, "config.toml"), "rb") as f:
            d = tomllib.load(f)
        return str(d.get("model") or ""), str(d.get("model_reasoning_effort") or "")
    except Exception:
        return "", ""


def codex_models():
    """Codex 가 서버에서 받아 둔 모델 목록(모델마다 되는 생각 단계 포함). 파일이 바뀌면 다시 읽는다."""
    path = os.path.join(config.CODEX_HOME, "models_cache.json")
    try:
        st = os.stat(path)
        key = (st.st_mtime, st.st_size)
    except OSError:
        return []
    with _lock:
        if _codex_cache["key"] == key:
            return _codex_cache["models"]
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f).get("models") or []
    except (OSError, ValueError, AttributeError):
        raw = []
    out = []
    for m in sorted((x for x in raw if isinstance(x, dict) and x.get("slug")), key=lambda x: x.get("priority") or 999):
        if m.get("visibility") not in (None, "list"):
            continue
        levels = [x.get("effort") for x in m.get("supported_reasoning_levels") or [] if isinstance(x, dict) and x.get("effort")]
        hints = {x.get("effort"): (x.get("description") or "")[:120] for x in m.get("supported_reasoning_levels") or [] if isinstance(x, dict)}
        out.append({"value": m["slug"], "displayName": m.get("display_name") or m["slug"],
                    "description": (m.get("description") or "")[:160],
                    "supportsEffort": bool(levels), "supportedEffortLevels": levels, "effortHints": hints,
                    "defaultEffort": m.get("default_reasoning_level") or "",
                    "contextWindow": m.get("context_window") or 0, "effortSource": "codex"})
    with _lock:
        _codex_cache.update(key=key, models=out)
    return out


def codex_ready():
    if config.CODEX_OFF:
        return False, "꺼 둠(BRIDGE_CODEX=off)"
    if not config.CODEX_BIN or not os.path.isfile(config.CODEX_BIN):
        return False, "Codex CLI 를 찾지 못했습니다(BRIDGE_CODEX 로 경로 지정)"
    if not os.path.isfile(os.path.join(config.CODEX_HOME, "auth.json")):
        return False, "Codex 로그인이 필요합니다(터미널에서 codex login)"
    return True, ""


# ---------------------------------------------------------------- 공통

def models(backend):
    k = kind(backend)
    return gateway_models() if k == "gateway" else codex_models() if k == "codex" else []


def model_for(s):
    """이 세션이 실제로 쓸 모델 id. 관문 = 목록에 없으면 기본(첫 번째), Codex = 비면 Codex 자신의 기본, Claude = 고른 값 그대로."""
    s = s or {}
    k, m = kind(s.get("backend")), s.get("model") or ""
    if k == "gateway":
        ids = [x[0] for x in config.QWEN_MODELS]
        return m if m in ids else config.QWEN_MODEL
    return m


def clean_model(backend, model):
    """저장할 모델 값 — 그 엔진의 목록에 없는 값(다른 엔진에서 물려받은 기본값 등)은 비운다(= 엔진 기본)."""
    k = kind(backend)
    if k == "claude":
        other = {x["value"] for b in ("qwen", "codex") for x in models(b)}
        return "" if model in other else (model or "")
    ids = {x["value"] for x in models(backend)}
    return model if model in ids else ""


def _levels(backend, model):
    k = kind(backend)
    if k == "gateway":
        return gateway_efforts(model)[0]
    if k == "codex":
        hit = next((x for x in codex_models() if x["value"] == (model or _codex_default()[0])), None)
        return hit["supportedEffortLevels"] if hit else None
    return None


def cli_effort(s):
    """CLI 에 넘길 effort 값('' = 넘기지 않음 = 모델 기본). 그 모델에 없는 단계는 가장 가까운 단계로 바꾼다."""
    s = s or {}
    k, eff = kind(s.get("backend")), s.get("effort") or ""
    if not eff and k == "gateway":
        # 고르지 않으면 CLI 가 제 기본값(high)을 보낸다 — 그 단계를 안 받는 모델(예: low · medium · xhigh 만 받는 모델)은
        # 「Unexpected reasoning effort high」 400 으로 모든 답이 깨진다(12-16 사내 게이트웨이 실측). 그때는 가까운 단계를 정해 보낸다.
        levels = _levels(s.get("backend"), model_for(s))
        if not levels or CLI_DEFAULT_EFFORT in levels:
            return ""
        r = _rank(CLI_DEFAULT_EFFORT)
        return min(levels, key=lambda x: (abs(_rank(x) - r), -_rank(x)))
    if not eff:
        return ""
    if k == "claude":
        return "" if eff in BRIDGE_LEVELS else eff
    levels = _levels(s.get("backend"), model_for(s))
    if levels is None:           # 목록을 모르는 Codex 모델 — 고른 값 그대로
        return eff
    if not levels:
        return ""
    if k == "gateway" and eff in BRIDGE_LEVELS:
        return max(levels, key=_rank)
    if eff in levels:
        return eff
    r = _rank(eff)
    return min(levels, key=lambda x: (abs(_rank(x) - r), -_rank(x)))


def _rank(level):
    return RANK.index(level) if level in RANK else len(RANK)


def resume_cmd(backend):
    """터미널에서 같은 대화를 이어 하는 명령의 틀 — {sid} · {model} · {thread} 는 화면이 채운다."""
    k = kind(backend)
    if k == "gateway":
        return ('ANTHROPIC_BASE_URL=%s ANTHROPIC_AUTH_TOKEN="$(cat %s)" ANTHROPIC_MODEL={model} ANTHROPIC_SMALL_FAST_MODEL={model} '
                'claude --resume {sid}' % (shlex.quote(config.QWEN_BASE_URL), shlex.quote(config.QWEN_KEY_FILE)))
    if k == "codex":
        return "%s resume {thread}" % shlex.quote(config.CODEX_BIN or "codex")
    return "claude --resume {sid}"


def catalog():
    """고를 수 있는 엔진 목록 — 설정에서 끈 엔진은 빠진다. 아무 설정이 없으면 Claude(와, 깔려 있으면 Codex)만 나온다."""
    out = []
    cli = os.path.isfile(config.CLAUDE_BIN)
    no_cli = "Claude Code CLI를 찾지 못했습니다: %s" % (config.CLAUDE_BIN or "claude")
    if not config.CLAUDE_OFF:
        why = no_cli if not cli else NEED_LOGIN if claude_login() is False else ""
        out.append({"id": "claude", "kind": "claude", "label": "Claude", "ok": not why, "why": why, "resume": resume_cmd("claude")})
    if config.QWEN_ON:
        local = config.QWEN_BASE_URL.startswith(("http://localhost", "http://127.0.0.1", "http://[::1]"))
        has_key = bool(config.read_key(config.QWEN_KEY_FILE))
        why = no_cli if not cli else "" if has_key or local else "로컬 모델 열쇠가 없습니다 — 설정 › 환경에서 넣으세요"
        out.append({"id": "qwen", "kind": "gateway", "label": config.QWEN_LABEL, "where": config.QWEN_WHERE,
                    "ok": not why, "why": why,
                    "models": gateway_models(), "default": config.QWEN_MODEL, "resume": resume_cmd("qwen")})
    if not config.CODEX_OFF:
        ok, why = codex_ready()
        dm, de = _codex_default()
        ms = codex_models()
        out.append({"id": "codex", "kind": "codex", "label": "Codex", "ok": ok, "why": why, "models": ms,
                    "default": dm if any(x["value"] == dm for x in ms) else "", "defaultEffort": de, "resume": resume_cmd("codex")})
    return out


# ---------------------------------------------------------------- 관문에 직접 물어 보기

def _post_messages(model, effort, timeout):
    body = {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "ping"}]}
    if effort:
        # Claude Code CLI 가 보내는 모양 그대로 — thinking(adaptive)이 함께 있어야 관문(LiteLLM)이 effort 를 모델의
        # reasoning_effort 로 넘긴다. output_config 만 보내면 관문이 그냥 버려서 안 받는 단계도 「됨」으로 나온다(12-16 실측).
        body["thinking"] = {"type": "adaptive"}
        body["output_config"] = {"effort": effort}
    key = config.read_key(config.QWEN_KEY_FILE)
    req = urllib.request.Request(config.QWEN_BASE_URL + "/v1/messages", data=json.dumps(body).encode(), method="POST", headers={
        "Content-Type": "application/json", "anthropic-version": "2023-06-01", "User-Agent": "bridge",
        "x-api-key": key, "Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
            return r.status, ""
    except urllib.error.HTTPError as e:
        return e.code, e.read(600).decode("utf-8", "replace").replace("\n", " ")[:300]
    except Exception as e:
        return 0, "%s: %s" % (type(e).__name__, e)


def probe(only=None, timeout=90, say=None):
    """관문 모델마다 effort 단계를 하나씩 보내 보고 받아 주는 단계를 efforts.json 에 적는다(한 번에 하나씩 — 열쇠의 동시 호출 한도를 아낀다).
    돌려주는 것: {모델: {"ok", "levels", "detail": {단계: "ok" | "HTTP 400 …"}, "error"}}"""
    say = say or (lambda *_: None)
    res = {}
    for mid, _label in config.QWEN_MODELS:
        if only and mid not in only:
            continue
        code, msg = _post_messages(mid, "", timeout)
        one = {"ok": code == 200, "levels": [], "detail": {}, "error": "" if code == 200 else "HTTP %s %s" % (code or "-", msg), "ts": time.time()}
        say("%s  기본 호출: %s" % (mid, "됨" if one["ok"] else one["error"]))
        if one["ok"]:
            for lv in PROBE_LEVELS:
                code, msg = _post_messages(mid, lv, timeout)
                one["detail"][lv] = "ok" if code == 200 else "HTTP %s %s" % (code or "-", msg)
                if code == 200:
                    one["levels"].append(lv)
                say("%s  effort=%-6s %s" % (mid, lv, one["detail"][lv][:120]))
        res[mid] = one
    done = {k: v for k, v in res.items() if v["ok"]}
    if done:
        cur = probed()
        cur.update(done)
        os.makedirs(config.DATA, exist_ok=True)
        tmp = _probe_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _probe_path())
    return res
