# Architecture

**English** · [한국어](architecture.ko.md)

```
browser ── https ── reverse proxy ── 127.0.0.1:8198  Bridge server (server/app.py, ThreadingHTTPServer)
                                        │
                                        ├─ REST + server-sent events (state, streaming output, permission requests)
                                        ├─ WebSocket (web terminal, pty)
                                        │
                 per session            │
     ┌──────────────────────────────────┴──────────┐
     │ tmux -L bridge  ·  session b-<id>           │
     │   holder.py ── claude -p (stream-json) ─────┼──→ Anthropic  or  local gateway → vLLM
     │      ⇅ files in ~/bridge-data/runs/<id>.<t>/│
     └─────────────────────────────────────────────┘
                                        │
                                        ├─ ~/.claude/projects/*.jsonl   transcripts (read only by Bridge)
                                        ├─ GPU box: queue API + status API
                                        └─ local model: /v1/chat/completions (task map, summaries), /metrics (usage)
```

## Design choices

**Claude Code is the engine, Bridge is the cockpit.** A session is `claude -p --input-format stream-json
--output-format stream-json --permission-prompt-tool stdio`. Bridge sends user messages as JSON lines and renders what
comes back: text deltas, tool calls, results, permission requests. It does not reimplement the agent, so new CLI
capabilities — models, effort levels, slash commands, MCP servers, skills — arrive on their own. The model list and
each model's supported effort levels are taken from the CLI's `initialize` response.

**Transcripts are not copied.** History is read from Claude Code's own `~/.claude/projects/<folder>/<session>.jsonl`.
A conversation started in Bridge can be continued in the terminal (`claude --resume`) or the desktop app and vice
versa, and "resume" can list every conversation in a folder, wherever it began. Token usage, the links tab, summaries
and the task map all read the same files incrementally (they remember byte offsets).

**The local model is a backend, not a second code path.** A local session is the same CLI with
`ANTHROPIC_BASE_URL`, the auth token and every model alias pointed at your gateway. Everything else — tools,
permissions, resume — behaves identically.

**Standard library only.** `http.server`, `threading`, `pty`, `subprocess`, `json`. The web UI is hand-written ES
modules. Nothing to build, nothing to `pip install`; deployment is `rsync`.

## Sessions that survive the server

The CLI process is not a child of the server. Each one is started by `server/holder.py` inside a tmux session on a
private socket (`tmux -L bridge`), and the two sides talk through files in a run folder:

| File | Writer | Content |
| --- | --- | --- |
| `spec.json` | server | arguments, working directory, environment |
| `in.jsonl` | server | lines for the CLI's stdin; `{"type": "bridge_close"}` closes it |
| `out.jsonl` | holder | the CLI's stdout, verbatim |
| `pid.json`, `rc` | holder | process ids; exit code once everything is flushed |
| `bridge.json` | server | how far the server has processed `out.jsonl` |

When the server stops — crash, `SIGKILL`, redeploy, launchd restart — the turn simply continues. On start-up the
server finds live run folders, silently replays `out.jsonl` from the beginning to rebuild in-memory state (running
turn, partial text, unanswered permission cards), then resumes normal processing after the recorded offset so nothing
is counted twice. A permission request raised while the server was down is still waiting when it returns.

Consequences:

- `./deploy_mac.sh restart` is safe at any time, including from a session that is editing Bridge itself. Inside a
  session or web terminal it only drops a `restart.request` file; the server restarts itself through launchd.
- The holder ignores `SIGHUP` and holds `caffeinate -i` while a turn runs, so the Mac does not sleep mid-turn even if
  the server is down.
- Not covered: reboot or logout (the next message resumes the conversation with `--resume`), and the web terminal and
  side chats, which are children of the server.
- Look inside with `tmux -L bridge ls` and `tmux -L bridge attach -t <name>`.

Quiet processes are stopped after the idle timeout (default 30 minutes); the conversation stays and the next message
starts a new process with `--resume`.

## Permission modes

Tool permission requests arrive on stdio as control messages and are shown as cards; the answer goes back the same way.
Modes map to the CLI's permission modes, plus one Bridge adds:

- **Review only** starts the CLI with `--permission-mode dontAsk`, `--disallowedTools Edit Write MultiEdit
  NotebookEdit` and an appended read-only instruction, and tags each message. Switching in or out restarts the idle
  process, because the deny list only applies at launch.

## Side chat, deep and ultra

All three use the same trick: `claude -p --resume <session> --fork-session --no-session-persistence` with read-only
tools. The fork sees the whole conversation, shares its prompt cache, and leaves nothing behind.

- **Side chat** answers a question while the main turn keeps running.
- **Ultra** (local model) runs three forks with different stances first, then appends their drafts to your message so
  the main session can compare and act.
- **Deep** (local model) sends one automatic review message after the turn ends.

## Task map

`server/tasks.py` holds the board: nodes in a tree, edges between siblings, status aggregated from leaves, and an
operation log that makes every change undoable. All edits — UI, text pane, prompt bar, `tb`, automation — are batches
of the same operations (`add`, `update`, `log`, `link`, `edge`, `move`, `remove`).

`server/tasksync.py` runs the automation on a single worker thread so the local model, shared with coding sessions,
is never hit in parallel: placing new conversations, syncing after turns (debounced 45 s, rate-limited per node),
drafting graphs, and translating prompt-bar instructions. Model output is applied operation by operation on a copy
first; invalid operations are dropped rather than failing the batch.

## GPU panel

The browser may be anywhere, so the server polls the GPU box's two APIs itself (2-second cache), merges them into one
payload with a one-line verdict, and samples utilisation every 10 seconds into a one-hour ring for the timeline.
Approve and cancel are proxied to the queue API. See [gpu-api.md](gpu-api.md).

## Source map

```
server/
  app.py         HTTP routes, SSE hub, static files, auth checks
  runner.py      session lifecycle, CLI protocol, permission flow, model list, self-restart
  holder.py      keeps one CLI process alive inside tmux (stand-alone, stdlib only)
  transcript.py  reads Claude Code transcripts          usage.py   token accounting
  store.py       state.json (projects, sessions, settings)   auth.py   password, tokens, one-time links
  files.py  term.py  links.py  archive.py               files/git, pty terminal, URL list, archiving
  btw.py  deep.py  sumup.py  kofix.py                   side chat, deep/ultra, flow summary, Korean clean-up
  tasks.py  tasksync.py  taskapi.py  taskconv.py        task map board, automation, API, transcript reader
  gpu2.py  qwenuse.py                                   GPU box client, local-model daily usage
  config.py                                             settings
web/             index.html, js/ (ES modules), css/, vendor/ (xterm, marked, highlight.js, DOMPurify)
bin/             bridge (admin CLI), tb (task map CLI)
tools/           mock_gpu.py
tests/           end-to-end tests that start their own server
```
