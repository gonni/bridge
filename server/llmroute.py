"""기능마다 어느 모델로 뒷일을 할지 — 「활성 로컬 모델」·「이 로컬 모델일 때만」·「Claude」·「끔」.

GPU 한 장에 로컬 모델을 번갈아 올리면(Qwen4 ↔ Muse) 둘이 동시에 떠 있지 않는다. 그래서 기능마다 고른다:

  active        지금 살아 있는 로컬 모델(BRIDGE_LOCAL_LLMS 앞쪽 것부터) — 모두 꺼져 있으면 쉰다
  model:<id>    그 로컬 모델이 떠 있을 때만 — 다른 모델이 떠 있으면 쉬었다가, 그 모델이 돌아오면 이어서
  claude        Claude Code CLI(`claude -p`, BRIDGE_HELPER_CLAUDE_MODEL) — 요금제 한도를 쓴다
  off           쓰지 않음

고른 값은 설정(store settings 의 llm_routes = {"*": 기본, 기능: 값})에 있다. 기능 칸이 비면 「*」, 그것도 비면
BRIDGE_HELPER 를 따른다(llm → active, claude → claude, off → off).
로컬 전용 기능(한국어 정제 · 결정 도우미의 페르소나 답 · 기획서의 「내 페르소나」 검토)은 Claude 를 고를 수 없다 — 고르면 active 로 돈다.
"""
import os

from . import config, llmstate, store

# (키, 화면 이름, Claude 를 고를 수 있나)
FEATURES = [
    ("titles", "대화 제목 짓기", True),
    ("tasks", "업무 지도(자리 정하기 · 진행 동기화)", True),
    ("digest", "한눈에 — 진행 현황 분석", True),
    ("sumup", "세션 요약", True),
    ("qsum", "긴 질의 요약", True),
    ("persona", "페르소나", True),
    ("decide", "결정 도우미", True),
    ("planrev", "기획서 페르소나 검토", True),
    ("kofix", "한국어 정제", False),
]
_KEYS = {k for k, _, _ in FEATURES}
_CLAUDE_OK = {k for k, _, c in FEATURES if c}
NO_LOCAL = "로컬 모델이 등록돼 있지 않습니다 — 설정 › 환경에서 정하세요"


def base():
    """기능·기본 칸을 모두 비웠을 때 — BRIDGE_HELPER 를 따른다."""
    return {"llm": "active", "claude": "claude"}.get(config.HELPER, "off")


def _routes():
    r = store.settings().get("llm_routes")
    return r if isinstance(r, dict) else {}


def choice(feature, local_only=False):
    """이 기능이 지금 따르는 값(active · model:<id> · claude · off)."""
    r = _routes()
    c = r.get(feature) or r.get("*") or base()
    if c == "claude" and (local_only or feature not in _CLAUDE_OK):
        c = "active" if config.LOCAL_LLMS else "off"
    return c


def _override(feature, rt):
    """개발용 환경 변수(BRIDGE_TASKS_LLM_URL/MODEL · BRIDGE_KOFIX_LLM_URL/MODEL)가 있으면 그 주소·모델로."""
    pre = "BRIDGE_KOFIX_LLM_" if feature == "kofix" else "BRIDGE_TASKS_LLM_"
    if os.environ.get(pre + "URL"):
        rt["url"] = os.environ[pre + "URL"]
    if os.environ.get(pre + "MODEL"):
        rt["model"] = rt["label"] = os.environ[pre + "MODEL"]
    return rt


