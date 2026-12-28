# 설정

[English](configuration.md) · **한국어**

## 어디에 적나

| 순서 | 곳 | 언제 |
| --- | --- | --- |
| 1 | **화면 › 설정 › 환경 설정** 또는 `bridge config` → `~/bridge-data/setup.json` | 모델 · GPU · 공개 주소. 저장하면 바로 반영 |
| 2 | 환경 변수 · `deploy.env`(설치 때 `bridge.env`로 복사) | 서버 주소 · 포트 · 자료 폴더 같은 설치 값 |
| 3 | 기본값 | 아무것도 없으면 Claude(와 깔려 있으면 Codex)만 |

- 위가 아래보다 앞섭니다. `deploy.env`는 `deploy.env.example`에서 시작하고, 고친 뒤 `./deploy_mac.sh restart`.
- 화면에서 정할 수 있는 값: 아래 「엔진과 모델」「GPU 서버」 표 + `BRIDGE_PUBLIC_URL` · `BRIDGE_LINK_DOMAIN` · `BRIDGE_USD_KRW`.
- 열쇠는 `setup.json`이 아니라 따로 둔 파일(권한 600)에 저장되고, 화면에는 끝 4자만 보입니다.
- `bridge config` · `bridge config set 이름 값` · `bridge config unset 이름` · `bridge config key qwen|llm` · `bridge config check`.
- 돌고 있는 세션은 다음에 뜰 때부터 새 값을 씁니다.

## 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_HOST` | `127.0.0.1` | 듣는 주소. 루프백에 두고 역방향 프록시를 쓰세요 |
| `BRIDGE_PORT` | `8198` | 듣는 포트 |
| `BRIDGE_DATA` | `~/bridge-data` | 자료 폴더 |
| `BRIDGE_PUBLIC_URL` | | 공개 주소(로그인 링크 · 설정 창에 표시) |
| `BRIDGE_LOGIN_NAME` | `bridge` | 로그인 창의 숨은 사용자 이름(비밀번호 관리자 구분용) |
| `BRIDGE_CLAUDE` | 자동 | Claude Code CLI 위치. `off` = Claude 엔진 끔 |
| `BRIDGE_TMUX_BIN` | 자동 | tmux 위치. 비우면 분리된 프로세스로 띄움 |
| `BRIDGE_TMUX` | `bridge` | tmux 소켓 이름(다른 포트는 `bridge-<포트>`) |
| `BRIDGE_ARCHIVE` | `~/bridge-archive` | 보관한 세션을 옮기는 곳 |
| `BRIDGE_LINK_DOMAIN` | | 링크 탭이 기본으로 보일 내 도메인 |
| `BRIDGE_PATH_STRIP` | | 업무 지도에서 폴더 앞부분을 떼고 보임(예: `/Volumes/Work/`) |
| `BRIDGE_LANG` | 시스템 언어 | 기본 화면 언어 `ko` · `en` |
| `BRIDGE_USAGE_KNOWN_ONLY` | | `1` = 시연용: 사용처 · 개발 서버 목록에 Bridge 프로젝트만 |
| `BRIDGE_ENV_FILE` | | `bridge.env` 대신 읽을 파일 |

`deploy_mac.sh`만 쓰는 값: `BRIDGE_DEST`(`~/opt/bridge`) · `BRIDGE_LABEL`(`io.github.gonni.bridge`) · `PY`(`/opt/homebrew/bin/python3.13`).

## 엔진과 모델

`bridge models`로 지금 고를 수 있는 것을 봅니다.

**Claude · Codex**

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_CLAUDE_MODELS` | | CLI 목록에 없는 모델 더하기. `모델 id=화면 이름,…` |
| `BRIDGE_CODEX` | PATH → ChatGPT 앱 | Codex CLI 경로. `off` = 끔 |

**로컬 모델(대화 엔진)** — 같은 Claude Code CLI를 내 모델 서버로 돌립니다.

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_QWEN_BASE_URL` | | Anthropic 형식 서버(`/v1/messages`). **정해야 엔진이 생김** |
| `BRIDGE_QWEN_KEY` | `~/.config/bridge/local-llm.key` | 열쇠 파일 |
| `BRIDGE_QWEN_MODELS` | `qwen4-35b-a3b` | `모델=화면 이름,…` 맨 앞이 기본 |
| `BRIDGE_QWEN_EFFORTS` | `--probe` 결과 | `모델=low/high/xhigh, *=…` |
| `BRIDGE_QWEN_CTX` | 100만 | 맥락 한도. `모델=256K, *=131072`. 10만 이상이면 그 앞에서 자동 압축 |
| `BRIDGE_QWEN` | 주소가 있으면 켬 | `on` · `off` |
| `BRIDGE_QWEN_LABEL` · `BRIDGE_QWEN_WHERE` | `Qwen` · GPU 이름 | 엔진 단추 이름 · 어디서 도는지 |

