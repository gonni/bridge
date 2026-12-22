"""환경 설정 — 쓸 모델·보조 모델·GPU 를 화면(설정 › 환경)과 `bridge config` 에서 정한다.

값은 환경 변수와 같은 이름(BRIDGE_…)으로 자료 폴더의 setup.json 에 남고, deploy.env 보다 앞선다(server/config.py).
열쇠(관문·보조 모델)는 setup.json 이 아니라 따로 둔 파일(권한 600)에 적고, 화면에는 끝 네 글자만 돌려준다.
저장하면 곧바로 반영된다 — 서버를 다시 띄우지 않는다. 돌고 있는 세션은 다음에 뜰 때부터 새 값을 쓴다.
"""
import json
import os
import subprocess
import urllib.error
import urllib.request

from . import config, engines, gpu2

# 값의 꼴: text · url · bin(실행 파일 경로, off) · path · pairs(「a=이름, b=이름」) · int · float · ssh · choice:<값들>
FIELDS = {
    "BRIDGE_CLAUDE": "bin",
    "BRIDGE_CLAUDE_MODELS": "pairs",
    "BRIDGE_QWEN": "choice:,on,off",
    "BRIDGE_QWEN_BASE_URL": "url",
    "BRIDGE_QWEN_KEY": "path",
    "BRIDGE_QWEN_MODELS": "pairs",
    "BRIDGE_QWEN_EFFORTS": "text",
    "BRIDGE_QWEN_CTX": "text",
    "BRIDGE_QWEN_LABEL": "text",
    "BRIDGE_QWEN_WHERE": "text",
    "BRIDGE_QWEN_METRICS": "url",
    "BRIDGE_CODEX": "bin",
    "BRIDGE_HELPER": "choice:,llm,claude,off",
    "BRIDGE_LLM_URL": "url",
    "BRIDGE_LLM_MODEL": "text",
    "BRIDGE_LLM_KEY": "path",
    "BRIDGE_LOCAL_LLMS": "pairs",
    "BRIDGE_LOCAL_LLM_EFFORT": "text",
    "BRIDGE_LLM_PARALLEL": "int",
    "BRIDGE_HELPER_CLAUDE_MODEL": "text",
    "BRIDGE_HELPER_LABEL": "text",
    "BRIDGE_GPU_MODE": "choice:,api,ssh,local,off",
    "BRIDGE_GPU_NAME": "text",
    "BRIDGE_GPU_STATUS": "url",
    "BRIDGE_GPUQ": "url",
    "BRIDGE_GPU_SSH": "ssh",
    "BRIDGE_GPU_DASH_URL": "url",
    "BRIDGE_PUBLIC_URL": "url",
    "BRIDGE_LINK_DOMAIN": "text",
    "BRIDGE_USD_KRW": "float",
}
HELPER_KEY_DEFAULT = "~/.config/bridge/helper-llm.key"
SECRETS = ("qwen_key", "llm_key")


class Bad(ValueError):
    """받을 수 없는 값 — 글은 화면에 그대로 보인다."""


def _clean(key, val):
    kind = FIELDS[key]
    val = str(val).strip()
    if len(val) > 4000 or "\n" in val or "\r" in val or "\x00" in val:
        raise Bad("%s: 값이 너무 길거나 줄바꿈이 있습니다" % key)
    if not val:
        return ""
    if kind == "url" and not val.lower().startswith(("http://", "https://")):
        raise Bad("%s: 주소는 http:// 또는 https:// 로 시작합니다" % key)
    if kind == "ssh" and not gpu2.SSH_TARGET.match(val):
        raise Bad("ssh 대상은 user@host 꼴로 적습니다(포트는 host:2222)")
    if kind in ("int", "float"):
        try:
            n = (int if kind == "int" else float)(val)
        except ValueError:
            raise Bad("%s: 숫자를 적습니다" % key)
        if n < 0:
            raise Bad("%s: 0 이상이어야 합니다" % key)
    if kind.startswith("choice:") and val not in kind[7:].split(","):
        raise Bad("%s: %s 가운데 하나여야 합니다" % (key, kind[7:].strip(",").replace(",", " · ")))
    if kind == "pairs" and not config._pairs(val):
        raise Bad("%s: 「이름=화면 이름」을 쉼표로 이어 적습니다" % key)
    return val


def _secret_file(name):
    if name == "qwen_key":
        return config.QWEN_KEY_FILE
    return config.LLM_KEY_FILE or os.path.expanduser(HELPER_KEY_DEFAULT)


