# Setup

**English** · [한국어](setup.ko.md)

## Requirements

| Required | |
| --- | --- |
| macOS | launchd runs the server; `caffeinate` keeps the Mac awake while a turn runs |
| Python 3.13 | Tested with Homebrew's. Nothing to install (standard library only) |
| Claude Code CLI | Signed in with `claude auth login` |
| tmux | Recommended. Without it sessions still run, but you can't peek in through a tmux window |
| git | Needed by the Changed files tab |

| Optional — register if you have it | |
| --- | --- |
| Local model · company gateway | A server that speaks the Anthropic Messages API (e.g. LiteLLM in front of vLLM) |
| Helper model | An OpenAI-style `/v1/chat/completions` endpoint, or Claude |
| GPU | A box you can SSH into, or the [GPU box API](gpu-api.md) |
| Codex CLI | Signed in with `codex login` |

## Install

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
cp deploy.env.example deploy.env   # optional — public URL etc. Models and the GPU can be set in the UI
./deploy_mac.sh restart
bridge passwd
```

`deploy_mac.sh` copies the code to `~/opt/bridge`, copies `deploy.env` to `bridge.env`,
registers the launchd job, and links the `bridge` · `tb` commands into `~/.local/bin`.

**Everyday commands**

| Command | When |
| --- | --- |
| `./deploy_mac.sh` | Only `web/` changed — a browser reload picks it up |
| `./deploy_mac.sh restart` | `server/` or `deploy.env` changed. Running turns survive |
| `./deploy_mac.sh restart-now` | Unload and reload launchd right away |
| `bridge status` | Server state · password set or not · logged-in devices |
| `bridge login-link` | 10-minute one-time login URL (first login, forgotten password) |
| `bridge logout-all` | Log out every device |
| `bridge models` | Engines and models available right now |
| `bridge config` | View · change · test the environment settings |

If Python lives elsewhere: `PY=/usr/local/bin/python3 ./deploy_mac.sh`.

## First setup

After logging in, open **Settings (gear) › Environment**, turn on only what you use, and press "Save and check". The connection is tested right away.

| You have | Set |
| --- | --- |
| Claude only | Nothing |
| Local model · gateway | URL · key · model name. Helper model = that server's `/v1/chat/completions` |
| GPU box | `user@host` under "Read nvidia-smi over SSH". First check `ssh user@host nvidia-smi` works without a password |

From the terminal: `bridge config set BRIDGE_GPU_SSH me@gpu-box` · `bridge config check`.
Values set in the UI win over `deploy.env`.

## Local model

Bridge runs the same Claude Code CLI with only `ANTHROPIC_BASE_URL` pointed at your model server.

```
BRIDGE_QWEN_BASE_URL=http://localhost:4000         # server that speaks /v1/messages
BRIDGE_QWEN_KEY=~/.config/bridge/local-llm.key     # key file
BRIDGE_QWEN_MODELS="qwen4-35b-a3b=Qwen4 35B"       # first is the default
BRIDGE_QWEN_CTX="qwen4-35b-a3b=256K"               # context limit — for the context % bar and auto-compaction
BRIDGE_LLM_URL=http://gpu-box:8001/v1/chat/completions   # helper model
BRIDGE_QWEN_METRICS=http://gpu-box:8001/metrics          # optional: daily usage
```

Good to know:

- Effort is passed as `reasoning_effort`. `bridge models --probe` checks which levels a model accepts, and only those are shown.
- Deep and ultra are not model settings; Bridge builds them from extra calls.
- Local sessions get `CLAUDE_CODE_ATTRIBUTION_HEADER=0` so the inference server's prefix cache keeps hitting.
- If you swap several local models, use `BRIDGE_LOCAL_LLMS` → [Configuration](configuration.md#engines-and-models)

## Codex

With `codex login` done, Codex appears in the engine list.

- No per-tool approval. The permission mode is the sandbox (allow all · workspace write · auto · review only).
- Answers arrive in chunks; there is no side chat or desktop hand-off.
- Transcripts use the same format as other sessions, so list · search · summary · usage all work.

## Reaching it from outside

The server listens on `127.0.0.1:8198` only. Put an HTTPS reverse proxy in front. The proxy must:

- pass WebSocket upgrades (terminal), keep long responses open (SSE), and not buffer responses
- send `X-Forwarded-Proto: https` (the login cookie gets `Secure`)
- allow large request bodies if you attach big files (up to 300 MB per file; files over 32 MB are sent in 32 MB parts, so allowing 40 MB per request is enough and Cloudflare's 100 MB limit is not hit)

nginx example:

```nginx
upstream bridge_app {
    server 127.0.0.1:8198;       # from Docker: host.docker.internal:8198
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

- Use an upstream with `keepalive` instead of `proxy_pass http://host:8198`. Opening a new connection per request made page-file requests fail under load.
- A sub-path (`/code/`) works too: strip the prefix and send `X-Forwarded-Prefix /code`. A dedicated host name is still safer.
- Finally set `BRIDGE_PUBLIC_URL=https://bridge.example.com` and run `./deploy_mac.sh restart`.

## Security checklist

Bridge is a remote shell with a UI. Whoever gets in can run commands as your macOS user.

- Use a long password (under 10 characters is refused). Repeated failures are blocked for a while.
- HTTPS and a dedicated host name only. Another gate in front helps (Cloudflare Access · VPN · IP allow list).
- The login cookie lasts 30 days, `HttpOnly; Secure; SameSite=Strict`. Write requests need the `X-Bridge: 1` header and the same origin.
- In unfamiliar repositories use "ask every time" or "auto-accept edits" instead of "allow all".
- Log out on shared computers (or `bridge logout-all`).
- Don't run the same session in the web UI and the terminal at once — the transcript forks.
- `~/bridge-data` (mode 700) holds the password hash · login tokens · attachments.

## Tests

Tests start their own server with a throw-away data folder. **Read the run line at the top of each file first and follow it** — some tests need environment variables.

| Test | Covers | Model |
| --- | --- | --- |
| `tests/smoke_api.py` | Login · sessions · permission cards · attachments · terminal | Claude Haiku |
| `tests/survive_test.py` | Kill the server mid-turn and reattach | Claude Haiku |
| `tests/archive_test.py` | Session archive (`BRIDGE_DATA` · `BRIDGE_ARCHIVE` must point at temp folders) | None |
| `tests/sched_test.py` · `sched_live.py` | Scheduled messages · auto-resume | None · Haiku |
| `tests/autopick_test.py` · `checkpoint_test.py` · `autopick_live.py` | Persona auto-pick · restore points | None · None · Haiku + local model |
| `tests/llmstate_test.py` | Local-model down detection · per-feature model choice | None |
| `tests/saferm_test.py` | "Allow all" auto-approval decisions | None |
| `tests/projgroup_test.py` | Project groups · project window | None |
| `tests/planreview_test.py` | Finding plans · persona review | None (fake replies) |
| `tests/digest_test.py` · `persona_test.py` · `tidy_test.py` · `remote_test.py` | At a glance · persona · list upkeep · remote features | None (fake replies) |
| `tests/mcpman_test.py` | MCP server management (real CLI in a temp HOME) | None |
| `node tests/tasktext_test.mjs` | Task-map text ⇄ graph | None |
| `tests/readonly_test.py` · `deep_test.py` · `taskprompt_test.py` | Review only · deep/ultra · task-map prompt bar | Local model |

If a test was cut off, clean up with `tmux -L bridge-<port> kill-server`.
