# 설정

[English](configuration.md) · **한국어**

설정은 모두 `BRIDGE_*` 환경 변수입니다. 다음 순서로 찾습니다.

1. 프로세스 환경 변수(launchd plist 등)
2. 설치된 `server/` 폴더 옆의 `bridge.env` — `deploy_mac.sh`가 `deploy.env`를 복사해 둡니다
3. 저장소에서 바로 돌릴 때는 저장소 맨 위의 `deploy.env`

`deploy.env`는 git에 올라가지 않습니다. `deploy.env.example`에서 시작하세요. 고친 뒤에는 `./deploy_mac.sh restart`.

## 화면에서 바꾸는 환경 설정

대화 모델·자동 정리 모델·GPU는 파일을 고치지 않고 **설정 › 환경 설정**에서 정할 수 있습니다. 아무것도 정하지 않으면 Claude(와, 깔려 있으면
Codex)만 나옵니다 — 로컬 모델이나 GPU가 없어도 됩니다.

```
화면(환경 설정) · bridge config   →   자료 폴더의 setup.json   (가장 앞섬, 저장하면 바로 반영)
deploy.env · 환경 변수            →   설치할 때 정한 값
아무것도 없음                     →   기본값(Claude만)
```

- 값 이름은 아래 표의 `BRIDGE_*`와 같습니다. 「엔진과 모델」「GPU」 표의 변수와 `BRIDGE_PUBLIC_URL`·`BRIDGE_LINK_DOMAIN`·`BRIDGE_USD_KRW`가 대상입니다.
- 열쇠는 `setup.json`이 아니라 따로 둔 파일(권한 600)에 적습니다. 화면에는 끝 네 글자만 보입니다.
- 터미널에서는 `bridge config`(보기), `bridge config set 이름 값`, `bridge config unset 이름`, `bridge config key qwen|llm`,
  `bridge config check`(연결 확인). 돌고 있는 서버는 몇 초 안에 따라갑니다.
- 돌고 있는 세션은 다음에 뜰 때부터 새 값을 씁니다.

## 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_HOST` | `127.0.0.1` | 듣는 주소. 루프백에 두고 역방향 프록시를 쓰세요 |
| `BRIDGE_PORT` | `8198` | 듣는 포트 |
| `BRIDGE_DATA` | `~/bridge-data` | 상태·로그인·첨부·기록·실행 폴더 |
| `BRIDGE_PUBLIC_URL` | *(없음)* | 공개 주소. 로그인 링크와 설정 창에 표시 |
| `BRIDGE_LOGIN_NAME` | `bridge` | 로그인 창의 숨은 사용자 이름 칸(비밀번호 관리자가 항목을 구분) |
| `BRIDGE_CLAUDE` | 자동으로 찾음 | Claude Code CLI 위치. `off`면 Claude 엔진을 끔 |
| `BRIDGE_TMUX_BIN` | 자동으로 찾음 | tmux 위치. 비우면 붙잡이를 분리된 프로세스로 띄움 |
| `BRIDGE_TMUX` | `bridge`(다른 포트는 `bridge-<포트>`) | tmux 소켓 이름 |
| `BRIDGE_ARCHIVE` | `~/bridge-archive` | 보관한 세션을 옮기는 곳 |
| `BRIDGE_LINK_DOMAIN` | *(없음)* | 링크 탭이 기본으로 이 도메인(과 하위 도메인)만 보임. 비우면 모든 주소 |
| `BRIDGE_PATH_STRIP` | *(없음)* | 업무 지도에서 폴더를 보일 때 떼는 앞부분(예: `/Volumes/Work/`) |
| `BRIDGE_LANG` | 시스템 언어 | 설정 창에서 고르기 전의 기본 화면 언어(`ko` 또는 `en`). 서버 알림·오류 글과 로컬 모델이 화면용으로 쓰는 글의 언어도 정함 |
| `BRIDGE_USAGE_KNOWN_ONLY` | *(없음)* | `1` = 시연·화면 공유용: 5시간 사용처와 개발 서버 목록에 Bridge 프로젝트 폴더만 보임 |
| `BRIDGE_ENV_FILE` | *(없음)* | `bridge.env` 대신 이 파일에서 설정을 읽음 |

