# 설치

[English](setup.md) · **한국어**

## 필요한 것

| 필수 | |
| --- | --- |
| macOS | launchd로 서버를 돌리고, 턴이 도는 동안 `caffeinate`로 잠들지 않게 합니다 |
| Python 3.13 | Homebrew판으로 시험했습니다. 설치할 패키지는 없습니다(표준 라이브러리만) |
| Claude Code CLI | `claude auth login`으로 로그인된 상태 |
| tmux | 권장. 없어도 세션은 돌지만 tmux 창으로 들여다볼 수 없습니다 |
| git | 「바뀐 파일」 탭에 필요 |

| 선택 — 있으면 등록 | |
| --- | --- |
| 로컬 모델 · 사내 게이트웨이 | Anthropic Messages API를 내주는 서버(예: vLLM 앞의 LiteLLM) |
| 자동 정리 모델 | OpenAI 형식 `/v1/chat/completions` 주소, 또는 Claude |
| GPU | SSH로 들어갈 수 있는 장비, 또는 [GPU 서버 API](gpu-api.ko.md) |
| Codex CLI | `codex login`된 상태 |

## 설치하기

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
cp deploy.env.example deploy.env   # 선택 — 공개 주소 등. 모델·GPU는 화면에서 정해도 됨
./deploy_mac.sh restart
bridge passwd
```

`deploy_mac.sh`는 코드를 `~/opt/bridge`로 복사하고, `deploy.env`를 `bridge.env`로 옮기고,
launchd 작업을 등록하고, `bridge` · `tb` 명령을 `~/.local/bin`에 연결합니다.

**평소 쓰는 명령**

| 명령 | 언제 |
| --- | --- |
| `./deploy_mac.sh` | `web/`만 바꿨을 때 — 브라우저 새로 고침으로 반영 |
| `./deploy_mac.sh restart` | `server/`나 `deploy.env`를 바꿨을 때. 돌던 턴은 살아남습니다 |
| `./deploy_mac.sh restart-now` | 바로 launchd를 내렸다 올림 |
| `bridge status` | 서버 상태 · 비밀번호 설정 여부 · 로그인된 기기 수 |
| `bridge login-link` | 10분짜리 1회용 로그인 주소(처음 로그인, 비밀번호 분실) |
| `bridge logout-all` | 모든 기기 로그아웃 |
| `bridge models` | 지금 고를 수 있는 엔진 · 모델 |
| `bridge config` | 환경 설정 보기 · 바꾸기 · 연결 확인 |

파이썬 위치가 다르면 `PY=/usr/local/bin/python3 ./deploy_mac.sh`.

## 처음 설정

로그인한 뒤 **설정(톱니) › 환경 설정**에서 쓸 것만 켜고 「저장하고 확인」을 누릅니다. 바로 연결을 시험합니다.

| 가진 것 | 정할 것 |
| --- | --- |
| Claude만 | 없음 |
| 로컬 모델 · 게이트웨이 | 주소 · 열쇠 · 모델 이름. 자동 정리 모델은 그 서버의 `/v1/chat/completions` |
| GPU 장비 | 「SSH로 nvidia-smi 읽기」에 `user@host`. 먼저 `ssh user@host nvidia-smi`가 비밀번호 없이 되는지 확인 |

터미널에서는 `bridge config set BRIDGE_GPU_SSH me@gpu-box` · `bridge config check`.
화면에서 정한 값이 `deploy.env`보다 앞섭니다.

## 로컬 모델

Bridge는 같은 Claude Code CLI를 `ANTHROPIC_BASE_URL`만 내 모델 서버로 바꿔 띄웁니다.

```
BRIDGE_QWEN_BASE_URL=http://localhost:4000         # /v1/messages 를 내주는 서버
BRIDGE_QWEN_KEY=~/.config/bridge/local-llm.key     # 열쇠 파일
BRIDGE_QWEN_MODELS="qwen4-35b-a3b=Qwen4 35B"       # 맨 앞이 기본
BRIDGE_QWEN_CTX="qwen4-35b-a3b=256K"               # 맥락 한도 — 맥락 % 막대·자동 압축 기준
BRIDGE_LLM_URL=http://gpu-box:8001/v1/chat/completions   # 자동 정리 모델
BRIDGE_QWEN_METRICS=http://gpu-box:8001/metrics          # 선택: 하루 사용량
```

알아 둘 것:

- effort는 `reasoning_effort`로 넘어갑니다. `bridge models --probe`가 모델이 받는 단계를 확인해 그것만 화면에 보입니다.
- 심층 · 울트라는 모델 설정이 아니라 Bridge가 호출을 더 해서 만드는 단계입니다.
- 로컬 세션에는 `CLAUDE_CODE_ATTRIBUTION_HEADER=0`을 넣어 추론 서버의 접두사 캐시가 계속 맞게 합니다.
- 로컬 모델을 여럿 번갈아 올린다면 `BRIDGE_LOCAL_LLMS`를 씁니다 → [설정](configuration.ko.md#엔진과-모델)

## Codex

`codex login`이 되어 있으면 엔진 목록에 Codex가 생깁니다.

- 도구마다 묻지 않습니다. 권한 방식이 곧 샌드박스입니다(모두 허용 · 작업 폴더만 쓰기 · 자동 판단 · 검토만).
- 답은 한 덩어리씩 나오고, 곁 대화와 데스크톱 앱 넘기기는 없습니다.
- 대화 기록은 다른 세션과 같은 형식이라 목록 · 검색 · 요약 · 사용량이 그대로 됩니다.

## 밖에서 들어오기

서버는 `127.0.0.1:8198`에서만 듣습니다. 앞에 HTTPS 역방향 프록시를 둡니다. 프록시가 해 줘야 하는 것:

- WebSocket 업그레이드(터미널), 긴 응답 유지(SSE), 응답 버퍼링 끄기
- `X-Forwarded-Proto: https` 전달(로그인 쿠키에 `Secure`가 붙음)
- 큰 첨부를 쓸 거라면 큰 요청 본문 허용(파일 하나 최대 300MB, 32MB 넘는 파일은 32MB 조각으로 나눠 보내므로 요청 하나는 40MB면 충분 — Cloudflare 100MB 제한에 걸리지 않음)

nginx 예:

```nginx
upstream bridge_app {
    server 127.0.0.1:8198;       # Docker 안에서는 host.docker.internal:8198
    keepalive 32;
}

