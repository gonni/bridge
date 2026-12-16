# GPU 서버 API

[English](gpu-api.md) · **한국어**

Bridge가 GPU를 직접 관리하지는 않습니다. GPU 장비의 작은 JSON API 두 개를 읽어 판을 그립니다.

> API를 만들지 않아도 됩니다. **환경 설정 › GPU 상태**에서 「SSH로 nvidia-smi 읽기」를 고르면 장비에 아무것도 깔지 않고 사용률·VRAM·전력·
> GPU를 쓰는 프로세스를 볼 수 있습니다. 이 문서의 API는 작업 줄(실행·대기·승인)과 더 자세한 정보까지 보이고 싶을 때 씁니다.

| 설정 | API | 쓰임 |
| --- | --- | --- |
| `BRIDGE_GPUQ` | 작업 줄(스케줄러) | 누가 쓰는지 나눈 VRAM·RAM, 실행·대기 작업, 승인·취소, 기록 |
| `BRIDGE_GPU_STATUS` | 장비 상태 | 사용률·전력·온도·CPU, 그리고 1시간 사용률 기록 |

둘이 같은 서버여도 됩니다. `tools/mock_gpu.py`가 아래 내용을 250줄쯤으로 모두 구현하고 있어서, 내 스케줄러(또는 `nvidia-smi`를
감싼 얇은 서버)에 Bridge를 붙일 때 가장 쉬운 출발점입니다.

```bash
python3 tools/mock_gpu.py --port 8394
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 python3 -m server.app
```

따로 적지 않으면 크기는 모두 GB입니다. 모르는 항목은 무시하고, 선택 항목이 없으면 화면의 그 자리만 비웁니다.

## 상태 API

### `GET /api/status`

```json
{
  "gpus": [
    {"index": 0, "name": "NVIDIA GeForce RTX 5070 Ti", "util": 78, "mem_util": 47,
     "mem_used": 9625, "mem_total": 16302, "power": 207.1, "power_limit": 250.0, "temp": 67, "fan": 61}
  ],
  "cpu": {"usage": 39.0, "temp": 52.0, "threads": 12}
}
```

`util`은 퍼센트, `mem_*`는 MiB, `power*`는 와트입니다. Bridge가 시간 띠를 위해 10초마다 읽습니다.

## 작업 줄 API

### `GET /api/state`

```json
{
  "now": 1797021005.0,
  "gpus": {"0": {"name": "NVIDIA GeForce RTX 5070 Ti", "total": 15.92, "used": 9.4},
           "1": {"name": "NVIDIA RTX PRO 5000", "total": 47.79, "used": 43.6}},
  "ram": {"total": 92.0, "avail": 34.0},
  "free": {"vram": {"0": 6.5, "1": 4.2}, "ram": 31.0},
  "residents": {
    "qwen4": {"label": "Qwen4-35B-A3B (vLLM :8001)", "gpu": 1, "vram": 43.6, "ram": 38.2,
              "state": "up", "busy": true, "evicted": false}
  },
  "outside": [{"name": "python train.py", "gpu": 0, "vram": 3.1}],
  "running": [ { "…작업…" } ],
  "queued":  [ { "…작업…" } ],
  "recent":  [ { "…작업…" } ],
  "events": ["12-12 05:15:17 끝 thumbs-batch rc=0 · 380초"]
}
```

- `residents`는 작업 줄 밖에서 메모리를 차지하는 상주 서비스입니다(LLM 서버, 그림 서버 등). 키 `qwen4`는 특별합니다. Bridge가
  그 `state`·`busy`·`evicted`를 보고 로컬 모델 세션에 「모델이 내려가 있다」고 알리고, 승인 단추 문구에도 씁니다.
- `outside`는 작업 줄을 거치지 않고 GPU를 쓰는 프로세스입니다.
- `free`는 스케줄러가 (예약을 뺀 뒤) 아직 내줄 수 있는 양이라, 실제로 빈 양보다 적을 수 있습니다.
- `events`는 미리 꾸민 기록 줄이고, 최신이 맨 뒤입니다.

작업 하나:

```json
{
  "id": "86fdcae1", "name": "thumbs-batch-45", "state": "running",
  "profile": "comfy", "client": "claude-code:shop-web", "prio": 50, "note": "상품 썸네일 48장",
  "gpu": 0, "on": 0, "vram": 14.0, "ram": 8.0,
  "evict": [], "approved": false, "why": "",
  "waited": 0, "ran": 134, "ended": null, "rc": null,
  "usage": {"vram": 12.9, "ram": 5.6}, "peak": {"vram": 13.0, "ram": 5.8}
}
```

| 항목 | 뜻 |
| --- | --- |
| `state` | `queued`, `running`, `done`, 또는 실패를 뜻하는 말(`failed`, `killed`, `oom`, `cancelled` …) |
| `gpu` | 요청한 것: GPU 번호, `"any"`, `"cpu"` |
| `on` | 실제로 도는 GPU(대기 중이거나 CPU 작업이면 `null`) |
| `vram`, `ram` | 예약한 양 |
| `evict` | 먼저 내려야 하는 상주 서비스. 대기 중인 작업의 `evict`가 비어 있지 않고 `approved: false`면 **승인 필요**로 보입니다 |
| `why` | 대기 중인 까닭 |
| `waited`, `ran` | 줄에서 기다린 초 / 돈 초 |
| `ended`, `rc` | 끝난 시각(에포크 초)과 종료 코드 |
| `usage`, `peak` | 지금 실측 / 지금까지 최고 |

### `GET /api/log?ref=<id>&n=<줄 수>`

일반 글: 그 작업 출력의 마지막 `n`줄.

### `POST /api/approve` · `POST /api/cancel`

본문 `{"ref": "<작업 id>"}`(승인은 `"by": "bridge-web"`도 보냄). JSON 응답은 그대로 넘깁니다. Bridge는 두 동작을 요청자
IP와 함께 감사 기록에 남깁니다.

## Bridge가 계산하는 것

- **판정**: 승인이 필요한 대기 작업이 있으면 `approve` → 대기 작업이 있으면 `queue` → 도는 작업이 있거나 GPU가 60%를 넘거나 상주
  LLM이 처리 중이면 `busy` → 아니면 `free`. 작업 줄 API가 답하지 않으면 `down`.
- **GPU별 VRAM 막대**: 그 GPU의 상주 서비스 + 그 GPU에서 도는 작업 + 「그 밖」(`used`에서 아는 몫을 뺀 것).
- **시간 띠**: 끝났거나 도는 작업을 막대로(`ended − ran … ended`), 그 뒤에 사용률 표본.

## 로컬 모델 사용량 막대

위와는 별개입니다. `BRIDGE_QWEN_METRICS`는 vLLM 형식의 Prometheus 주소를 가리킵니다. Bridge가 이 누적 카운터를 1분마다 읽어
차이를 지역 날짜·시간대별로 쌓습니다.

```
vllm:prompt_tokens_total{…}       vllm:generation_tokens_total{…}
vllm:request_success_total{…}     vllm:prefix_cache_hits_total{…}
process_start_time_seconds
```

시작 시각이 바뀌거나 카운터가 줄면 다시 뜬 것으로 봅니다.
