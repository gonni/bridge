"""설정값 — 환경 변수 BRIDGE_* 로 정한다. 전체 목록은 docs/configuration.md.

모델·보조 모델·GPU 같은 「환경」 값은 화면(설정 › 환경)이나 `bridge config` 로도 바꾼다. 그 값은 자료 폴더의 setup.json 에 같은 이름
(BRIDGE_…)으로 남고 환경 변수보다 앞선다. 바꾸면 reload() 가 아래 값을 다시 계산하므로 서버를 다시 띄우지 않아도 된다 —
그래서 다른 모듈은 값을 복사해 두지 말고 쓸 때마다 config.X 로 읽는다.

값은 ① 프로세스 환경 변수(launchd plist 등) ② 설치 폴더의 bridge.env(deploy_mac.sh 가 deploy.env 를 복사해 둠, 소스 폴더에서는 deploy.env) 순으로 찾는다.
bridge.env 덕분에 서버와 관리 명령(bin/bridge·tb)이 같은 설정을 본다.
"""
import json
import os
import re
import threading

HOME = os.path.expanduser("~")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_env_file():
    # 설치본은 bridge.env, 소스 폴더에서 바로 돌릴 때(시험 등)는 deploy.env 를 그대로 읽는다
    lines = None
    for path in ([os.environ["BRIDGE_ENV_FILE"]] if os.environ.get("BRIDGE_ENV_FILE")
                 else [os.path.join(ROOT, "bridge.env"), os.path.join(ROOT, "deploy.env")]):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            break
        except OSError:
            continue
    if lines is None:
        return
    for ln in lines:
        ln = ln.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        k = k.replace("export ", "").strip()
        v = v.strip()
        if v[:1] in ("\"", "'") and v.find(v[0], 1) > 0:
            v = v[1:v.find(v[0], 1)]                               # 따옴표로 싼 값(뒤에 주석이 있어도 된다)
        else:
            v = (" " + v).split(" #", 1)[0].split("\t#", 1)[0].strip()     # 값 뒤 주석(값이 비고 주석만 있어도)
        if k.startswith("BRIDGE_"):
            os.environ.setdefault(k, v)      # 이미 있는 환경 변수가 앞선다


_load_env_file()
VERSION = "1.0.0"