def _secret_view(name):
    path = _secret_file(name)
    key = config.read_key(path)
    return {"set": bool(key), "tail": key[-4:] if len(key) >= 12 else "", "file": path.replace(config.HOME, "~", 1)}


def view():
    """화면에 줄 것: 값마다 (지금 값, 어디서 왔는지) + 열쇠가 있는지 + 지금 계산된 상태. 열쇠 값은 나가지 않는다."""
    vals = {}
    for key in FIELDS:
        v, src = config.raw(key)
        vals[key] = {"value": v or "", "source": src}
    return {
        "values": vals,
        "secrets": {n: _secret_view(n) for n in SECRETS},
        "status": {
            "claude_bin": config.CLAUDE_BIN, "claude_found": os.path.isfile(config.CLAUDE_BIN), "claude_off": config.CLAUDE_OFF,
            "codex_bin": config.CODEX_BIN, "codex_off": config.CODEX_OFF, "codex": dict(zip(("ok", "why"), engines.codex_ready())),
            "qwen_on": config.QWEN_ON, "qwen_url": config.QWEN_BASE_URL, "qwen_models": engines.gateway_models() if config.QWEN_ON else [],
            "helper": engines.helper(), "llm_url": config.LLM_URL,
            "llm_key_shared": not config.LLM_KEY_FILE and bool(config.llm_key()),     # 관문 열쇠를 같이 쓰는 중
            "gpu_mode": config.GPU_MODE, "gpu_name": config.GPU_NAME,
            "engines": engines.catalog(),
            "file": config.SETUP_FILE.replace(config.HOME, "~", 1),
        },
    }


def save(values=None, secrets=None):
    """values: {BRIDGE_…: 글 | None(화면 값 지움)}, secrets: {"qwen_key" | "llm_key": 글(빈 글 = 지움)}. 바뀐 열쇠 이름 목록을 돌려준다."""
    changes = {}
    for key, val in (values or {}).items():
        if key not in FIELDS:
            raise Bad("모르는 설정입니다: %s" % key)
        changes[key] = None if val is None else _clean(key, val)
    secrets = {k: str(v).strip() for k, v in (secrets or {}).items() if k in SECRETS and v is not None}
    for v in secrets.values():
        if len(v) > 4000 or any(c in v for c in "\n\r\x00 "):
            raise Bad("열쇠에 빈칸이나 줄바꿈이 있습니다")
    if secrets.get("llm_key"):
        where = changes["BRIDGE_LLM_KEY"] if "BRIDGE_LLM_KEY" in changes else config.raw("BRIDGE_LLM_KEY")[0]
        if not where:
            changes["BRIDGE_LLM_KEY"] = HELPER_KEY_DEFAULT      # 보조 모델 열쇠를 처음 넣는다 — 둘 자리를 정한다
    if changes:
        config.save_setup(changes)
    for name, val in secrets.items():
        config.write_key(_secret_file(name), val)
    return sorted(changes) + sorted(secrets)


# ---------------------------------------------------------------- 연결 확인

