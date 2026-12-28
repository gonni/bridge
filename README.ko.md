# Bridge

[English](README.md) · **한국어**

**Claude Code와 내 로컬 LLM을 브라우저 하나로 쓰는 원격 작업대.**

Mac에 Bridge를 띄우면 휴대폰을 포함한 어느 브라우저에서든 그 Mac으로 코딩할 수 있습니다.
세션 하나가 곧 내 프로젝트 폴더에서 도는 진짜 [Claude Code](https://claude.com/claude-code) 프로세스입니다.

![Bridge: 왼쪽은 코딩 세션, 오른쪽은 GPU 서버 상태](docs/images/ko/hero.png)

## 무엇이 좋은가

| | |
| --- | --- |
| **세션마다 모델 고르기** | Claude · 내 GPU의 로컬 모델(Qwen 등) · Codex. 모델·effort·권한 방식을 입력창에서 바꿉니다 |
| **끊겨도 계속 도는 턴** | 서버가 다시 떠도, 브라우저를 닫아도 작업은 이어집니다 |
| **한도에 걸리면 자동 이어 하기** | Claude 한도가 초기화되면 Bridge가 알아서 「이어서 진행」을 보냅니다 |
| **선택은 페르소나가 · 되돌리기** | 이어 하다가 골라야 하면 내 페르소나가 대신 고릅니다(선택). 고르기 전 코드를 커밋해 두어 대화와 코드를 그 지점으로 되돌릴 수 있습니다 |
| **결정 도우미** | 긴 답 끝의 「어느 쪽으로 할까요?」를 객관식으로 뽑아 줍니다 |
| **한눈에 보기** | 오늘 움직인 세션마다 진행 상황 · 내가 정할 것 · 남은 일을 정리합니다 |
| **업무 지도** | 주제와 단계를 그래프로 그리고 대화와 연결해 진행을 맞춥니다 |
| **기획서 읽기 · 페르소나 검토** | 프로젝트에서 만든 HTML 기획서를 모아 읽고, 내 페르소나 · 처음 쓰는 사용자 · 개발자 같은 눈으로 검토받습니다 |
| **프로젝트 창** | 프로젝트마다 기획서 · 할 일 · 만든 문서 · 주소를 한곳에 모읍니다 |
| **GPU 모니터링** | 사용률 · VRAM · RAM · 작업 줄 · 로컬 모델 사용량 |
| **원격 작업 도구** | 터미널 · 파일 · git · 개발 서버 중계 · 파일 링크 · 앱 푸시 |

기능별 설명과 화면은 [기능 안내](docs/features.ko.md)에 있습니다.

## 빠른 시작

**필요한 것:** macOS · Python 3.13 · 로그인된 Claude Code CLI · tmux(권장)

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
./deploy_mac.sh restart     # ~/opt/bridge 에 설치하고 launchd로 띄움
bridge passwd               # 로그인 비밀번호(10자 이상)
open http://127.0.0.1:8198/
```

로그인한 뒤 **설정 › 환경 설정**에서 가진 것만 등록합니다. Claude만 있어도 됩니다.

설치 없이 둘러보기(가짜 GPU 서버 포함):

```bash
python3 tools/mock_gpu.py &
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try \
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 \
  python3 -m server.app &
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try python3 bin/bridge login-link   # 1회용 로그인 주소
```

밖에서 들어오려면 앞에 HTTPS 역방향 프록시를 둡니다 → [설치 안내](docs/setup.ko.md#밖에서-들어오기)

## 문서

| 문서 | 내용 |
| --- | --- |
| [기능 안내](docs/features.ko.md) | 화면별 기능과 쓰는 법 |
| [설치](docs/setup.ko.md) | 설치 · 처음 설정 · 역방향 프록시 · 보안 · 시험 |
| [설정](docs/configuration.ko.md) | 모든 `BRIDGE_*` 값과 화면 설정 |
| [구조](docs/architecture.ko.md) | 내부 동작 (고치려는 사람용) |
| [GPU 서버 API](docs/gpu-api.ko.md) | GPU 판이 읽는 API 형식 |

English: [README.md](README.md) · `docs/*.md`

## 알아 둘 점

- **한 사람이 자기 Mac에서 쓰는 도구입니다.** 로그인한 사람은 내 macOS 권한으로 명령을 돌릴 수 있습니다.
- **macOS 전용**입니다(launchd · caffeinate · zsh).
- 화면은 **한국어 · 영어**. 이미 저장된 제목·요약은 쓰인 언어 그대로 남습니다.
- 로컬 모델 엔진은 Qwen을 중심으로 만들었지만, 모델 서버가 내주는 모델이면 무엇이든 됩니다.
- Codex 엔진은 도구마다 허락을 묻지 않고(권한 방식 = 샌드박스), 곁 대화가 없습니다.
- GPU 판은 SSH로 `nvidia-smi`를 읽거나 [GPU 서버 API](docs/gpu-api.ko.md)가 있어야 보입니다. 만든 사람의 스케줄러는 이 저장소에 없습니다.

## 라이선스

[MIT](LICENSE). 함께 넣은 브라우저 라이브러리는 각자의 라이선스를 따릅니다 — [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Bridge는 독립 프로젝트이며 Anthropic · Qwen 제작자와 관계가 없습니다.