server {
    listen 443 ssl;
    server_name bridge.example.com;
    client_max_body_size 300m;

    location / {
        proxy_pass http://bridge_app;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;   # map $http_upgrade $connection_upgrade { default upgrade; '' ''; }
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
}
```

- `proxy_pass http://호스트:8198` 대신 `keepalive`가 있는 upstream을 쓰세요. 요청마다 새 연결을 열면 몰릴 때 화면 파일 요청이 실패했습니다.
- 하위 경로(`/code/`)도 됩니다. 접두사를 떼고 `X-Forwarded-Prefix /code`를 붙이세요. 그래도 전용 호스트 이름이 안전합니다.
- 마지막으로 `BRIDGE_PUBLIC_URL=https://bridge.example.com`을 넣고 `./deploy_mac.sh restart`.

## 보안 점검

Bridge는 화면이 있는 원격 셸입니다. 들어온 사람은 내 macOS 권한으로 명령을 돌릴 수 있습니다.

- 비밀번호는 길게(10자 미만은 거절). 실패가 잦으면 잠시 막힙니다.
- HTTPS · 전용 호스트 이름으로만. 앞에 문을 하나 더 두면 좋습니다(Cloudflare Access · VPN · IP 허용 목록).
- 로그인 쿠키는 30일 · `HttpOnly; Secure; SameSite=Strict`. 쓰기 요청은 `X-Bridge: 1` 머리글 + 같은 출처여야 받습니다.
- 낯선 저장소에서는 「모두 허용」 대신 「매번 묻기」나 「편집 자동 허용」.
- 공용 컴퓨터에서는 다 쓴 뒤 로그아웃(또는 `bridge logout-all`).
- 같은 세션을 웹과 터미널에서 동시에 돌리지 마세요 — 대화 기록이 갈라집니다.
- `~/bridge-data`(권한 700)에는 비밀번호 해시 · 로그인 토큰 · 첨부가 들어 있습니다.

## 시험

시험은 따로 띄운 서버와 임시 자료 폴더로 돕니다. **각 파일 맨 위의 실행 줄을 먼저 읽고 그대로 따르세요** — 환경 변수가 필요한 시험이 있습니다.

| 시험 | 내용 | 모델 |
| --- | --- | --- |
| `tests/smoke_api.py` | 로그인 · 세션 · 권한 카드 · 첨부 · 터미널 | Claude Haiku |
| `tests/survive_test.py` | 턴 도중 서버를 죽이고 다시 붙기 | Claude Haiku |
| `tests/archive_test.py` | 세션 보관(`BRIDGE_DATA`·`BRIDGE_ARCHIVE`를 꼭 임시 폴더로) | 없음 |
| `tests/sched_test.py` · `sched_live.py` | 예약 지시 · 자동 이어 하기 | 없음 · Haiku |
| `tests/autopick_test.py` · `checkpoint_test.py` · `autopick_live.py` | 페르소나 자동 선택 · 되돌릴 지점 | 없음 · 없음 · Haiku + 로컬 모델 |
| `tests/llmstate_test.py` | 로컬 모델 꺼짐 감시 · 기능별 모델 고르기 | 없음 |
| `tests/saferm_test.py` | 「모두 허용」 자동 허용 판정 | 없음 |
| `tests/projgroup_test.py` | 프로젝트 그룹 · 프로젝트 창 | 없음 |
| `tests/planreview_test.py` | 기획서 찾기 · 페르소나 검토 | 없음(가짜 응답) |
| `tests/digest_test.py` · `persona_test.py` · `tidy_test.py` · `remote_test.py` | 한눈에 · 페르소나 · 목록 정리 · 원격 작업 기능 | 없음(가짜 응답) |
| `tests/mcpman_test.py` | MCP 서버 관리(임시 HOME에서 진짜 CLI) | 없음 |
| `node tests/tasktext_test.mjs` | 업무 지도 텍스트 ⇄ 그래프 | 없음 |
| `tests/readonly_test.py` · `deep_test.py` · `taskprompt_test.py` | 검토만 · 심층/울트라 · 업무 지도 프롬프트 | 로컬 모델 |

시험이 도중에 끊겼으면 `tmux -L bridge-<포트> kill-server`로 정리합니다.
