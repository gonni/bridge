# 설정

[English](configuration.md) · **한국어**

설정은 모두 `BRIDGE_*` 환경 변수입니다. 다음 순서로 찾습니다.

1. 프로세스 환경 변수(launchd plist 등)
2. 설치된 `server/` 폴더 옆의 `bridge.env` — `deploy_mac.sh`가 `deploy.env`를 복사해 둡니다
3. 저장소에서 바로 돌릴 때는 저장소 맨 위의 `deploy.env`

`deploy.env`는 git에 올라가지 않습니다. `deploy.env.example`에서 시작하세요. 고친 뒤에는 `./deploy_mac.sh restart`.

## 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_HOST` | `127.0.0.1` | 듣는 주소. 루프백에 두고 역방향 프록시를 쓰세요 |
| `BRIDGE_PORT` | `8198` | 듣는 포트 |
| `BRIDGE_DATA` | `~/bridge-data` | 상태·로그인·첨부·기록·실행 폴더 |
| `BRIDGE_PUBLIC_URL` | *(없음)* | 공개 주소. 로그인 링크와 설정 창에 표시 |
| `BRIDGE_LOGIN_NAME` | `bridge` | 로그인 창의 숨은 사용자 이름 칸(비밀번호 관리자가 항목을 구분) |
| `BRIDGE_CLAUDE` | `~/.local/bin/claude` | Claude Code CLI 위치 |
| `BRIDGE_TMUX_BIN` | 자동으로 찾음 | tmux 위치. 비우면 붙잡이를 분리된 프로세스로 띄움 |
| `BRIDGE_TMUX` | `bridge`(다른 포트는 `bridge-<포트>`) | tmux 소켓 이름 |
| `BRIDGE_ARCHIVE` | `~/bridge-archive` | 보관한 세션을 옮기는 곳 |
| `BRIDGE_LINK_DOMAIN` | *(없음)* | 링크 탭이 기본으로 이 도메인(과 하위 도메인)만 보임. 비우면 모든 주소 |
| `BRIDGE_PATH_STRIP` | *(없음)* | 업무 지도에서 폴더를 보일 때 떼는 앞부분(예: `/Volumes/Work/`) |
| `BRIDGE_LANG` | `ko` | 설정 창에서 고르기 전의 기본 화면 언어(`ko` 또는 `en`). 서버 알림·오류 글과 로컬 모델이 화면용으로 쓰는 글의 언어도 정함 |
| `BRIDGE_USAGE_KNOWN_ONLY` | *(없음)* | `1` = 시연·화면 공유용: 5시간 사용처와 개발 서버 목록에 Bridge 프로젝트 폴더만 보임 |
| `BRIDGE_ENV_FILE` | *(없음)* | `bridge.env` 대신 이 파일에서 설정을 읽음 |

`deploy_mac.sh`만 쓰는 것:

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_DEST` | `~/opt/bridge` | 설치 폴더 |
| `BRIDGE_LABEL` | `io.github.gonni.bridge` | launchd 작업 이름 |
| `PY` | `/opt/homebrew/bin/python3.13` | launchd 작업이 쓰는 파이썬 |

## 로컬 모델

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_QWEN_BASE_URL` | `http://localhost:4000` | 로컬 세션이 쓰는 Anthropic 형식 관문(`/v1/messages`) |
| `BRIDGE_QWEN_KEY` | `~/.config/bridge/local-llm.key` | 관문 API 키가 든 파일 |
| `BRIDGE_QWEN_MODEL` | `qwen4-35b-a3b` | 관문에 등록한 모델 이름 |
| `BRIDGE_LLM_URL` | `http://127.0.0.1:8001/v1/chat/completions` | 업무 지도 자동화·요약·한국어 정제가 부르는 OpenAI 형식 주소 |
| `BRIDGE_TASKS_LLM_URL` / `BRIDGE_TASKS_LLM_MODEL` | `BRIDGE_LLM_URL` / `BRIDGE_QWEN_MODEL` | 업무 지도·요약만 따로 지정 |
| `BRIDGE_DIGEST_API_MODEL` | `claude-opus-5-5` | 오늘의 진행 현황을 Claude로 분석할 때 먼저 부르는 Messages API 모델. 비우면 API를 쓰지 않음 |
| `BRIDGE_DIGEST_API_EFFORT` | `medium` | 그 API 호출의 `output_config.effort` |
| `BRIDGE_ANTHROPIC_KEY` | (비움) | 그 호출에 쓸 API 키 파일. 비우면 `ant auth login` 로그인 |
| `BRIDGE_ANT` | PATH의 `ant` | `ant` 명령 경로 |
| `BRIDGE_DIGEST_CLAUDE_MODEL` | `sonnet` | API가 안 될 때(크레딧 부족·로그인·연결) 넘어가는 `claude -p`의 모델 |
| `BRIDGE_KOFIX_LLM_URL` / `BRIDGE_KOFIX_LLM_MODEL` | 위와 같음 | 한국어 정제만 따로 지정 |
| `BRIDGE_QWEN_METRICS` | *(없음)* | 하루 사용량 막대가 읽는 vLLM `/metrics` 주소. 비우면 끔 |
| `BRIDGE_QWEN_PRICE` | `0.14,0.05,1.00` | 「API였다면」 비용 추정 단가(100만 토큰당 USD) — 입력, 캐시 적중 입력, 출력 |
| `BRIDGE_QWEN_PRICE_BASIS` | 35B급 호스팅 공개가 | 추정값 옆에 보이는 기준 설명 |
| `BRIDGE_USD_KRW` | `1450` | 원화 환산 환율 |