**자동 정리 모델** — 제목 · 요약 · 업무 지도 · 한눈에 등.

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_HELPER` | 주소가 있으면 `llm` | `llm` · `claude`(요금제 한도 사용) · `off` |
| `BRIDGE_LLM_URL` | | OpenAI 형식 주소(`…/v1/chat/completions`) |
| `BRIDGE_LLM_MODEL` | 서버 기본 | 부를 모델 |
| `BRIDGE_LLM_KEY` | 로컬 모델 열쇠 | 열쇠 파일(같은 호스트면 생략 가능) |
| `BRIDGE_LOCAL_LLMS` | 위 주소 하나 | 로컬 모델 여럿. `모델=주소(…/v1),…` 앞쪽이 먼저. 살아 있는 것을 따라감 |
| `BRIDGE_LOCAL_LLM_HEALTH` | | 살아 있는지만 볼 주소(`모델=http://gpu:8001/v1/models`). 관문 뒤에 둘 때 |
| `BRIDGE_LOCAL_LLM_EFFORT` | | 보낼 `reasoning_effort`(`모델=low`) |
| `BRIDGE_LLM_PARALLEL` | 제한 없음 | 동시 호출 상한 |
| `BRIDGE_HELPER_CLAUDE_MODEL` | `haiku` | `claude`일 때 모델 |
| `BRIDGE_HELPER_LABEL` | 자동 | 화면에 보일 이름 |
| `BRIDGE_TASKS_LLM_URL` · `_MODEL` | 위와 같음 | 업무 지도 · 요약만 따로 |
| `BRIDGE_KOFIX_LLM_URL` · `_MODEL` | 위와 같음 | 한국어 정제만 따로 |

기능마다 어느 모델을 쓸지는 화면 **설정 › 뒷일 모델**에서 고릅니다(활성 로컬 모델 · 특정 모델일 때만 · Claude · 끔).

**한눈에 — Claude로 분석할 때**

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_DIGEST_API_MODEL` | `claude-opus-5-5` | 먼저 부르는 Messages API 모델. 비우면 API 안 씀 |
| `BRIDGE_DIGEST_API_EFFORT` | `medium` | 그 호출의 effort |
| `BRIDGE_ANTHROPIC_KEY` | `ant auth login` | API 키 파일 |
| `BRIDGE_ANT` | PATH | `ant` 명령 경로 |
| `BRIDGE_DIGEST_CLAUDE_MODEL` | `sonnet` | API가 안 될 때 `claude -p` 모델 |

**사용량 · 한도**

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_QWEN_METRICS` | | vLLM `/metrics` 주소. 비우면 Bridge가 부른 호출만 셈 |
| `BRIDGE_QWEN_PRICE` | `0.14,0.05,1.00` | 「API였다면」 단가(100만 토큰당 USD: 입력, 캐시 입력, 출력) |
| `BRIDGE_QWEN_PRICE_BASIS` | 35B급 공개가 | 단가 기준 설명 |
| `BRIDGE_USD_KRW` | `1450` | 환율 |
| `BRIDGE_RATE_PROBE` | 켬 | 시작할 때 한도 값이 없으면 Haiku로 확인. `off` = 끔 |

## GPU 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_GPU_MODE` | 자동 | `api` · `ssh` · `local`(이 장비 `nvidia-smi`) · `off` |
| `BRIDGE_GPU_SSH` | | `user@host`(포트는 `host:2222`). 열쇠 로그인 필요, 장비에 설치할 것 없음 |
| `BRIDGE_GPUQ` | | 작업 줄 API([GPU 서버 API](gpu-api.ko.md)) |
| `BRIDGE_GPU_STATUS` | | 장비 상태 API |
| `BRIDGE_GPU_NAME` | `GPU` | 화면 이름 |
| `BRIDGE_GPU_DASH_URL` | | 바깥 대시보드 링크 |

아무것도 없으면 GPU 탭을 숨깁니다. 작업 줄(실행 · 대기 · 승인)은 작업 줄 API가 있을 때만 보입니다.

## MCP 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_MCP_PRESETS` | `<자료 폴더>/mcp_presets.json` | 「바로 붙일 서버」 목록(JSON 배열) |