`deploy_mac.sh`만 쓰는 것:

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_DEST` | `~/opt/bridge` | 설치 폴더 |
| `BRIDGE_LABEL` | `io.github.gonni.bridge` | launchd 작업 이름 |
| `PY` | `/opt/homebrew/bin/python3.13` | launchd 작업이 쓰는 파이썬 |

## 엔진과 모델

엔진은 세 가지입니다. **Claude**(Claude Code CLI), **로컬 모델**(같은 CLI를 내 모델 서버로 돌림 — Qwen 등), **Codex**(OpenAI Codex CLI).
지금 무엇을 고를 수 있는지는 `bridge models`로 봅니다.

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_CLAUDE_MODELS` | *(없음)* | Claude Code CLI 목록에 없는 모델을 더 등록. `모델 id=화면 이름`을 쉼표로 이음 |
| `BRIDGE_QWEN` | 주소가 있으면 켬 | 로컬 모델 엔진을 `on`/`off`로 직접 정함 |
| `BRIDGE_QWEN_BASE_URL` | *(없음)* | 로컬 모델 세션이 쓰는 Anthropic 형식 모델 서버(`/v1/messages`). 정해야 엔진이 생김 |
| `BRIDGE_QWEN_KEY` | `~/.config/bridge/local-llm.key` | 모델 서버 API 키가 든 파일 |
| `BRIDGE_QWEN_MODELS` | `qwen4-35b-a3b` | 고를 수 있는 로컬 모델. `모델 이름=화면 이름`을 쉼표로 잇고, 맨 앞이 기본. 예전 `BRIDGE_QWEN_MODEL`(하나)도 됨 |
| `BRIDGE_QWEN_EFFORTS` | *(없음)* | 모델이 받는 effort 단계. `모델=low/high/xhigh, 다른모델=low/medium/high, *=…`. 비우면 `bridge models --probe` 결과 → 이름으로 짐작 순 |
| `BRIDGE_QWEN_CTX` | *(없음)* | 모델의 맥락 한도(토큰). `모델=262144` 또는 `모델=256K`·`*=131072` 꼴(K·M은 1024배) — 맥락 % 막대의 한도. 로컬 모델은 CLI가 한도를 알려 주지 않아 정하지 않으면 %가 100만 토큰 기준으로 나옵니다. 10만 이상이면 CLI에 `CLAUDE_CODE_AUTO_COMPACT_WINDOW`로도 넘겨, 서버 맥락이 차기 전에 자동 압축되게 합니다 |
| `BRIDGE_QWEN_LABEL` / `BRIDGE_QWEN_WHERE` | `Qwen` / GPU 이름 | 엔진 단추 이름, 어디서 도는지 알리는 말(예: `로컬`, `사내`) |
| `BRIDGE_CODEX` | PATH의 `codex` → ChatGPT 앱 | Codex CLI 경로. `off`면 Codex 엔진을 끔. 모델·effort 목록은 Codex가 받아 둔 `~/.codex/models_cache.json`에서 읽음 |
| `BRIDGE_HELPER` | 주소가 있으면 `llm`, 없으면 `off` | 자동 정리 모델(제목·요약·업무 지도·진행 현황)을 무엇으로 할지. `llm` = 아래 주소, `claude` = Claude Code CLI(요금제 한도를 씀), `off` = 쓰지 않음(그 기능만 꺼짐) |
| `BRIDGE_HELPER_CLAUDE_MODEL` | `haiku` | `claude`일 때 쓸 모델 |
| `BRIDGE_HELPER_LABEL` | 자동 | 화면에 보일 자동 정리 모델 이름 |
| `BRIDGE_LLM_URL` | *(없음)* | 자동 정리 모델의 OpenAI 형식 주소(`…/v1/chat/completions`) |
| `BRIDGE_LLM_MODEL` | 그 서버의 기본 모델 | 그 주소에서 부를 모델 이름 |
| `BRIDGE_LLM_KEY` | *(없음)* | 그 주소에 쓸 열쇠 파일. 비워도 주소가 로컬 모델과 같은 호스트면 그 열쇠를 씀 |
| `BRIDGE_LOCAL_LLMS` | `BRIDGE_LLM_URL`·`BRIDGE_LLM_MODEL` 하나 | 로컬 모델 여럿(GPU 한 장에 번갈아 올릴 때). `모델 이름=주소(…/v1)`를 쉼표로 잇고 앞쪽이 먼저. 각각의 `/models`를 지켜보고(그 이름이 목록에 없으면 꺼짐), 기능마다 「활성 로컬 모델 · 이 모델일 때만 · Claude · 끔」을 **설정 › 뒷일 모델**에서 고릅니다. 활성 = 살아 있는 것 가운데 앞쪽. 「…일 때만」은 다른 모델이 떠 있으면 쉬었다가 돌아오면 이어서. 한국어 정제·결정 도우미의 페르소나 답은 로컬 모델만 |
| `BRIDGE_LOCAL_LLM_HEALTH` | *(없음)* | 모델이 살아 있는지만 확인할 주소(모델마다). `qwen4-35b-a3b=http://gpu:8001/v1/models` 꼴. `BRIDGE_LOCAL_LLMS`를 LiteLLM 같은 관문으로 둘 때 씁니다 — 관문의 `/models`는 모델 서버가 꺼져도 이름을 계속 돌려줍니다 |
| `BRIDGE_LOCAL_LLM_EFFORT` | *(없음)* | 뒷일 호출에 보낼 `reasoning_effort`. 추론이 늘 켜진 모델에 `모델=low`처럼 |
| `BRIDGE_LLM_PARALLEL` | *(제한 없음)* | 자동 정리 작업(요약·정제·업무 지도)이 한꺼번에 부르는 최대 수. 열쇠 하나에 동시 호출 한도가 있는 게이트웨이에서 씀 |
| `BRIDGE_TASKS_LLM_URL` / `BRIDGE_TASKS_LLM_MODEL` | `BRIDGE_LLM_URL` / `BRIDGE_QWEN_MODEL` | 업무 지도·요약만 따로 지정 |
| `BRIDGE_DIGEST_API_MODEL` | `claude-opus-5-5` | 오늘의 진행 현황을 Claude로 분석할 때 먼저 부르는 Messages API 모델. 비우면 API를 쓰지 않음 |
| `BRIDGE_DIGEST_API_EFFORT` | `medium` | 그 API 호출의 `output_config.effort` |
| `BRIDGE_ANTHROPIC_KEY` | (비움) | 그 호출에 쓸 API 키 파일. 비우면 `ant auth login` 로그인 |
| `BRIDGE_ANT` | PATH의 `ant` | `ant` 명령 경로 |
| `BRIDGE_DIGEST_CLAUDE_MODEL` | `sonnet` | API가 안 될 때(크레딧 부족·로그인·연결) 넘어가는 `claude -p`의 모델 |
| `BRIDGE_KOFIX_LLM_URL` / `BRIDGE_KOFIX_LLM_MODEL` | 위와 같음 | 한국어 정제만 따로 지정 |
| `BRIDGE_QWEN_METRICS` | *(없음)* | 하루 사용량 막대가 읽는 vLLM `/metrics` 주소. 비우면 Bridge 가 직접 셉니다 — Bridge 가 부른 호출의 토큰만 세고, 사용액·분당 한도는 게이트웨이(LiteLLM)가 응답 머리글에 실어 주는 값을 읽습니다 |
| `BRIDGE_RATE_PROBE` | 켬 | 서버가 뜰 때 Claude 한도 값이 없으면 Haiku 에 한 단어를 보내 확인합니다. `off` 면 끔(하단 Claude 칸의 「지금 확인」은 그대로 됩니다) |
| `BRIDGE_QWEN_PRICE` | `0.14,0.05,1.00` | 「API였다면」 비용 추정 단가(100만 토큰당 USD) — 입력, 캐시 적중 입력, 출력 |
| `BRIDGE_QWEN_PRICE_BASIS` | 35B급 호스팅 공개가 | 추정값 옆에 보이는 기준 설명 |
| `BRIDGE_USD_KRW` | `1450` | 원화 환산 환율 |

