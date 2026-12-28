# 구조

[English](architecture.md) · **한국어**

Bridge를 고치거나 붙여 쓰려는 사람을 위한 문서입니다.

```
브라우저 ── https ── 역방향 프록시 ── 127.0.0.1:8198  Bridge 서버(server/app.py)
                                        ├─ REST + SSE(상태 · 실시간 출력 · 권한 요청)
                                        ├─ WebSocket(웹 터미널)
                                        │
     ┌─ 세션마다 ─────────────────────────┴──────────┐
     │ tmux -L bridge · 세션 b-<id>                  │
     │   holder.py ── claude -p (stream-json) ───────┼──→ Anthropic 또는 모델 서버 → vLLM
     │      ⇅ ~/bridge-data/runs/<id>.<시각>/ 파일   │
     └───────────────────────────────────────────────┘
                                        ├─ ~/.claude/projects/*.jsonl  대화 기록(읽기만)
                                        ├─ GPU 서버: 작업 줄 API + 상태 API
                                        └─ 로컬 모델: /v1/chat/completions · /models · /metrics
```

## 설계 원칙

| 원칙 | 뜻 |
| --- | --- |
| **엔진은 Claude Code** | 세션 = `claude -p --input-format stream-json --output-format stream-json --permission-prompt-tool stdio`. 에이전트를 다시 만들지 않으므로 CLI의 새 모델 · 명령 · MCP · 스킬이 저절로 따라옵니다 |
| **대화 기록을 복사하지 않음** | `~/.claude/projects/<폴더>/<세션>.jsonl`을 그대로 읽습니다. 터미널 · 데스크톱 앱과 같은 대화를 오갑니다. 늘어난 부분만 읽습니다 |
| **로컬 모델 = 엔진 하나 더** | 같은 CLI에 `ANTHROPIC_BASE_URL` · 토큰 · 모델 별칭만 바꿉니다. 도구 · 권한 · 이어 하기가 똑같이 동작합니다 |
| **Codex = 연결기 하나** | `server/codexshim.py`가 `codex exec --json` 사건을 stream-json으로 바꿉니다. 엔진 목록은 `server/engines.py` 한 곳 |
| **표준 라이브러리만** | 서버는 `http.server` · `threading` · `pty` · `subprocess`. 화면은 손으로 쓴 ES 모듈. 빌드 없음, 배포는 `rsync` |

## 서버가 죽어도 사는 세션

CLI는 서버의 자식이 아닙니다. `server/holder.py`가 tmux(`tmux -L bridge`) 안에서 띄우고, 서버와는 파일로만 주고받습니다.

| 파일 | 쓰는 쪽 | 내용 |
| --- | --- | --- |
| `spec.json` | 서버 | 인자 · 작업 폴더 · 환경 |
| `in.jsonl` | 서버 | CLI stdin으로 갈 줄(`{"type": "bridge_close"}` = 입력 닫기) |
| `out.jsonl` | 붙잡이 | CLI stdout 그대로 |
| `pid.json` · `rc` | 붙잡이 | 프로세스 번호 · 종료 코드 |
| `bridge.json` | 서버 | `out.jsonl`을 어디까지 처리했는지 |

- 서버가 멈춰도(충돌 · 배포 · 재시작) 턴은 계속됩니다. 다시 뜬 서버는 `out.jsonl`을 조용히 다시 읽어 상태를 되살리고, 기록한 위치 뒤부터 처리합니다.
- 그래서 `./deploy_mac.sh restart`는 언제든 안전합니다. 세션 안에서 부르면 `restart.request`만 남기고 서버가 launchd로 스스로 다시 뜹니다.
- 붙잡이는 `SIGHUP`을 무시하고 턴 동안 `caffeinate -i`를 잡습니다.
- 막지 못하는 것: 재부팅 · 로그아웃(다음 메시지에서 `--resume`), 웹 터미널 · 곁 대화(서버의 자식).
- 조용한 프로세스는 `idle_minutes`(기본 30분) 뒤 내립니다. 다음 메시지가 `--resume`으로 다시 띄웁니다.
- 들여다보기: `tmux -L bridge ls` · `tmux -L bridge attach -t <이름>`.