한 줄 형식: `{"name", "label", "desc", "type": "http"|"stdio", "url" 또는 "command"·"args", "header", "header_prefix", "key_hint", "key_url", "doc_url"}`.
`header`가 있으면 열쇠 칸이 생기고 `header_prefix + 열쇠`가 그 머리글로 들어갑니다.

## 화면 설정

**설정** 창에서 바꾸고 `state.json`에 저장됩니다(모든 기기 공유).

| 설정 | 기본값 | 뜻 |
| --- | --- | --- |
| 새 세션 기본값 | Claude · 모두 허용 | 엔진 · 모델 · 권한 방식 · effort |
| `instance_name` | | 이 Bridge의 별칭(로고 옆 · 탭 제목) |
| `lang` | `BRIDGE_LANG` | 화면 언어 |
| `enter_sends` | 켬 | Enter로 보내기(휴대폰은 늘 줄바꿈) |
| `auto_allow_bypass` | 켬 | 「모두 허용」 세션에서 CLI 안전 확인도 대신 허용(뿌리 경로 `rm`만 묻기) |
| `auto_safe_rm` | 켬 | 위를 껐을 때: `/tmp` · 프로젝트 안 고정 경로 `rm`만 대신 허용 |
| `auto_resume` | 켬 | 한도에 걸려 멈춘 Claude 턴을 초기화 뒤 이어 하기 |
| `auto_pick` | 끔 | 이어 하다가 골라야 하면 페르소나가 대신 고르고 계속(새 예약의 기본값) |
| `auto_pick_risky` | 끔 | 배포 · 푸시처럼 되돌릴 수 없는 선택도 대신 고르기 |
| `auto_refresh` | 켬 | 자동 작업 전체 스위치(제목 · 업무 지도 · 한눈에 · 질의 요약) |
| `auto_title` | 켬 | 대화 제목 자동 짓기 |
| `llm_routes` | | 기능마다 자동 정리 모델(뒷일 모델) |
| `auto_archive_days` | `3` | 이만큼 안 본 대화 자동 보관. `0` = 끔 |
| `idle_minutes` | `30` | 조용한 CLI 프로세스를 내리기까지(분). `0` = 끄지 않음 |
| `project_view` · `project_groups` | 전체 | 사이드바 프로젝트 보기(전체 · 그룹별)와 그룹 목록 |
| 앱 푸시 | 끔 | 기기마다. https에서만, iPhone은 홈 화면 앱에서 |

업무 지도 자동화 스위치는 업무 지도의 ✦ 메뉴에, 프로젝트별 기본값·할 일·기획서는 프로젝트 창에 있습니다.

## Bridge가 넣어 주는 환경 변수

| 변수 | 어디에 | 뜻 |
| --- | --- | --- |
| `BRIDGE_SESSION=1` | 세션이 돌리는 도구 | Bridge 세션 안임을 알림(그 안의 `deploy_mac.sh restart`는 예약만 함) |
| `BRIDGE_TERMINAL=1` | 웹 터미널 | 위와 같음 |
| `BRIDGE_LAUNCHD_LABEL` | launchd | 서버가 스스로 다시 뜰 수 있음을 알림 |

## 자료 폴더

```
~/bridge-data/                  (권한 700)
  state.json                    프로젝트 · 세션 · 화면 설정
  setup.json                    환경 설정(600, 열쇠 없음)
  auth.json  tokens.json        비밀번호 해시 · 로그인 토큰
  uploads/<세션>/               첨부
  runs/<세션>.<시각>/           살아 있는 CLI와 서버가 주고받는 파일
  schedule.json                 예약 지시
  checkpoints/                  되돌릴 지점(git이 아닌 폴더의 저장본 포함)
  tasks/                        업무 지도
  digest/  persona/             한눈에 · 페르소나
  planreview/                   기획서 페르소나 검토
  btw/  summaries/  kofix/      곁 대화 · 흐름 요약 · 한국어 정제
  decide.json  qsum.json        결정 도우미 · 질의 요약
  qwen_usage.json  rate.json    로컬 모델 사용량 · Claude 한도
  models.json  ctx_windows.json  efforts.json   모델 목록 · 맥락 크기 · effort 단계
  codex/                        Codex 세션의 스레드 번호
  mcp_presets.json  mcp_checks.json   MCP 목록 · 연결 시험 결과
  push/  filelinks.json         앱 푸시(600) · 파일 링크(600)
  tmp/                          폴더 zip 임시
  logs/                         server.log · audit.log · sessions/<id>.log
```

대화 자체는 Claude Code의 `~/.claude/projects/`에 그대로 있습니다.