## GPU 서버

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `BRIDGE_GPU_MODE` | 아래 값에 따라 자동 | GPU 정보를 얻는 길. `api` = 장비의 JSON API, `ssh` = SSH로 들어가 `nvidia-smi` 읽기, `local` = 이 장비의 `nvidia-smi`, `off` = 끔 |
| `BRIDGE_GPU_SSH` | *(없음)* | `ssh`일 때 대상(`user@host`, 포트는 `host:2222`). 비밀번호 없이(열쇠로) 들어갈 수 있어야 함. 장비에는 아무것도 깔지 않아도 됨 |
| `BRIDGE_GPUQ` | *(없음)* | 작업 줄 API 주소([gpu-api.ko.md](gpu-api.ko.md)) |
| `BRIDGE_GPU_STATUS` | *(없음)* | 장비 상태 API 주소 |
| `BRIDGE_GPU_NAME` | `GPU` | 화면에 보일 GPU 서버 이름 |
| `BRIDGE_GPU_DASH_URL` | *(없음)* | 더 자세한 바깥 대시보드 링크(선택) |

아무것도 정하지 않으면 GPU 탭과 상태 표시줄의 GPU 칸을 숨깁니다. `ssh`·`local`이나 상태 API만 쓸 때는 장비 상태(사용률·VRAM·전력·GPU를
쓰는 프로세스)만 보이고, 작업 줄(실행·대기·승인)은 작업 줄 API가 있을 때만 보입니다.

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
활동순), 조용한 CLI 프로세스를 내리기까지의 시간(기본 30분), 「모두 허용」 세션의 안전 확인 자동 허용(`auto_allow_bypass`, 기본 켬, 끄면 안전한 rm만 — 구조 문서 「권한 방식」),
한도에 걸려 멈춘 Claude 턴을 초기화 뒤 자동으로 이어 하기(`auto_resume`, 기본 켬 — 구조 문서 「예약 지시」), 대화 제목 자동 짓기(`auto_title`, 기본 켬), 오래 안 본 대화 자동 보관 일수(`auto_archive_days`, 기본 3, 0 = 끔),
앱 푸시(기기마다 켜고 끄며, 구독은 `push/`에 — https 주소에서만, iPhone·iPad는 홈 화면에 추가한 앱에서), 화면 언어(`lang`: `ko` 또는 `en`, `BRIDGE_LANG`보다 우선),
프로젝트별 기본값. 업무 지도 자동화 스위치(새 대화 자리 정하기, 턴 끝
동기화, 바로 적용, 최소 간격)는 업무 지도의 ✦ 메뉴에 있습니다.