def resolve(feature, local_only=False):
    """{"kind": "llm", "model", "url", "label", "effort"} | {"kind": "claude", "model", "label"}.
    못 쓰면 config.HelperOff(정해 둔 대로 꺼짐·없음) 또는 llmstate.Down(지금 꺼져 있음 — 켜지면 이어짐) — 둘 다 OSError."""
    c = choice(feature, local_only)
    if c == "off":
        raise config.HelperOff(config.HELPER_OFF_MSG)
    if c == "claude":
        if not os.path.isfile(config.CLAUDE_BIN):
            raise config.HelperOff("Claude Code CLI를 찾지 못했습니다: %s" % config.CLAUDE_BIN)
        return {"kind": "claude", "model": config.HELPER_CLAUDE_MODEL, "label": "Claude " + config.HELPER_CLAUDE_MODEL.capitalize()}
    if not config.LOCAL_LLMS:
        raise config.HelperOff(NO_LOCAL)
    if c.startswith("model:"):
        mid = c[6:]
        x = llmstate.find(mid)
        if not x:
            raise config.HelperOff("「%s」 모델이 등록돼 있지 않습니다 — 설정에서 다른 모델을 고르세요" % mid)
        llmstate.guard(mid)
    else:
        x = llmstate.active()
        if not x:
            raise llmstate.Down(llmstate.DOWN_MSG)
    return _override(feature, {"kind": "llm", "model": x["id"], "url": x["url"], "label": x["label"],
                               "effort": config.LOCAL_LLM_EFFORT.get(x["id"], "")})


def available(feature, local_only=False):
    """(쓸 수 있나, 못 쓰는 까닭, 쉬는 중인가) — 쉬는 중 = 정한 모델이 지금 꺼져 있을 뿐(켜지면 저절로 이어짐)."""
    try:
        resolve(feature, local_only)
        return True, "", False
    except llmstate.Down as e:
        return False, str(e), True
    except OSError as e:
        return False, str(e), False


def name(feature, local_only=False):
    """기록에 남길 모델 이름 — 지금 부르면 쓸 것(못 쓰면 고른 값)."""
    try:
        rt = resolve(feature, local_only)
        return ("claude:" + rt["model"]) if rt["kind"] == "claude" else rt["model"]
    except OSError:
        c = choice(feature, local_only)
        return c[6:] if c.startswith("model:") else c


def valid(v, feature="*"):
    if v in ("", "active", "off"):
        return True
    if v == "claude":
        return feature == "*" or feature in _CLAUDE_OK
    return v.startswith("model:") and len(v) < 200


def clean(raw):
    """화면에서 온 llm_routes 를 거른다 — 모르는 기능·값은 버린다(등록에서 빠진 모델 이름은 남겨 둔다: 다시 넣을 수 있게)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        k, v = str(k), str(v or "").strip()
        if (k == "*" or k in _KEYS) and v and valid(v, k):
            out[k] = v
    return out


def view():
    """화면에 줄 것: 고를 수 있는 값 + 기능마다 고른 값·지금 쓰는 모델·못 쓰는 까닭."""
    r = _routes()
    feats = []
    for k, lab, claude_ok in FEATURES:
        ok, why, paused = available(k)
        use = ""
        if ok:
            rt = resolve(k)
            use = rt["label"]
        feats.append({"key": k, "label": lab, "claude": claude_ok, "value": r.get(k, ""), "choice": choice(k),
                      "ok": ok, "why": why, "paused": paused, "use": use})
    chs = [{"value": "active", "label": "활성 로컬 모델"}]
    chs += [{"value": "model:" + x["id"], "label": "%s일 때만" % x["label"]} for x in config.LOCAL_LLMS]
    chs += [{"value": "claude", "label": "Claude " + config.HELPER_CLAUDE_MODEL.capitalize(), "claude": True},
            {"value": "off", "label": "쓰지 않음"}]
    # 등록에서 빠진 모델을 고른 칸이 있으면 그대로 보이게
    for v in set(r.values()):
        if v.startswith("model:") and not llmstate.find(v[6:]):
            chs.insert(-2, {"value": v, "label": "%s일 때만(등록 안 됨)" % v[6:]})
    return {"default": r.get("*", ""), "base": base(), "choices": chs, "features": feats,
            "claude_found": os.path.isfile(config.CLAUDE_BIN)}
