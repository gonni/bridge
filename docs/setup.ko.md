# 설치

[English](setup.md) · **한국어**

## 필요한 것

| | |
| --- | --- |
| macOS | launchd가 서버를 돌리고, 턴이 도는 동안 `caffeinate`가 Mac이 잠들지 않게 합니다 |
| Python 3 | Homebrew Python 3.13으로 만들고 시험했습니다. 설치할 패키지 없음 — 표준 라이브러리만 씁니다 |
| Claude Code CLI | 로그인된 상태(`claude auth login`). 위치는 자동으로 찾습니다(다르면 환경 설정이나 `BRIDGE_CLAUDE`) |
| tmux | 권장. 세션은 `tmux -L bridge` 안에 붙잡혀 돕니다. 없으면 분리된 프로세스로 돕니다 |
| git | 「바뀐 파일」 탭에 필요 |

아래는 있을 때만 등록합니다. 없으면 그 기능만 빠지고 나머지는 그대로 됩니다.

- **로컬 모델 · 사내 게이트웨이** — Anthropic Messages API를 내주는 모델 서버(예: vLLM 앞의 LiteLLM).
- **자동 정리 모델** — 제목 짓기·요약·업무 지도·진행 현황을 맡는 모델. OpenAI 형식 `/v1/chat/completions` 주소, 또는 Claude(요금제 한도를 씀),
  또는 쓰지 않음.
- **GPU** — SSH로 들어갈 수 있는 장비(`nvidia-smi`), 또는 [gpu-api.ko.md](gpu-api.ko.md)의 API.
- **Codex CLI** — `codex login`이 된 상태.

## 처음 설정

설치하고 로그인한 뒤 **설정(톱니) › 환경 설정**을 엽니다. 쓸 것만 켜고 「저장하고 확인」을 누르면 연결을 바로 시험합니다.

| 가진 것 | 정할 것 |
| --- | --- |
| Claude만 | 정할 것 없음. 자동 정리 모델은 「쓰지 않음」(또는 「Claude」) |
| 로컬 모델·게이트웨이 | 로컬 모델을 켜고 주소·열쇠·모델 이름. 자동 정리 모델은 그 주소의 `/v1/chat/completions` |
| GPU 장비 | 「SSH로 nvidia-smi 읽기」에 `user@host` — 터미널에서 `ssh user@host nvidia-smi`가 비밀번호 없이 되는지 먼저 확인 |

화면 대신 터미널에서 하려면 `bridge config`를 씁니다(`bridge config set BRIDGE_GPU_SSH me@gpu-box`, `bridge config check`).
같은 값을 `deploy.env`에 적어 둘 수도 있지만, 화면에서 정한 값이 앞섭니다.

## 설치하기

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
cp deploy.env.example deploy.env      # 고치기: configuration.ko.md 참고
./deploy_mac.sh restart
bridge passwd
```

`deploy_mac.sh`가 하는 일:

1. `server/`·`web/`·`bin/`을 `~/opt/bridge`로 복사합니다(launchd가 외장 볼륨의 코드를 읽지 않게).
2. `deploy.env`를 `~/opt/bridge/bridge.env`로 복사합니다. 서버와 `bridge`·`tb` 명령이 같은 설정을 봅니다.
3. `~/Library/LaunchAgents/<이름>.plist`를 쓰고 `bridge`·`tb`를 `~/.local/bin`에 연결합니다.

인자 없이 부르면 파일만 복사하고, `restart`를 붙이면 launchd 작업을 (다시) 올립니다. 평소에는:

```bash
./deploy_mac.sh              # 파일만 복사 — web/ 변경은 브라우저 새로 고침으로 반영
./deploy_mac.sh restart      # server/ 나 deploy.env 를 바꿨을 때. 돌던 턴은 살아남습니다(architecture.ko.md)
./deploy_mac.sh restart-now  # 바로 launchd bootout → bootstrap
bridge status                # 서버 상태, 비밀번호 설정 여부, 로그인된 기기 수
bridge login-link            # 10분짜리 1회용 로그인 주소(처음 로그인, 비밀번호를 잊었을 때)
bridge logout-all
```

파이썬 위치가 다르면 `PY=/usr/local/bin/python3 ./deploy_mac.sh`. `bridge`·`tb` 스크립트의 첫 줄은 Homebrew 경로라,
그 경로가 없는 장비에서는 `python3 ~/opt/bridge/bin/bridge …`처럼 부릅니다.

## 로컬 모델

아래 값은 환경 설정 화면의 「로컬 모델」「자동 정리 모델」 칸과 같습니다. Bridge는 같은 Claude Code CLI를 `ANTHROPIC_BASE_URL`만 내 모델 서버로 바꿔 띄우고, 모든 모델 별칭을 모델 이름 하나로 돌립니다.

```
BRIDGE_QWEN_BASE_URL=http://localhost:4000         # /v1/messages 를 내주는 모델 서버
BRIDGE_QWEN_KEY=~/.config/bridge/local-llm.key     # 모델 서버 API 키가 든 파일
BRIDGE_QWEN_MODELS="qwen4-35b-a3b=Qwen4 35B, qwen3.8-27b=Qwen3.8 27B"   # 모델 서버에 등록한 모델들(맨 앞이 기본)
BRIDGE_LLM_URL=http://gpu-box:8001/v1/chat/completions
BRIDGE_QWEN_METRICS=http://gpu-box:8001/metrics    # 선택: 하루 사용량 막대(vLLM Prometheus 지표)
```

Qwen4를 이렇게 돌리며 알게 된 것:

- effort는 `reasoning_effort`로 전달됩니다. 모델마다 받는 단계가 다르므로(Qwen4는 `low`·`high`·`xhigh`) 화면에는 그 모델이
  받는 단계만 나옵니다. `bridge models --probe`가 모델 서버에 단계를 하나씩 보내 보고 되는 것만 기록합니다. 직접 정하려면
  `BRIDGE_QWEN_EFFORTS`를 씁니다.
- `심층(deep)`·`울트라(ultra)`는 모델 설정이 아니라 Bridge가 호출을 더 해서 만드는 단계입니다.
- 로컬 세션에는 `CLAUDE_CODE_ATTRIBUTION_HEADER=0`을 넣습니다. 시스템 프롬프트가 바이트 단위로 같아야 추론 서버의 접두사 캐시가
  계속 맞기 때문입니다.

## Codex

Codex CLI가 설치돼 있고 `codex login`이 돼 있으면 엔진 목록에 **Codex**가 생깁니다. 모델과 effort 단계는 Codex가 받아 둔
목록 그대로입니다. Claude Code와 다른 점:

- 도구마다 허락을 묻지 않습니다. 권한 방식이 곧 샌드박스입니다 — 모두 허용 · 작업 폴더만 쓰기 · 자동 판단 · 검토만(읽기 전용).
- 답은 글자 단위가 아니라 한 덩어리씩 나옵니다. 곁 질문과 데스크톱 앱으로 넘기기는 없습니다.
- 대화 기록은 다른 세션과 같은 자리에 같은 형식으로 남아, 목록·검색·요약·사용량이 그대로 됩니다.

## 밖에서 들어오기

서버는 `127.0.0.1:8198`에서만 듣습니다. 앞에 HTTPS 역방향 프록시를 두세요. 프록시가 해 줘야 하는 것:

- WebSocket 업그레이드 전달(터미널), 긴 응답 유지(SSE)
- 응답 버퍼링 끄기
- `X-Forwarded-Proto: https` 전달(로그인 쿠키에 `Secure`가 붙습니다)
- 큰 파일을 붙일 거라면 큰 요청 본문 허용(최대 300MB, Cloudflare는 요청 하나에 100MB까지)

nginx, 전용 호스트 이름:

```nginx
upstream bridge_app {
    server 127.0.0.1:8198;       # Docker 컨테이너에서는 host.docker.internal:8198 (IPv4만)
    keepalive 32;
}