## 자료 폴더

```
~/bridge-data/                 (권한 700)
  state.json                   프로젝트·세션·설정
  setup.json                   화면에서 정한 환경 설정(600) — 열쇠는 들어 있지 않음
  auth.json  tokens.json       비밀번호 해시(scrypt), 로그인 토큰
  uploads/<세션>/              첨부 파일
  runs/<세션>.<시각>/          살아 있는 CLI 프로세스의 붙잡이 ⇄ 서버 파일(in.jsonl, out.jsonl, pid.json, rc)
  tasks/                       업무 지도 보드, 변경 기록, 자동화 작업
  btw/  summaries/  kofix/     곁 대화, 흐름 요약, 정제 결과
  qwen_usage.json  rate.json   로컬 모델 하루 사용량, 마지막으로 본 Claude 요금제 한도
  schedule.json                예약 지시(한도 초기화 뒤·정한 시각에 세션에 보낼 메시지)
  models.json  ctx_windows.json  CLI에서 받은 모델 목록, 모델별 맥락 크기
  efforts.json                 `bridge models --probe`가 확인한 로컬 모델별 effort 단계
  codex/<세션>.json            Codex 세션이 이어 갈 스레드 번호
  mcp_presets.json  mcp_checks.json  바로 붙일 MCP 서버 목록(선택), 마지막 연결 시험 결과(열쇠 없음)
  push/                        앱 푸시 VAPID 열쇠·구독 기기(600)
  filelinks.json               다른 기기로 보낸 파일 링크(600, 기간이 지나면 지움)
  qsum.json                    질의 띠 요약(원문 지문 → 요약)
  tmp/                         폴더 zip을 잠깐 만드는 곳(보낸 뒤 지움)
  logs/                        server.log, audit.log, sessions/<id>.log
```

대화 자체는 여기에 없습니다 — Claude Code의 `~/.claude/projects/`에 그대로 있습니다.