HOST = os.environ.get("BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("BRIDGE_PORT", "8198"))
DATA = os.path.expanduser(os.environ.get("BRIDGE_DATA", "~/bridge-data"))
WEB = os.environ.get("BRIDGE_WEB") or os.path.join(ROOT, "web")

CLAUDE_PROJECTS = os.path.join(HOME, ".claude", "projects")
SETUP_FILE = os.path.join(DATA, "setup.json")
_setup = {}            # 화면에서 정한 값 {BRIDGE_…: 글}
_OFF = ("off", "0", "no", "false", "none")


def _first_file(cands):
    return next((os.path.expanduser(p) for p in cands if p and os.path.isfile(os.path.expanduser(p))), "")


def _pairs(raw, bare=True):
    """「값=이름, 값2=이름2」 → [(값, 이름)]. bare: 「=이름」이 없으면 값을 이름으로(아니면 빈 글)."""
    out = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        k, _, v = part.partition("=")
        out.append((k.strip(), v.strip() or (k.strip() if bare else "")))
    return out


def raw(key):
    """(값, 어디서 왔는지) — 화면에서 정한 값("ui") → 환경 변수·deploy.env("env") → 없음(None, "default")."""
    if key in _setup:
        return _setup[key], "ui"
    if key in os.environ:
        return os.environ[key], "env"
    return None, "default"


def _e(key, default=""):
    v = raw(key)[0]
    return default if v is None else v


def _num(key, default, cast=float):
    try:
        return cast(_e(key, "") or default)
    except (TypeError, ValueError):
        return default


def _bin(val, cands):
    """실행 파일 경로 — 정한 값이 있으면 그것(이름만 적으면 PATH에서), 없으면 후보 가운데 처음 있는 것."""
    import shutil
    if val:
        val = os.path.expanduser(val)
        return val if os.sep in val else (shutil.which(val) or val)
    return _first_file(cands) or ""


_BIN_DIRS = (os.path.join(HOME, ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")


def _apply():
    """환경 값 계산 — 서버가 뜰 때와 설정을 바꿀 때마다."""
    g = globals()
    import shutil

    # --- Claude(Claude Code CLI). 관문 모델도 같은 CLI 로 돈다
    c = _e("BRIDGE_CLAUDE", "")
    g["CLAUDE_OFF"] = c.lower() in _OFF
    g["CLAUDE_BIN"] = "" if c.lower() in _OFF else (
        _bin(c, [os.path.join(d, "claude") for d in _BIN_DIRS]) or shutil.which("claude") or os.path.join(HOME, ".local/bin/claude"))
    # CLI 가 알려 주는 목록에 없는 모델을 더 등록한다: "claude-opus-5-5=Opus 5.5, …" (모델 id=화면 이름)
    g["CLAUDE_MODELS"] = _pairs(_e("BRIDGE_CLAUDE_MODELS", ""))

    # --- 관문 모델(세션 엔진 「qwen」): Claude Code → Anthropic 형식 관문(LiteLLM 등, /v1/messages) → vLLM 같은 추론 서버.
    # 내 GPU 서버든 회사 LLM 게이트웨이든 같다. 모델은 여러 개를 둘 수 있고 세션마다 고른다(첫 번째가 기본).
    # 주소를 정했을 때만 엔진이 생긴다(BRIDGE_QWEN=on 이면 주소 없이도 localhost:4000, off 면 숨김)
    sw = _e("BRIDGE_QWEN", "").lower()
    url = _e("BRIDGE_QWEN_BASE_URL", "").strip().rstrip("/")
    g["QWEN_ON"] = sw not in _OFF and bool(url or sw in ("on", "1", "yes", "true"))
    g["QWEN_BASE_URL"] = url or "http://localhost:4000"
    g["QWEN_KEY_FILE"] = os.path.expanduser(_e("BRIDGE_QWEN_KEY", "") or "~/.config/bridge/local-llm.key")
    # BRIDGE_QWEN_MODELS="qwen4-35b=Qwen4 35B, qwen3.8-27b=Qwen3.8 27B" (관문에 등록한 이름=화면 이름). 예전 BRIDGE_QWEN_MODEL(하나)도 된다
    g["QWEN_MODELS"] = _pairs(_e("BRIDGE_QWEN_MODELS", "") or _e("BRIDGE_QWEN_MODEL", "") or "qwen4-35b-a3b")
    g["QWEN_MODEL"] = QWEN_MODELS[0][0]                      # 기본 모델
    g["QWEN_LABEL"] = _e("BRIDGE_QWEN_LABEL", "") or "Qwen"  # 엔진 고르기 칸에 보일 이름
    g["QWEN_WHERE"] = _e("BRIDGE_QWEN_WHERE", "")            # 모델이 도는 곳 이름(「Qwen (사내)」의 괄호 안). 비우면 GPU 서버 이름 또는 「로컬」
    # 모델마다 되는 effort 단계: BRIDGE_QWEN_EFFORTS="qwen4-35b=low/high/xhigh, qwen3.8-27b=low/medium/high, *=low/medium/high"
    # (*= 는 나머지 모두, 값을 비우면 그 모델은 effort를 보내지 않음). 정하지 않은 모델은 `bridge models --probe` 로 관문에 직접 물어 본 결과,
    # 그것도 없으면 server/engines.py 의 예비 값을 쓴다.
    g["QWEN_EFFORTS"] = {k: [x.strip() for x in v.replace("|", "/").split("/") if x.strip()]
                         for k, v in _pairs(_e("BRIDGE_QWEN_EFFORTS", ""), bare=False)}
    # 모델마다의 맥락 한도(토큰): BRIDGE_QWEN_CTX="qwen4-35b-a3b=262144, *=131072" (*= 는 나머지 모두).
    # 「128K」·「128k」 같은 짧은 표기도 받는다(×1024).
    # 관문 모델은 Claude Code CLI 가 contextWindow 를 알려 주지 않아 화면이 한도를 모른다 — 정한 값으로 맥락 %를 보여 준다.
    g["QWEN_CTX"] = {}
    for k, v in _pairs(_e("BRIDGE_QWEN_CTX", "")):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kKmM]?)", v.strip())
        if not m:
            continue
        unit = m.group(2).lower()
        n = int(float(m.group(1)) * (1024 if unit == "k" else 1024 ** 2 if unit == "m" else 1))
        if n > 0:
            g["QWEN_CTX"][k] = n
    # 하루 사용량(입력 토큰·호출 수)은 vLLM 누적 지표(/metrics)를 직접 읽는다 — Bridge 밖에서 부른 호출까지 모두 포함. 비우면 끔
    g["QWEN_METRICS"] = _e("BRIDGE_QWEN_METRICS", "").strip()

    # --- 보조 모델: 제목 짓기·요약·업무 지도·진행 현황 같은 뒷일을 맡는 모델.
    #   llm    OpenAI 형식 주소(BRIDGE_LLM_URL)로 부른다 — 로컬 모델·사내 게이트웨이
    #   claude Claude Code CLI(`claude -p`)로 부른다 — 로컬 모델이 없을 때. 요금제 한도를 쓴다
    #   off    쓰지 않는다 — 뒷일 기능은 꺼지고 나머지는 그대로 돈다
    # 정하지 않으면: 주소가 있으면 llm, 없으면 off
    lurl = _e("BRIDGE_LLM_URL", "").strip()
    mode = _e("BRIDGE_HELPER", "").lower()
    if mode not in ("llm", "claude", "off"):
        mode = "llm" if lurl else "off"
    g["HELPER"] = mode
    g["LLM_URL"] = lurl or "http://127.0.0.1:8001/v1/chat/completions"
    g["LLM_MODEL"] = _e("BRIDGE_LLM_MODEL", "").strip() or QWEN_MODEL
    # 그 주소가 열쇠를 요구하면(회사 게이트웨이 등) 열쇠가 든 파일. 정하지 않으면: 주소가 관문과 같은 서버일 때만 관문 열쇠를 쓴다
    g["LLM_KEY_FILE"] = os.path.expanduser(_e("BRIDGE_LLM_KEY", ""))
    g["HELPER_CLAUDE_MODEL"] = _e("BRIDGE_HELPER_CLAUDE_MODEL", "").strip() or "haiku"
    g["HELPER_LABEL"] = _e("BRIDGE_HELPER_LABEL", "").strip()
    # 로컬 모델 여러 개(GPU 한 장에 번갈아 올리는 경우 등): BRIDGE_LOCAL_LLMS="qwen4-35b-a3b=http://gpu:8001/v1, muse-glimmer-1.5=http://gpu:8002/v1"
    # (모델 이름=OpenAI 형식 주소, 앞에 적은 것이 먼저). 각각 살아 있는지 server/llmstate.py 가 지켜보고,
    # 기능마다 「활성 로컬 모델 · 이 모델일 때만 · Claude · 끔」을 고른다(server/llmroute.py). 비우면 BRIDGE_LLM_URL·BRIDGE_LLM_MODEL 하나
    loc = []
    for mid, u in _pairs(_e("BRIDGE_LOCAL_LLMS", ""), bare=False):
        u = u.strip().rstrip("/")
        if not mid or not u.lower().startswith(("http://", "https://")):
            continue
        if not u.endswith("/chat/completions"):
            u += "/chat/completions"
        loc.append((mid, u))
    if not loc and lurl:
        loc = [(g["LLM_MODEL"], lurl)]
    labels = dict(QWEN_MODELS)
    # 살아 있는지 볼 주소를 따로 둘 때(호출은 LiteLLM 같은 관문으로, 확인은 모델 서버로): BRIDGE_LOCAL_LLM_HEALTH="qwen4-35b-a3b=http://gpu:8001/v1/models".
    # 관문의 /models 는 모델 서버가 꺼져도 이름을 돌려주므로 확인용으로 맞지 않다. 비우면 호출 주소의 /models
    health = {k: v.strip() for k, v in _pairs(_e("BRIDGE_LOCAL_LLM_HEALTH", ""), bare=False) if v.strip().lower().startswith(("http://", "https://"))}
    g["LOCAL_LLMS"] = [{"id": m, "url": u, "health": health.get(m, ""), "label": labels.get(m) if labels.get(m) not in (None, m) else m} for m, u in loc]
    # 뒷일 호출에 보낼 reasoning_effort(추론이 늘 켜진 모델용): "muse-glimmer-1.5=low". 정하지 않은 모델은 보내지 않는다
    g["LOCAL_LLM_EFFORT"] = {k: v for k, v in _pairs(_e("BRIDGE_LOCAL_LLM_EFFORT", ""), bare=False) if v}
    # 오늘 비용 산정 단가(USD / 100만 토큰): 입력(캐시 안 맞음), 캐시 적중 입력, 출력.
    # 기준 = DeepInfra Qwen3.5-35B-A3B 공개가(2026-12 확인, 같은 35B-A3B급). 자체 장비라 실제로 내는 돈이 아니라 「API로 썼다면」 값.
    try:
        g["QWEN_PRICE"] = [float(x) for x in (_e("BRIDGE_QWEN_PRICE", "") or "0.14,0.05,1.00").split(",")]
    except ValueError:
        g["QWEN_PRICE"] = [0.14, 0.05, 1.00]
    g["QWEN_PRICE_BASIS"] = _e("BRIDGE_QWEN_PRICE_BASIS", "") or "DeepInfra Qwen3.5-35B-A3B 공개가"
    g["USD_KRW"] = _num("BRIDGE_USD_KRW", 1450.0)

    # --- Codex(세션 엔진 「codex」): OpenAI Codex CLI 를 그대로 띄운다(server/codexshim.py). 로그인·모델 목록은 Codex 자신의 것(~/.codex).
    # 실행 파일은 PATH → ChatGPT 데스크톱 앱 안의 것 순으로 찾는다. BRIDGE_CODEX=off 면 엔진을 숨긴다.
    cx = _e("BRIDGE_CODEX", "")
    g["CODEX_OFF"] = cx.lower() in _OFF
    g["CODEX_BIN"] = "" if CODEX_OFF else _bin(cx, [os.path.join(d, "codex") for d in _BIN_DIRS] + [
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex", "/Applications/Codex.app/Contents/Resources/codex"])
    g["CODEX_HOME"] = os.path.expanduser(os.environ.get("CODEX_HOME", "~/.codex"))

    # 보조 모델을 한꺼번에 몇 번까지 부를지(진행 현황 4갈래 · 페르소나 6갈래 · 업무 지도 … 를 모두 합쳐). 0 = 제한 없음.
    # 여럿이 쓰는 게이트웨이는 열쇠마다 동시 호출 한도가 있다 — 코딩 세션이 쓸 몫을 남겨 둔다
    n = max(0, _num("BRIDGE_LLM_PARALLEL", 0, int))
    if n != g.get("LLM_PARALLEL"):
        g["LLM_PARALLEL"] = n
        g["_llm_gate"] = threading.BoundedSemaphore(n) if n > 0 else None

    # --- GPU 정보를 어디서 얻나(server/gpu2.py)
    #   api    GPU 장비의 JSON API(docs/gpu-api.md) — 상태 API · 작업 줄 API
    #   ssh    ssh 로 들어가 nvidia-smi 를 읽는다(BRIDGE_GPU_SSH=user@host, 열쇠 로그인이 돼 있어야 한다)
    #   local  이 장비의 nvidia-smi
    #   off    GPU 칸을 끈다
    # 정하지 않으면: API 주소가 있으면 api, ssh 대상이 있으면 ssh, 둘 다 없으면 off
    g["GPUQ"] = _e("BRIDGE_GPUQ", "").strip().rstrip("/")
    g["GPU_STATUS"] = _e("BRIDGE_GPU_STATUS", "").strip().rstrip("/")
    g["GPU_SSH"] = _e("BRIDGE_GPU_SSH", "").strip()
    gm = _e("BRIDGE_GPU_MODE", "").lower()
    if gm not in ("api", "ssh", "local", "off"):
        gm = "api" if (GPUQ or GPU_STATUS) else "ssh" if GPU_SSH else "off"
    g["GPU_MODE"] = gm
    g["GPU_NAME"] = _e("BRIDGE_GPU_NAME", "") or "GPU"       # 화면에 보일 GPU 서버 이름
    g["GPU_DASH_URL"] = _e("BRIDGE_GPU_DASH_URL", "").strip()  # GPU 칸의 「자세히」 링크(없으면 숨김)

    # 밖에서 여는 주소(로그인 링크 안내 등). 비우면 로컬 주소만 안내
    g["PUBLIC_URL"] = _e("BRIDGE_PUBLIC_URL", "").strip().rstrip("/")
    # 링크 탭이 기본으로 보여 줄 「내 서비스」 도메인(하위 도메인 포함). 비우면 모든 주소를 보인다
    g["LINK_DOMAIN"] = _e("BRIDGE_LINK_DOMAIN", "").strip().lower()


def load_setup():
    global _setup
    try:
        with open(SETUP_FILE, encoding="utf-8") as f:
            d = json.load(f)
        _setup = {k: str(v) for k, v in d.items() if k.startswith("BRIDGE_") and v is not None}
    except (OSError, ValueError, AttributeError):
        _setup = {}


def save_setup(changes):
    """{BRIDGE_…: 글 | None} — None 은 화면에서 정한 값을 지운다(환경 변수·기본값으로 돌아감). 저장하고 곧바로 다시 계산한다."""
    cur = dict(_setup)
    for k, v in changes.items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = str(v)
    os.makedirs(DATA, exist_ok=True)
    tmp = SETUP_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cur, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, SETUP_FILE)
    reload()


def reload():
    global _setup_seen
    _setup_seen = _setup_mtime()
    load_setup()
    _apply()


def _setup_mtime():
    try:
        return os.stat(SETUP_FILE).st_mtime_ns
    except OSError:
        return 0


def reload_if_changed():
    """setup.json 이 밖에서 바뀌었으면(`bridge config set …`) 다시 읽는다. 바뀌었으면 True."""
    if _setup_mtime() == _setup_seen:
        return False
    reload()
    return True


def setup_values():
    return dict(_setup)


class HelperOff(OSError):
    """보조 모델을 쓰지 않도록 돼 있다(BRIDGE_HELPER=off 또는 아무것도 정하지 않음). OSError 라서 「닿지 않음」과 같은 길로 처리된다."""


HELPER_OFF_MSG = "자동 정리 모델이 설정되지 않았습니다 — 설정 › 환경에서 정하세요"


class llm_slot:
    """with config.llm_slot(): … — 보조 모델 호출 한 번의 자리(한도가 차 있으면 기다린다)."""

    def __enter__(self):
        self.gate = _llm_gate
        if self.gate:
            self.gate.acquire()

    def __exit__(self, *_):
        if self.gate:
            self.gate.release()


def read_key(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_key(path, value):
    """열쇠를 파일에 적는다(권한 600, 폴더 700). 빈 값이면 파일을 지운다."""
    path = os.path.expanduser(path)
    if not value:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value.strip() + "\n")
    os.replace(tmp, path)


def llm_key(url=None):
    """보조 모델 주소에 쓸 열쇠 — 따로 정한 파일, 없으면 주소가 관문과 같은 서버일 때 관문 열쇠."""
    key = read_key(LLM_KEY_FILE) if LLM_KEY_FILE else ""
    if not key:
        from urllib.parse import urlsplit
        url = url or LLM_URL
        if urlsplit(url).netloc and urlsplit(url).netloc == urlsplit(QWEN_BASE_URL).netloc:
            key = read_key(QWEN_KEY_FILE)
    return key


def llm_headers(url=None):
    """보조 모델(OpenAI 형식)을 부를 때의 머리글 — 열쇠가 있으면 Bearer 로 붙인다."""
    h = {"Content-Type": "application/json", "User-Agent": "bridge"}
    key = llm_key(url)
    if key:
        h["Authorization"] = "Bearer " + key
    return h


LLM_PARALLEL = None
_llm_gate = None
_setup_seen = 0
reload()

# 경로를 짧게 보일 때 떼는 앞부분(예: /Volumes/Work/)
PATH_STRIP = os.environ.get("BRIDGE_PATH_STRIP", "")
# 로그인 창의 숨은 사용자 이름 칸(비밀번호 관리자가 항목을 구분하는 값)
LOGIN_NAME = os.environ.get("BRIDGE_LOGIN_NAME", "bridge")
USAGE_KNOWN_ONLY = os.environ.get("BRIDGE_USAGE_KNOWN_ONLY") == "1"   # 시연·공유 화면용: 5시간 사용처·개발 서버 목록에 Bridge 프로젝트 폴더만
# 화면·보조 모델 글의 기본 언어(설정 창에서 바꿈). 정하지 않으면 시스템 언어(LANG)를 따른다 — 한국어가 아니면 영어
_lang = (os.environ.get("BRIDGE_LANG") or os.environ.get("LC_ALL") or os.environ.get("LANG") or "ko").lower()
LANG = "ko" if _lang.startswith(("ko", "c.", "posix")) or _lang == "c" else "en"

# launchd로 돌 때만 plist가 넣어 준다(시험 서버는 비어 있음). Bridge 세션·웹 터미널 안에서 deploy_mac.sh restart 를 부르면
# 바로 재시작하지 않고(그 턴이 자기 서버와 함께 죽는다) 이 파일만 남기고, 돌고 있는 턴이 없을 때 서버가 launchd로 다시 뜬다.
LAUNCHD_LABEL = os.environ.get("BRIDGE_LAUNCHD_LABEL", "")
RESTART_REQUEST = os.path.join(DATA, "restart.request")

# 세션의 claude 는 tmux 세션 안의 붙잡이(server/holder.py)가 살려 두고, 서버와는 파일로 주고받는다(12-07) —
# 서버가 죽거나 다시 떠도 턴이 계속되고, 다시 뜬 서버가 이어서 붙는다. 실행 폴더 = RUNS/<세션>.<시각>/
RUNS = os.path.join(DATA, "runs")
TMUX_BIN = os.environ.get("BRIDGE_TMUX_BIN") or next(
    (p for p in ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux", "/usr/bin/tmux") if os.path.exists(p)), "")
TMUX_SOCKET = os.environ.get("BRIDGE_TMUX") or ("bridge" if PORT == 8198 else "bridge-%d" % PORT)

UPLOAD_MAX =300 * 1024 * 1024
INLINE_IMAGE_MAX = 3_500_000          # 이보다 큰 그림은 줄여서 넣는다(API 한도 5MB, base64 늘어남 고려)
SESSION_DAYS = 30


def ensure_dirs():
    for d in (DATA, os.path.join(DATA, "uploads"), os.path.join(DATA, "logs"), RUNS):
        os.makedirs(d, exist_ok=True)
    try:
        os.chmod(DATA, 0o700)
    except OSError:
        pass