server {
    listen 443 ssl;
    server_name bridge.example.com;
    # ssl_certificate … ;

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
    location = /login { access_log off; proxy_pass http://bridge_app; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; }
}
```

`proxy_pass http://호스트:8198`을 직접 쓰지 말고 연결을 이어 쓰는 upstream을 쓰세요. 컨테이너에서 호스트로 넘어가는 구간에서
요청마다 새 연결을 열면, 만든 사람의 환경에서는 몰릴 때 화면 파일 요청의 10~25%가 실패했습니다.

하위 경로(`https://example.com/code/`)로도 됩니다. 프록시에서 접두사를 떼고
`proxy_set_header X-Forwarded-Prefix /code;`를 붙이면 Bridge가 화면 파일 주소·쿠키 경로·이동 주소에 접두사를 붙입니다.
그래도 전용 호스트 이름이 낫습니다 — 하위 경로는 그 호스트의 다른 페이지들과 같은 출처가 됩니다.

그다음 `deploy.env`에 `BRIDGE_PUBLIC_URL=https://bridge.example.com`을 넣고 `./deploy_mac.sh restart`.

## 보안 점검 목록

Bridge는 보기 좋은 얼굴을 한 원격 셸입니다. 들어온 사람은 내 macOS 사용자 권한으로 명령을 돌릴 수 있습니다.

- 비밀번호를 길게(`bridge passwd`, 10자 미만은 거절). 로그인 실패가 잦으면 잠시 막힙니다.
- HTTPS로만, 전용 호스트 이름으로. 앞에 문을 하나 더 두는 것도 좋습니다(Cloudflare Access, VPN, IP 허용 목록).
- 로그인하면 30일짜리 `HttpOnly; Secure; SameSite=Strict` 쿠키가 생깁니다. 쓰기 요청은 모두 `X-Bridge: 1` 머리글이 있고
  같은 출처여야 받습니다.
- 「모두 허용」은 모델이 묻지 않고 도구를 실행합니다. 낯선 저장소에서는 「매번 묻기」나 「편집 자동 허용」.
- 공용 컴퓨터에서는 다 쓴 뒤 로그아웃(설정 → 로그아웃, 또는 Mac에서 `bridge logout-all`).
- 같은 세션을 웹과 터미널·데스크톱 앱에서 동시에 돌리지 마세요 — 대화 기록이 갈라집니다.
- `~/bridge-data`는 권한 700으로 만들어집니다. 비밀번호 해시·로그인 토큰·첨부 파일이 들어 있습니다.

## 시험

시험은 남는 포트와 임시 자료 폴더로 서버를 따로 띄웁니다. 대부분 실제 모델 턴을 돌립니다.

```bash
python3 tests/smoke_api.py        # 로그인·세션·권한 카드·첨부·터미널(Claude Haiku 한 턴)
python3 tests/survive_test.py     # 턴 도중 서버를 죽이고 다시 붙기
python3 tests/archive_test.py     # 세션 보관, 모델 필요 없음
node tests/tasktext_test.mjs      # 업무 지도 텍스트 ⇄ 그래프, 모델 필요 없음
python3 tests/readonly_test.py    # 검토만 방식(Claude·로컬 모델)
python3 tests/deep_test.py        # 심층·울트라(로컬 모델)
python3 tests/taskprompt_test.py  # 업무 지도 프롬프트 칸(로컬 모델)
```

시험 서버는 tmux 소켓 `bridge-<포트>`를 따로 씁니다. 시험이 도중에 끊겼으면 `tmux -L bridge-<포트> kill-server`로 정리합니다.
