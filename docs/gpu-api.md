# GPU box API

**English** · [한국어](gpu-api.ko.md)

> You do not have to build an API. Pick "Read nvidia-smi over SSH" under **Environment › GPU status** and Bridge shows
> utilisation, VRAM, power and the processes using the GPU with nothing installed on the box. The APIs in this document
> are for when you also want the job queue (running, waiting, approval) and finer detail.

Bridge does not manage GPUs itself. It reads two small JSON APIs on your GPU machine and draws the panel from them:

| Setting | API | Used for |
| --- | --- | --- |
| `BRIDGE_GPUQ` | job queue / scheduler | VRAM and RAM by owner, running and queued jobs, approve / cancel, logs |
| `BRIDGE_GPU_STATUS` | hardware status | utilisation, power, temperature, CPU — and the one-hour utilisation history |

Both can be the same server. `tools/mock_gpu.py` implements everything below in about 250 lines and is the easiest
starting point for wiring Bridge to your own scheduler (or to a thin wrapper around `nvidia-smi`).

```bash
python3 tools/mock_gpu.py --port 8394
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 python3 -m server.app
```

All sizes are in GB unless noted. Unknown fields are ignored; missing optional fields just leave a blank in the UI.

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

`util` is percent, `mem_*` is MiB, `power*` is watts. Bridge samples this every 10 seconds for the timeline.

## Queue API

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

- `residents` are long-running services that own memory outside the queue (an LLM server, an image server). The key
  `qwen4` is special: Bridge uses its `state` / `busy` / `evicted` to warn in local-model sessions when the model is
  down, and to label the approve button.
- `outside` lists processes using a GPU without going through the queue.
- `free` is what the scheduler would still hand out (after reservations), which may be less than physically free.
- `events` are preformatted log lines, newest last.

A job:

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
| `state` | `queued`, `running`, `done`, or a failure word (`failed`, `killed`, `oom`, `cancelled`, …) |
| `gpu` | what was requested: a GPU index, `"any"`, or `"cpu"` |
| `on` | the GPU it actually runs on (`null` while queued or for CPU jobs) |
| `vram`, `ram` | reserved amounts |
| `evict` | residents that must be stopped first. A queued job with a non-empty `evict` and `approved: false` is shown as **needs approval** |
| `why` | for queued jobs, why it is waiting |
| `waited`, `ran` | seconds in the queue / seconds running |
| `ended`, `rc` | finish time (epoch seconds) and exit code |
| `usage`, `peak` | measured now / highest so far |

### `GET /api/log?ref=<id>&n=<lines>`

Plain text: the last `n` lines of the job's output.

### `POST /api/approve` · `POST /api/cancel`

Body `{"ref": "<job id>"}` (approve also sends `"by": "bridge-web"`). Any JSON reply is passed through. Bridge writes
both actions to its audit log with the caller's IP.

## What Bridge derives

- **Verdict**: `approve` if any queued job needs approval → `queue` if anything is queued → `busy` if something runs,
  a GPU is above 60 %, or the resident LLM is busy → `free`. `down` if the queue API does not answer.
- **VRAM bar per GPU**: residents on that GPU + running jobs on it + "other" (`used` minus the known owners).
- **Timeline**: finished and running jobs as bars (`ended − ran … ended`), over the utilisation samples.

## Local-model usage meter

Separate from the above: `BRIDGE_QWEN_METRICS` points at a vLLM-style Prometheus endpoint. Bridge reads these
counters once a minute and accumulates the differences per local day and hour:

```
vllm:prompt_tokens_total{…}       vllm:generation_tokens_total{…}
vllm:request_success_total{…}     vllm:prefix_cache_hits_total{…}
process_start_time_seconds
```

A changed start time or a counter going backwards is treated as a restart.