def _http(url, headers=None, timeout=8):
    req = urllib.request.Request(url, headers=dict({"User-Agent": "bridge"}, **(headers or {})))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(2_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(600).decode("utf-8", "replace")
    except Exception as e:
        return 0, "%s: %s" % (type(e).__name__, getattr(e, "reason", None) or e)


def _model_ids(text):
    try:
        d = json.loads(text)
    except ValueError:
        return []
    rows = d.get("data") if isinstance(d, dict) else d
    return [str(x.get("id")) for x in rows or [] if isinstance(x, dict) and x.get("id")]


def _version(path):
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
        return (r.stdout or r.stderr).strip().splitlines()[0][:80] if (r.stdout or r.stderr).strip() else ""
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return ""


def _why(code, text):
    if code == 0:
        return "닿지 않습니다 — %s" % text[:160]
    if code in (401, 403):
        return "열쇠를 받아 주지 않습니다(HTTP %d)" % code
    return "HTTP %d %s" % (code, text.replace("\n", " ")[:120])


def check(what):
    """저장된 값으로 한 번 불러 본다 → {"ok", "msg", (models · levels …)}."""
    if what == "claude":
        if config.CLAUDE_OFF:
            return {"ok": False, "msg": "꺼 두었습니다"}
        if not os.path.isfile(config.CLAUDE_BIN):
            return {"ok": False, "msg": "Claude Code CLI를 찾지 못했습니다: %s" % config.CLAUDE_BIN}
        v = _version(config.CLAUDE_BIN)
        where = config.CLAUDE_BIN.replace(config.HOME, "~", 1)
        if not v:
            return {"ok": False, "msg": "%s — 실행되지 않습니다" % where}
        if engines.claude_login(wait=True) is False:
            return {"ok": False, "msg": "%s — %s · %s" % (where, v, engines.NEED_LOGIN)}
        return {"ok": True, "msg": "%s — %s" % (where, v)}
    if what == "codex":
        ok, why = engines.codex_ready()
        if not ok:
            return {"ok": False, "msg": why}
        return {"ok": True, "msg": "%s — %s · 모델 %d개" % (config.CODEX_BIN.replace(config.HOME, "~", 1), _version(config.CODEX_BIN), len(engines.codex_models()))}
    if what == "gateway":
        if not config.QWEN_ON:
            return {"ok": False, "msg": "모델 서버 주소를 먼저 정하세요"}
        key = config.read_key(config.QWEN_KEY_FILE)
        code, text = _http(config.QWEN_BASE_URL + "/v1/models", {"Authorization": "Bearer " + key, "x-api-key": key} if key else None)
        if code != 200:
            return {"ok": False, "msg": _why(code, text)}
        ids = _model_ids(text)
        miss = [m for m, _ in config.QWEN_MODELS if ids and m not in ids]
        return {"ok": not miss, "models": ids,
                "msg": ("모델 서버에 없는 모델: %s" % ", ".join(miss)) if miss else "연결됨 · 모델 서버의 모델 %d개" % len(ids)}
    if what == "efforts":
        if not config.QWEN_ON:
            return {"ok": False, "msg": "모델 서버 주소를 먼저 정하세요"}
        res = engines.probe(timeout=60)
        bad = ["%s: %s" % (m, r["error"][:120]) for m, r in res.items() if not r["ok"]]
        return {"ok": not bad, "levels": {m: r["levels"] for m, r in res.items() if r["ok"]},
                "msg": " / ".join(bad) if bad else " · ".join("%s = %s" % (m, "/".join(r["levels"]) or "없음") for m, r in res.items())}
    if what == "helper":
        mode = config.HELPER
        if mode == "off":
            return {"ok": False, "msg": "쓰지 않도록 돼 있습니다"}
        if mode == "claude":
            if not os.path.isfile(config.CLAUDE_BIN):
                return {"ok": False, "msg": "Claude Code CLI를 찾지 못했습니다: %s" % config.CLAUDE_BIN}
            if engines.claude_login(wait=True) is False:
                return {"ok": False, "msg": engines.NEED_LOGIN}
            return {"ok": True, "msg": "Claude Code CLI(%s)로 부릅니다" % config.HELPER_CLAUDE_MODEL}
        url = config.LLM_URL
        murl = url.split("/chat/completions")[0] + "/models" if "/chat/completions" in url else url
        code, text = _http(murl, {k: v for k, v in config.llm_headers(url).items() if k == "Authorization"})
        if code != 200:
            return {"ok": False, "msg": _why(code, text)}
        ids = _model_ids(text)
        if ids and config.LLM_MODEL not in ids:
            return {"ok": False, "models": ids, "msg": "이 주소에 「%s」 모델이 없습니다" % config.LLM_MODEL}
        return {"ok": True, "models": ids, "msg": "연결됨 · 모델 %s" % config.LLM_MODEL}
    if what == "gpu":
        mode = config.GPU_MODE
        if mode == "off":
            return {"ok": False, "msg": "꺼 두었습니다"}
        out, ok = [], True
        if mode != "api" or config.GPU_STATUS:
            try:
                d = gpu2.read_hw(timeout=12, fresh=True)
                out.append("GPU %d개: %s" % (len(d.get("gpus") or []), ", ".join(str(g.get("name") or "?").replace("NVIDIA ", "") for g in d.get("gpus") or [])))
            except Exception as e:
                ok = False
                out.append("상태를 읽지 못했습니다 — %s" % e)
        if mode == "api" and config.GPUQ:
            code, text = _http(config.GPUQ + "/api/state", timeout=5)
            ok = ok and code == 200
            out.append("작업 줄 연결됨" if code == 200 else "작업 줄: " + _why(code, text))
        return {"ok": ok, "msg": " · ".join(out)}
    raise Bad("무엇을 확인할지 모릅니다: %s" % what)