## 권한 방식

권한 요청은 stdio 제어 메시지로 와서 카드로 보이고, 답도 같은 길로 갑니다.

- **검토만**: `--permission-mode dontAsk` + `--disallowedTools Edit Write MultiEdit NotebookEdit` + 읽기 전용 지시. 거부 목록은 띄울 때만 들어가므로 바꾸면 쉬는 프로세스를 다시 띄웁니다.
- **안전 확인 자동 허용**(`auto_allow_bypass`, 「모두 허용」 세션만): CLI가 `safetyCheck`로 따로 묻는 도구 요청(`bash -c` 속 `rm`, `.git` 쓰기 등)에 `runner._auto_allow`가 대신 「허용」합니다. 질문 · 계획 승인은 그대로 묻고, `rm` 대상이 `/` · `~` · `/Users` · `/Volumes/디스크` · 시스템 폴더일 때만(`saferm.catastrophic`) 카드로 묻습니다.
- **안전한 rm 자동 허용**(`auto_safe_rm`, 위를 껐을 때만): `server/saferm.py`가 모든 대상이 `/tmp`나 프로젝트 안 고정 경로임을 확인하면 대신 답합니다. 변수 · `$( )` · `~` · `..` · `.git` · 폴더 밖 링크는 통과하지 못합니다.
- 자동 허용은 모두 `logs/audit.log`와 대화 화면 한 줄로 남습니다.

## 예약 지시 (`server/sched.py`)

