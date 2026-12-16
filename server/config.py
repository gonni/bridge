"""설정값 — 환경 변수 BRIDGE_* 로 정한다. 전체 목록은 docs/configuration.md.

값은 ① 프로세스 환경 변수(launchd plist 등) ② 설치 폴더의 bridge.env(deploy_mac.sh 가 deploy.env 를 복사해 둠, 소스 폴더에서는 deploy.env) 순으로 찾는다.
bridge.env 덕분에 서버와 관리 명령(bin/bridge·tb)이 같은 설정을 본다.
"""
import os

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
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        else:
            v = v.split(" #", 1)[0].split("\t#", 1)[0].strip()     # 값 뒤 주석
        if k.startswith("BRIDGE_"):
            os.environ.setdefault(k, v)      # 이미 있는 환경 변수가 앞선다


_load_env_file()
VERSION = "1.0.0"

HOST = os.environ.get("BRIDGE_HOST", "127.0.0.1")
PORT = int(os.environ.get("BRIDGE_PORT", "8198"))
DATA = os.path.expanduser(os.environ.get("BRIDGE_DATA", "~/bridge-data"))
WEB = os.environ.get("BRIDGE_WEB") or os.path.join(ROOT, "web")

CLAUDE_BIN = os.path.expanduser(os.environ.get("BRIDGE_CLAUDE", "~/.local/bin/claude"))
CLAUDE_PROJECTS = os.path.join(HOME, ".claude", "projects")

# 로컬 모델(화면 이름 「Qwen4」) 경로: Claude Code → Anthropic 형식 관문(LiteLLM 등, /v1/messages) → vLLM 같은 추론 서버
QWEN_BASE_URL = os.environ.get("BRIDGE_QWEN_BASE_URL", "http://localhost:4000")
QWEN_KEY_FILE = os.path.expanduser(os.environ.get("BRIDGE_QWEN_KEY", "~/.config/bridge/local-llm.key"))
QWEN_MODEL = os.environ.get("BRIDGE_QWEN_MODEL", "qwen4-35b-a3b")
# 하루 사용량(입력 토큰·호출 수)은 vLLM 누적 지표(/metrics)를 직접 읽는다 — Bridge 밖에서 부른 호출까지 모두 포함. 비우면 끔
QWEN_METRICS = os.environ.get("BRIDGE_QWEN_METRICS", "")
# 업무 지도 자동화·대화 요약·한국어 정제가 부르는 로컬 모델(OpenAI 형식 chat/completions)
LLM_URL = os.environ.get("BRIDGE_LLM_URL", "http://127.0.0.1:8001/v1/chat/completions")
# 오늘 비용 산정 단가(USD / 100만 토큰): 입력(캐시 안 맞음), 캐시 적중 입력, 출력.
# 기준 = DeepInfra Qwen3.5-35B-A3B 공개가(2026-12 확인, 같은 35B-A3B급). 자체 장비라 실제로 내는 돈이 아니라 「API로 썼다면」 값.
QWEN_PRICE = [float(x) for x in os.environ.get("BRIDGE_QWEN_PRICE", "0.14,0.05,1.00").split(",")]
QWEN_PRICE_BASIS = os.environ.get("BRIDGE_QWEN_PRICE_BASIS", "DeepInfra Qwen3.5-35B-A3B 공개가")
USD_KRW = float(os.environ.get("BRIDGE_USD_KRW", "1450"))

# GPU 서버: 작업 줄(스케줄러) API · 장비 상태 API(docs/gpu-api.md 의 형식). 비우면 GPU 칸을 끈다. tools/mock_gpu.py 로 시험할 수 있다
GPUQ = os.environ.get("BRIDGE_GPUQ", "").rstrip("/")
GPU_STATUS = os.environ.get("BRIDGE_GPU_STATUS", "").rstrip("/")
GPU_NAME = os.environ.get("BRIDGE_GPU_NAME", "GPU")            # 화면에 보일 GPU 서버 이름
GPU_DASH_URL = os.environ.get("BRIDGE_GPU_DASH_URL", "")     # GPU 칸의 「자세히」 링크(없으면 숨김)

# 밖에서 여는 주소(로그인 링크 안내 등). 비우면 로컬 주소만 안내
PUBLIC_URL = os.environ.get("BRIDGE_PUBLIC_URL", "").rstrip("/")
# 링크 탭이 기본으로 보여 줄 「내 서비스」 도메인(하위 도메인 포함). 비우면 모든 주소를 보인다
LINK_DOMAIN = os.environ.get("BRIDGE_LINK_DOMAIN", "").strip().lower()
# 경로를 짧게 보일 때 떼는 앞부분(예: /Volumes/Work/)
PATH_STRIP = os.environ.get("BRIDGE_PATH_STRIP", "")
# 로그인 창의 숨은 사용자 이름 칸(비밀번호 관리자가 항목을 구분하는 값)
LOGIN_NAME = os.environ.get("BRIDGE_LOGIN_NAME", "bridge")
USAGE_KNOWN_ONLY = os.environ.get("BRIDGE_USAGE_KNOWN_ONLY") == "1"   # 시연·공유 화면용: 5시간 사용처·개발 서버 목록에 Bridge 프로젝트 폴더만
LANG = "en" if os.environ.get("BRIDGE_LANG", "ko").lower().startswith("en") else "ko"   # 화면·로컬 모델 글의 기본 언어(설정에서 바꿈)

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