## GPU 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_GPUQ` | *(없음)* | 작업 줄 API 주소([gpu-api.ko.md](gpu-api.ko.md)) |
| `BRIDGE_GPU_STATUS` | *(없음)* | 장비 상태 API 주소 |
| `BRIDGE_GPU_NAME` | `GPU` | 화면에 보일 GPU 서버 이름 |
| `BRIDGE_GPU_DASH_URL` | *(없음)* | 더 자세한 바깥 대시보드 링크(선택) |

두 주소가 모두 비어 있으면 GPU 탭과 사이드바의 한 줄 상태를 숨깁니다.

## MCP 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_MCP_PRESETS` | `<자료 폴더>/mcp_presets.json` | 「바로 붙일 수 있는 서버」 목록(JSON 배열, 없으면 칸을 숨김) |

한 줄은 `{"name", "label", "desc", "type": "http"|"stdio", "url" 또는 "command"·"args", "header", "header_prefix", "key_hint", "key_url", "doc_url"}`.
`header`가 있으면 화면이 열쇠 칸을 보이고 `header_prefix + 열쇠`를 그 머리글로 넣습니다. 서버 설정 자체는 Claude Code의 것(`~/.claude.json`·`.mcp.json`)입니다.

## Bridge가 넣어 주는 것(읽기만)

| 변수 | 어디에 | 뜻 |
| --- | --- | --- |
| `BRIDGE_SESSION=1` | 세션이 실행하는 도구 | 스크립트가 Bridge 세션 안이라는 것을 알게 함(그 안의 `deploy_mac.sh restart`는 예약만 함) |
| `BRIDGE_TERMINAL=1` | 웹 터미널 | 위와 같음 |
| `BRIDGE_LAUNCHD_LABEL` | launchd plist | 서버가 launchd로 스스로 다시 뜰 수 있음을 알림 |

## 화면에서 정하는 설정

`~/bridge-data/state.json`에 저장되어 기기 사이에 공유됩니다. 새 세션의 기본 엔진·모델·권한 방식·effort, 프로젝트 순서(직접 또는
활동순), 조용한 CLI 프로세스를 내리기까지의 시간(기본 30분), 「모두 허용」 세션의 안전한 rm 자동 허용(기본 켬 — 구조 문서 「권한 방식」),
대화 제목 자동 짓기(`auto_title`, 기본 켬), 오래 안 본 대화 자동 보관 일수(`auto_archive_days`, 기본 3, 0 = 끔),
앱 푸시(기기마다 켜고 끄며, 구독은 `push/`에 — https 주소에서만, iPhone·iPad는 홈 화면에 추가한 앱에서), 화면 언어(`lang`: `ko` 또는 `en`, `BRIDGE_LANG`보다 우선),
프로젝트별 기본값. 업무 지도 자동화 스위치(새 대화 자리 정하기, 턴 끝
동기화, 바로 적용, 최소 간격)는 업무 지도의 ✦ 메뉴에 있습니다.

## 자료 폴더

```
~/bridge-data/                 (권한 700)
  state.json                   프로젝트·세션·설정
  auth.json  tokens.json       비밀번호 해시(scrypt), 로그인 토큰
  uploads/<세션>/              첨부 파일
  runs/<세션>.<시각>/          살아 있는 CLI 프로세스의 붙잡이 ⇄ 서버 파일(in.jsonl, out.jsonl, pid.json, rc)
  tasks/                       업무 지도 보드, 변경 기록, 자동화 작업
  btw/  summaries/  kofix/     곁 대화, 흐름 요약, 정제 결과
  qwen_usage.json  rate.json   로컬 모델 하루 사용량, 마지막으로 본 Claude 요금제 한도
  models.json  ctx_windows.json  CLI에서 받은 모델 목록, 모델별 맥락 크기
  mcp_presets.json  mcp_checks.json  바로 붙일 MCP 서버 목록(선택), 마지막 연결 시험 결과(열쇠 없음)
  push/                        앱 푸시 VAPID 열쇠·구독 기기(600)
  filelinks.json               다른 기기로 보낸 파일 링크(600, 기간이 지나면 지움)
  qsum.json                    질의 띠 요약(원문 지문 → 요약)
  tmp/                         폴더 zip을 잠깐 만드는 곳(보낸 뒤 지움)
  logs/                        server.log, audit.log, sessions/<id>.log
```

대화 자체는 여기에 없습니다 — Claude Code의 `~/.claude/projects/`에 그대로 있습니다.