- 예약은 `schedule.json`에 남아 서버가 다시 떠도 이어집니다. 때: 「한도 초기화 뒤」(Claude만) 또는 「정한 시각」.
- **자동 이어 하기**(`auto_resume`): 턴이 한도로 끝나면(`rate_limit_event`의 `rejected` + 오류 종료, 또는 「You've hit your limit …」 응답) 예약을 만듭니다. 이미 기다리는 예약이 있으면 만들지 않고, 연속 4번 다시 막히면 멈춥니다.
- **초기화 감지**: 예상 시각(`resetsAt`) + 45초 뒤 Haiku에 한 단어를 보내(`runner.probe_rate`) 확인합니다. 다른 세션이 먼저 「허용」을 받았으면 건너뜁니다. 아직 막혔으면 새 시각까지, 확인 실패면 2 · 5 · 10 · 15분 간격.
- **보내기**: 화면의 보내기와 같은 길(`app.deliver`). 세션이 바쁘면 끝난 뒤, 여럿이면 3초 간격. 앱 푸시 + `audit.log`의 `sched` 줄.

## 페르소나 자동 선택 · 되돌릴 지점 (`server/autopick.py` · `server/checkpoint.py`)

- 예약에 `pick`이 켜져 있으면 보낼 때 세션의 `autopick`이 켜집니다. 3초마다 상태를 보고, 골라야 해서 멈춘 세션이면 고릅니다: 질문 카드, 모델이 스스로 만든 계획 카드, 글로 묻고 끝난 턴(결정 도우미가 질문을 뽑음).
- **예측**: `decide.predict(auto=True)`. 페르소나 자료가 밖으로 나가지 않게 로컬 모델만 씁니다. 꺼져 있으면 켜질 때까지 다시 시도합니다.
- **남겨 두는 것**: 되돌릴 수 없는 선택(배포 · 푸시 · 외부 전송 · 폴더 밖 삭제 · 운영 자료 변경), 도구 권한 요청, 사용자가 「계획」 방식으로 둔 세션의 승인. 되돌릴 수 있는지는 모델이 판단하고, 판단이 빠지면 남겨 둡니다.
- **끝나는 때**: 직접 보내기 · 중단 · 오류 · 한 번 이어 하기에 10번.
- **지점**: 고르기 전에 만들고, 만들지 못하면 고르지 않습니다. git 저장소면 현재 브랜치에 커밋(`--no-verify`, 커밋되지 않은 변경 전부, `refs/bridge/cp/<id>`로도 붙잡음). 비밀로 보이는 파일 · 50MB 넘는 파일 · 안쪽 저장소는 뺍니다. 병합 · 리베이스 도중이면 브랜치를 건드리지 않는 보관용 커밋만 만듭니다.
- **git이 아닌 폴더**: `checkpoints/shadow/`의 별도 저장소에 담습니다. 1MB 이하 글 파일만이라 그림 · 영상은 돌아오지 않습니다.
- **되돌리기**: 먼저 지금 상태를 지점으로 남깁니다. 코드는 파일 내용만 바꾸고 브랜치와 커밋 기록은 그대로 둡니다. 대화는 `--resume-session-at`으로 같은 세션의 그 자리에서 이어 가고, 그 뒤 압축되었으면 그 지점까지 복사한 새 세션을 엽니다.

## 곁 대화 · 심층 · 울트라

셋 다 `claude -p --resume <세션> --fork-session --no-session-persistence` + 읽기 전용 도구. 대화 전체를 보고 캐시를 함께 쓰며 기록을 남기지 않습니다.

- **곁 대화**: 본 턴이 도는 동안 질문에 답합니다.
- **울트라**: 관점이 다른 갈래 세 개의 초안을 사용자 메시지 뒤에 붙여 본 세션이 비교하게 합니다.
- **심층**: 턴이 끝나면 자동 검토 메시지를 한 번 보냅니다.

## 자동 정리 모델 (`llmstate.py` · `llmroute.py`)

- **`llmstate`**: `BRIDGE_LOCAL_LLMS`의 모델마다 `/models`(또는 `BRIDGE_LOCAL_LLM_HEALTH`)를 봅니다. 목록에 그 이름이 없으면 꺼진 것. 하나라도 꺼져 있으면 10초, 모두 살아 있으면 20초마다, 호출이 실패하면 곧바로 다시 봅니다. 바뀌면 화면에 `{"t": "llm"}`을 알립니다.
- **`llmroute`**: 기능(`titles` · `tasks` · `digest` · `sumup` · `qsum` · `persona` · `decide` · `planrev` · `kofix`)마다 `active` · `model:<id>` · `claude` · `off`. 설정 `llm_routes`에 두고, 비면 `*`, 그것도 비면 `BRIDGE_HELPER`를 따릅니다. `kofix`는 Claude를 고를 수 없습니다.
- 정한 모델이 꺼져 있으면 그 기능은 부르지 않고 쉬었다가 돌아오면 이어 갑니다.

## 업무 지도 (`tasks.py` · `tasksync.py`)

- 보드: 나무 구조의 노드 · 형제 사이 연결선 · 잎에서 올리는 상태 · 되돌릴 수 있는 조작 기록.
- 화면 · 텍스트 칸 · 프롬프트 칸 · `tb` · 자동화 모두 같은 조작(`add` · `update` · `log` · `link` · `edge` · `move` · `remove`)의 묶음입니다.
- 자동화는 작업 스레드 하나로 차례로 돕니다(로컬 모델에 겹쳐 보내지 않도록). 턴 끝 동기화는 45초 모아서, 노드마다 간격 제한.
- 모델의 답은 사본에 하나씩 적용해 보고, 틀린 조작만 뺍니다.
- **현행화**(`taskflow.py`): 처음 읽는 대화는 하나씩 「단계」로 정리하고(동시에 4개, `tasks/reads/<세션>.json`), 모델은 그 단계를 어디에 묶을지만 정합니다. 상태 · 기록 · 앞뒤 순서 · 빠진 열린 일은 코드가 옮겨 적습니다. 이미 있는 노드와 같은 일인지는 따로 묻습니다.
- **새 글만**(`taskread.py`): 대화 파일마다 글의 위치를 기억하고(`tasks/text_index.json`), 업무마다 읽은 위치 뒤만 넘깁니다. 새 글이 없으면 모델을 부르지 않습니다.
- 모델이 꺼져 있으면 대화를 읽는 작업은 기다렸다가 이어 갑니다. 서버가 다시 떠도 하던 현행화를 이어 갑니다.

## 한눈에 (`digest.py`)

- **`digest/index.json`**: 파일마다 위치 · 시각만 기억하고 늘어난 부분만 읽습니다. 「새 글이 있나」를 모델 없이 압니다.
- **`digest/sessions/<id>.json`**: 정리한 상태 + 「여기까지 읽음」. 다시 돌릴 때는 지난 상태 + 새 대화만 넘깁니다. 끝낸 일은 새 것만 받아 쌓습니다.
- **`digest/overall.json`**: 세션 상태만 모아 우선순위. 입력 지문이 같으면 다시 안 부릅니다.
- **Claude로 분석**: Messages API(표준 라이브러리 HTTP · 구조화 출력 · 캐시)를 먼저, 실패하면 `claude -p --tools "" --setting-sources ""`로. 크레딧 · 인증 실패는 30분 기억합니다(크레딧 부족은 400 `invalid_request_error`로 옴). 화면을 열 때의 자동 갱신은 로컬 모델만.

## 업무 페르소나 (`persona.py`)

로컬 모델만, 세 단계입니다.

1. **수치 추출(모델 없음)**: 내 글의 시각 · 길이 · 생김새, 답까지 걸린 시간, 질문 카드의 선택, 중단 · 거절. 자동 알림과 `sdk-*` 대화는 뺍니다. 대화 파일은 약 30일 뒤 지워지므로 뽑은 것을 따로 남깁니다.
2. **세션별 관찰**: 글마다 행위 · 결정 · 교정 · 상시 규칙 · 성향 점수(−2~+2). 새 글만 넘깁니다.
3. **묶기**: 새 관찰을 70개씩 원칙에 묶고, 30개를 넘으면 합칩니다. 근거 수 · 기간은 코드가 셉니다. 마지막에 초상 · 사고 흐름 · 자동화 후보를 만듭니다.

## 프로젝트 창 (`projinfo.py`)

- 사람이 적는 칸(`group` · `todos` · `roadmap` · `plan_docs` · `links`)은 프로젝트에 저장됩니다(`POST /api/projects/<id>`).
- 저절로 찾는 것은 `GET /api/projects/<id>/info`가 모읍니다: 업무 지도의 열린 일 · 기획 문서 후보(뿌리와 `docs/` · `plan/` 등) · 대화에서 `Write`로 쓴 파일 · 대화에 나온 공개 주소 · 이 폴더의 파일 링크.
- 대화 기록은 파일마다 읽은 위치를 기억해 늘어난 부분만 읽습니다.

## 기획서 읽기 · 페르소나 검토 (`plandocs.py` · `planreview.py`)

- **찾기**: 폴더의 `.html`을 훑어 `<title>`과 경로로 기획서 · 보고 · 그 밖을 가릅니다. 만든 대화는 대화 기록의 도구 입력에 그 경로가 처음 나온 곳입니다.
- **읽기 화면**: HTML 미리 보기(`/p/<열쇠>/…`)에 `?rv=1`을 붙이면 글자리 찾기 스크립트(`preview.LOCATOR`)가 끼워집니다. 페이지는 이름 없는 출처라 화면과 `postMessage`로만 말합니다.
- **검토**: 검토자마다 두 번 부릅니다. ① 의견 쓰기 → ② 의견마다 기획서와 대조(`wrong` · `known`은 뺌). 인용은 본문에 실제로 있는지 코드로 확인합니다(글자 · 숫자만 남겨 견줌).
- 결과는 `planreview/<경로 지문>.json`, 진행은 `{"t": "planrev"}`. 직접 만든 검토자는 설정 `plan_personas`에 둡니다.
- 「내 페르소나」는 `local_only`로 부릅니다. 페르소나 자료는 다른 검토자의 요청에 넣지 않습니다.

## MCP 서버 (`mcpman.py`)

- 원본은 Claude Code 설정(`~/.claude.json` · `.mcp.json`). 세션은 `--strict-mcp-config` 없이 떠서 그대로 물려받습니다.
- 읽기는 파일을 직접, 고치기는 `claude mcp add-json <이름> -`(stdin) · `claude mcp remove`로. CLI는 `CLAUDE*` 환경이 있으면 stdin을 거절하므로 뺀 환경으로 부릅니다.
- 가린 값 표시(`__bridge_keep__`)가 오면 원래 값을 되살리고, 실패하면 원래 설정을 다시 넣습니다.
- 연결 시험은 서버가 직접: Streamable HTTP(JSON · SSE, `Mcp-Session-Id`)와 stdio. `${VAR}` · `${VAR:-기본}`은 세션과 같은 환경에서 풉니다.
- 바꾼 시각보다 먼저 뜬 세션은 「다시 시작 필요」로 표시하고, 적용하면 쉬는 것은 바로, 일하는 것은 턴 뒤에 내립니다.

## 목록 정리 · 대화 참조 · 미리 보기

- **제목 자동**(`tidy.py`): `title_by`가 `auto`인 대화만. 첫 턴 뒤 한 번, 그 뒤 4턴 + 15분마다. 이름을 바꾸면 `user`가 되어 건드리지 않습니다.
- **자동 보관**: `auto_archive_days` 넘게 안 본 대화에 `archived`만 세웁니다(파일은 그대로). 고정 · 작업 중 · 확인 안 한 대화는 뺍니다.
- **대화 참조**(`sessref.py`): `@세션(…)` · `@세션전체(…)`를 보낼 때 요약 또는 전체(8만 자까지)를 `<bridge-session-refs>` 묶음으로 붙입니다.
- **HTML 미리 보기**(`preview.py`): `/p/<열쇠>/<경로>`. 열쇠가 권한(추측 불가 · 그 폴더 읽기만 · 6시간 · 메모리에만)이고 `sandbox`(allow-same-origin 없음)를 붙여 Bridge 쿠키 · API에 닿지 못하게 합니다.

## 원격 작업

- **개발 서버 중계**(`relay.py`): `/l/<열쇠>/<경로>` → `127.0.0.1:N`(모든 방식 · chunked · 웹소켓). 열쇠는 6시간 · 쓸 때마다 늘어남 · 메모리에만. 절대 경로 요청은 `Referer` → 중계 쿠키 `bridge_relay` 순으로 알아봅니다. **같은 출처로 돌므로** 자기 개발 서버만 여세요.
- **파일 링크**(`preview.grant_file`): `/p/<열쇠>/<파일>`(`?dl=1` 내려받기). 고른 기간 동안 `filelinks.json`(600)에 남습니다.
- **Mac 전체**: 파일 API `project=fs`는 뿌리 `/`(터미널과 같은 권한).
- **zip · 올리기**: `GET /api/files/zip`(5만 개 · 4GB 상한), `POST /api/files/put`(흘려 받아 바꿔 넣기, 있으면 409 → `overwrite=1`).
- **앱 푸시**(`push.py` · `web/sw.js`): 표준 Web Push, VAPID ES256 서명을 표준 라이브러리로. **본문 없는 푸시**로 깨우기만 하고 서비스 워커가 `/api/push/pull`로 내용을 가져갑니다(제목이 푸시 서버를 거치지 않음). 보고 있는 탭이 있으면 건너뜁니다.
- **결정 도우미**(`decide.py`): 마지막 답 → 요지 · 고려할 점 · 객관식. `decide.json`에 300개까지, 대화에는 넣지 않습니다.
- **질의 요약**(`qsum.py`): 제목 + 요점 1~6개, `qsum.json`에 2,000개까지.
- **5시간 사용처**(`window.py`): 창 시작 위치를 이분 탐색으로 찾아 그 뒤만 읽습니다. 무게 = (입력 + 캐시 쓰기×1.25 + 캐시 읽기×0.1 + 출력×5) × 모델 계수 — 순위용 어림값.

## 화면 언어

- **브라우저**: 한국어가 원문. `t(ko, …)` · `tn(n, ko, 단수, 복수)` · `L(ko, en)`. 사전은 `web/js/lang/en/<모듈>.js`. 언어는 `<html data-lang>`(서버가 채움).
- **서버**: `server/i18n.py`의 `tr()`가 `i18n_en.py`로 옮깁니다. 화면이 비교해야 하는 값은 언어와 무관한 `why` 표식을 함께 보냅니다.
- **로컬 모델**: 영어 모드에서는 모든 호출 끝에 언어 규칙을 붙입니다.
- `tools/i18n_check.mjs`가 감싸지 않은 한국어 · 빠진 사전 열쇠 · 자리 표시 불일치를 잡습니다. 예외 줄에는 `// i18n-ok`.

## GPU 판

서버가 GPU 서버의 API 두 개를 대신 부르고(2초 캐시) 한 줄 판정과 합칩니다. 사용률은 10초마다 재서 1시간 분량을 듭니다. 승인 · 취소는 작업 줄 API로 넘깁니다. → [GPU 서버 API](gpu-api.ko.md)

## 소스 지도

```
server/
  app.py         HTTP 경로 · SSE 허브 · 화면 파일 · 로그인 검사
  runner.py      세션 수명 · CLI 프로토콜 · 권한 흐름 · 모델 목록 · 스스로 다시 뜨기
  holder.py      tmux 안에서 CLI 하나를 살려 둠(혼자 도는 파일)
  engines.py  codexshim.py                엔진 · 모델 · effort 목록, Codex 연결기
  transcript.py  usage.py  window.py      대화 기록 읽기, 토큰 집계, 5시간 창 사용처
  store.py  auth.py  config.py  setup.py  state.json, 로그인, 설정, 환경 설정
  files.py  term.py  links.py  archive.py 파일/git, 터미널, URL 목록, 보관
  btw.py  deep.py  sumup.py  kofix.py     곁 대화, 심층/울트라, 흐름 요약, 한국어 정제
  digest.py  persona.py                   한눈에, 업무 페르소나
  sched.py                                예약 지시
  autopick.py  checkpoint.py              페르소나 자동 선택, 되돌릴 지점
  saferm.py                               rm 자동 허용 판정
  llmstate.py  llmroute.py                로컬 모델 감시, 기능별 모델 고르기
  projinfo.py                             프로젝트 창
  plandocs.py  planreview.py              기획서 찾기 · 글 뽑기, 페르소나 검토
  tidy.py  sessref.py  preview.py         제목 · 보관, 대화 참조, 미리 보기 · 파일 링크
  relay.py  push.py  qsum.py  decide.py   개발 서버 중계, 앱 푸시, 질의 요약, 결정 도우미
  mcpman.py                               MCP 서버
  tasks.py  tasksync.py  taskflow.py  taskread.py  taskapi.py  taskconv.py   업무 지도
  gpu2.py  qwenuse.py  codexuse.py       GPU 서버 클라이언트, 로컬 모델 · Codex 사용량
  i18n.py  i18n_en.py                     화면 언어
web/             index.html · js/(ES 모듈) · css/ · vendor/(xterm, marked, highlight.js, DOMPurify)
bin/             bridge(관리 명령) · tb(업무 지도 명령줄)
tools/           mock_gpu.py · i18n_check.mjs
tests/           서버를 따로 띄워 도는 시험
```
