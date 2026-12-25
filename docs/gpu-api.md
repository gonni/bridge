# GPU box API

**English** · [한국어](gpu-api.ko.md)

Bridge does not manage the GPU itself. It reads two small JSON APIs on the GPU box to draw the GPU panel.

> **No API needed to start.** Pick "Read nvidia-smi over SSH" under Environment › GPU status and Bridge shows
> utilisation · VRAM · power · processes with nothing installed on the box. Use the APIs below when you also want the job queue (running · queued · approval).

| Setting | API | Used for |
| --- | --- | --- |
| `BRIDGE_GPUQ` | Job queue (scheduler) | VRAM · RAM by owner, running · queued jobs, approve · cancel, history |
| `BRIDGE_GPU_STATUS` | Hardware status | Utilisation · power · temperature · CPU, one-hour history |

Both can be the same server. `tools/mock_gpu.py` (about 250 lines) implements everything below, so it is a good starting point.

```bash
python3 tools/mock_gpu.py --port 8394
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 python3 -m server.app
```

- Sizes are in GB unless noted.
- Unknown fields are ignored; missing fields just leave a blank in the UI.

## Status API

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

`util` is percent, `mem_*` is MiB, `power*` is watts. Bridge reads it every 10 s for the timeline.

## Job queue API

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
  "running": [ { "…job…" } ],
  "queued":  [ { "…job…" } ],
  "recent":  [ { "…job…" } ],
  "events": ["12-12 05:15:17 done thumbs-batch rc=0 · 380s"]
}
```

- `residents` are resident services that hold memory outside the queue (LLM server, image server …). The key `qwen4` is special: Bridge reads its `state` · `busy` · `evicted` to tell local-model sessions "the model is down", and uses it in the approve button text.
- `outside` lists processes using the GPU without going through the queue.
- `free` is what the scheduler can still hand out (after reservations), so it can be less than what is actually free.
- `events` are preformatted log lines, newest last.

One job:

```json
{
  "id": "86fdcae1", "name": "thumbs-batch-45", "state": "running",
  "profile": "comfy", "client": "claude-code:shop-web", "prio": 50, "note": "48 product thumbnails",
  "gpu": 0, "on": 0, "vram": 14.0, "ram": 8.0,
  "evict": [], "approved": false, "why": "",
  "waited": 0, "ran": 134, "ended": null, "rc": null,
  "usage": {"vram": 12.9, "ram": 5.6}, "peak": {"vram": 13.0, "ram": 5.8}
}
```

| Field | Meaning |
| --- | --- |
| `state` | `queued`, `running`, `done`, or a failure word (`failed`, `killed`, `oom`, `cancelled` …) |
| `gpu` | What was requested: a GPU index, `"any"`, `"cpu"` |
| `on` | The GPU it actually runs on (`null` while queued or for CPU jobs) |
| `vram`, `ram` | Reserved amounts |
| `evict` | Resident services that must go first. A queued job with a non-empty `evict` and `approved: false` shows as **needs approval** |
| `why` | Why it is waiting |
| `waited`, `ran` | Seconds queued / seconds running |
| `ended`, `rc` | End time (epoch seconds) and exit code |
| `usage`, `peak` | Measured now / highest so far |

### `GET /api/log?ref=<id>&n=<lines>`

Plain text: the last `n` lines of that job's output.

### `POST /api/approve` · `POST /api/cancel`

Body `{"ref": "<job id>"}` (approve also sends `"by": "bridge-web"`). The JSON reply is passed through. Bridge records both actions in the audit log with the requester's IP.

## What Bridge computes

- **Verdict** (first match from the top):
  `approve` (a job needs approval) → `queue` (queued jobs) → `busy` (running jobs · GPU above 60% · resident LLM busy) → `free`.
  `down` if the job queue API does not answer.
- **Per-GPU VRAM bar**: that GPU's residents + jobs running on it + "others" (`used` minus the known shares).
- **Timeline**: finished or running jobs as bars (`ended − ran … ended`), utilisation samples behind them.

## Local-model usage meter

Separate from the above. The cumulative counters at `BRIDGE_QWEN_METRICS` (a vLLM Prometheus URL) are read every minute and stacked by date and hour.

```
vllm:prompt_tokens_total{…}       vllm:generation_tokens_total{…}
vllm:request_success_total{…}     vllm:prefix_cache_hits_total{…}
process_start_time_seconds
```

A changed start time or a counter going down is treated as a restart.
