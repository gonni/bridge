# Architecture

**English** · [한국어](architecture.ko.md)

For people who want to change Bridge or build on it.

```
browser ── https ── reverse proxy ── 127.0.0.1:8198  Bridge server (server/app.py)
                                       ├─ REST + SSE (state · live output · permission requests)
                                       ├─ WebSocket (web terminal)
                                       │
     ┌─ per session ──────────────────────┴──────────┐
     │ tmux -L bridge · session b-<id>               │
     │   holder.py ── claude -p (stream-json) ───────┼──→ Anthropic or model server → vLLM
     │      ⇅ ~/bridge-data/runs/<id>.<time>/ files  │
     └───────────────────────────────────────────────┘
                                       ├─ ~/.claude/projects/*.jsonl  transcripts (read only)
                                       ├─ GPU box: job queue API + status API
                                       └─ local model: /v1/chat/completions · /models · /metrics
```

## Design principles

| Principle | Meaning |
| --- | --- |
| **Claude Code is the engine** | A session = `claude -p --input-format stream-json --output-format stream-json --permission-prompt-tool stdio`. No agent is rebuilt, so new CLI models · commands · MCP · skills come along on their own |
| **Transcripts are not copied** | `~/.claude/projects/<folder>/<session>.jsonl` is read in place. The same conversation moves between the terminal and the desktop app. Only appended parts are read |
| **Local model = one more engine** | The same CLI with `ANTHROPIC_BASE_URL` · token · model aliases swapped. Tools · permissions · resume behave the same |
| **Codex = one adapter** | `server/codexshim.py` turns `codex exec --json` events into stream-json. The engine list lives in `server/engines.py` alone |
| **Standard library only** | Server: `http.server` · `threading` · `pty` · `subprocess`. UI: hand-written ES modules. No build; deploy is `rsync` |

## Sessions that survive the server

The CLI is not a child of the server. `server/holder.py` starts it inside tmux (`tmux -L bridge`) and talks to the server through files only.

| File | Written by | Contents |
| --- | --- | --- |
| `spec.json` | server | Arguments · working folder · environment |
| `in.jsonl` | server | Lines for the CLI's stdin (`{"type": "bridge_close"}` = close input) |
| `out.jsonl` | holder | The CLI's stdout as is |
| `pid.json` · `rc` | holder | Process id · exit code |
| `bridge.json` | server | How far `out.jsonl` has been processed |

- If the server stops (crash · deploy · restart), the turn keeps going. The restarted server quietly re-reads `out.jsonl` to rebuild state, then continues after the recorded position.
- So `./deploy_mac.sh restart` is always safe. Called inside a session it only leaves `restart.request`, and the server restarts itself through launchd.
- The holder ignores `SIGHUP` and holds `caffeinate -i` during a turn.
- Not covered: reboot · logout (the next message uses `--resume`), web terminal · side chat (children of the server).
- Quiet processes are stopped after `idle_minutes` (default 30). The next message starts a new one with `--resume`.
- Peek in: `tmux -L bridge ls` · `tmux -L bridge attach -t <name>`.

## Permission modes

Permission requests arrive as stdio control messages, show as cards, and answers go back the same way.

- **Review only**: `--permission-mode dontAsk` + `--disallowedTools Edit Write MultiEdit NotebookEdit` + a read-only instruction. The deny list is set only at launch, so switching restarts an idle process.
- **Safety-check auto-allow** (`auto_allow_bypass`, allow-all sessions only): `runner._auto_allow` answers "allow" to tool requests the CLI asks separately as `safetyCheck` (`rm` inside `bash -c`, writes to `.git`, etc.). Questions · plan approvals are still asked, and a card appears only when an `rm` target is `/` · `~` · `/Users` · `/Volumes/<disk>` · a system folder (`saferm.catastrophic`).
- **Safe-rm auto-allow** (`auto_safe_rm`, only when the above is off): `server/saferm.py` answers when every target is a fixed path in `/tmp` or the project. Variables · `$( )` · `~` · `..` · `.git` · links leading outside don't pass.
- Every auto-allow is written to `logs/audit.log` and shown as a one-line note in the chat.

## Scheduled messages (`server/sched.py`)

- Schedules live in `schedule.json` and survive a server restart. When: "after the limit resets" (Claude only) or "at a set time".
- **Auto-resume** (`auto_resume`): when a turn ends at the limit (`rate_limit_event` `rejected` + error ending, or a "You've hit your limit …" reply), a schedule is created. Not if one is already waiting; stops after 4 limit hits in a row.
- **Detecting the reset**: at the expected time (`resetsAt`) + 45 s, one word goes to Haiku (`runner.probe_rate`). Skipped if another session already got "allowed". Still blocked → wait for the new time; check failed → retry after 2 · 5 · 10 · 15 minutes.
- **Sending**: the same path as the Send button (`app.deliver`). After the turn if the session is busy, 3 s apart for several. App push + a `sched` line in `audit.log`.

## Persona auto-pick · restore points (`server/autopick.py` · `server/checkpoint.py`)

- A schedule with `pick` on turns on the session's `autopick` when it is sent. The server looks every 3 s and answers a session that stopped for a choice: question cards, plan cards the model made on its own, and turns that end with a written question (extracted by the decision helper).
- **Prediction**: `decide.predict(auto=True)`, local model only, so persona data never leaves. If the model is down, it retries until it is back.
- **Left for you**: choices that cannot be undone (deploy · push · sending things out · deleting outside the folder · changing production data), tool permission requests, and plan approval in sessions you put in plan mode. The model judges whether a choice can be undone; if the judgement is missing, the choice is left for you.
- **Ends when**: you send something, interrupt, an error occurs, or after 10 choices per resume.
- **Restore point**: made before each choice; no point, no choice. In a git repository it commits everything uncommitted to the current branch (`--no-verify`, also held by `refs/bridge/cp/<id>`). Likely secrets, files over 50 MB and nested repositories are left out. During a merge or rebase it only makes a side commit that does not touch the branch.
- **Folders without git**: kept in a separate repository under `checkpoints/shadow/`. Text files up to 1 MB only, so images and video do not come back.
- **Restoring**: the current state is saved as a point first. Code: only file contents change; the branch and its history stay. Conversation: the same session continues from there with `--resume-session-at`; if it was compacted since, a new session copied up to that point opens.

## Side chat · deep · ultra

All three use `claude -p --resume <session> --fork-session --no-session-persistence` with read-only tools. They see the whole conversation, share the cache and leave no record.

- **Side chat**: answers questions while the main turn runs.
- **Ultra**: appends drafts from three branches with different angles to the user message so the main session compares them.
- **Deep**: sends one automatic review message when the turn ends.

## Helper model (`llmstate.py` · `llmroute.py`)

- **`llmstate`**: checks `/models` (or `BRIDGE_LOCAL_LLM_HEALTH`) for each model in `BRIDGE_LOCAL_LLMS`. Missing name = down. Rechecks every 10 s if any is down, 20 s if all are up, and immediately after a failed call. Changes are pushed to the UI as `{"t": "llm"}`.
- **`llmroute`**: per feature (`titles` · `tasks` · `digest` · `sumup` · `qsum` · `persona` · `decide` · `planrev` · `kofix`): `active` · `model:<id>` · `claude` · `off`. Stored in the `llm_routes` setting; empty falls back to `*`, then to `BRIDGE_HELPER`. `kofix` can't pick Claude.
- While the chosen model is down, the feature makes no calls and resumes when it is back.

## Task map (`tasks.py` · `tasksync.py`)

- Board: a tree of nodes · edges between siblings · status rolled up from leaves · an undoable operation log.
- UI · text pane · prompt bar · `tb` · automation all produce batches of the same operations (`add` · `update` · `log` · `link` · `edge` · `move` · `remove`).
- Automation runs one at a time on a worker thread (so it never piles onto the local model). End-of-turn sync batches for 45 s, rate-limited per node.
- Model replies are applied one operation at a time to a copy; only the bad ones are dropped.
- **Update from conversations** (`taskflow.py`): a conversation read for the first time is boiled down to "steps" (4 at a time, `tasks/reads/<session>.json`); the model only decides how those steps are grouped. Status · log · order · any open step it left out are carried over by code. Whether a step already exists on the board is asked separately.
- **New messages only** (`taskread.py`): remembers message offsets per file (`tasks/text_index.json`) and sends only what comes after each task's read position. Nothing new means no model call.
- If the model is off, jobs that read conversations wait and continue when it is back. A restarted server resumes an unfinished update.

## At a glance (`digest.py`)

- **`digest/index.json`**: remembers only position · time per file and reads only appended parts. Knows "is there anything new" without a model.
- **`digest/sessions/<id>.json`**: the summarized state + "read up to here". A rerun sends the previous state + new conversation only. Done items are appended, new ones only.
- **`digest/overall.json`**: ranks priorities from session states alone. Not called again if the input fingerprint is unchanged.
- **Analysing with Claude**: Messages API first (standard-library HTTP · structured output · caching), then `claude -p --tools "" --setting-sources ""` on failure. Credit · auth failures are remembered for 30 minutes (low credit comes back as 400 `invalid_request_error`). The automatic refresh on opening the page uses the local model only.

## Work persona (`persona.py`)

Local model only, three stages.

1. **Extraction (no model)**: time · length · shape of your messages, time to reply, question-card choices, interrupts · rejections. Automatic notices and `sdk-*` conversations are left out. Transcripts are deleted after about 30 days, so the extracted data is kept separately.
2. **Per-session observation**: per message, act · decisions · corrections · standing rules · trait scores (−2 to +2). Only new messages are sent.
3. **Clustering**: new observations are grouped into principles 70 at a time, merged above 30. Evidence counts · periods are counted by code. Finally the portrait · thinking steps · automation candidates are written.

## Project window (`projinfo.py`)

- Fields you write (`group` · `todos` · `roadmap` · `plan_docs` · `links`) are stored on the project (`POST /api/projects/<id>`).
- Things found automatically are gathered by `GET /api/projects/<id>/info`: open task-map items · planning-doc candidates (root and `docs/` · `plan/` etc.) · files written with `Write` in conversations · public URLs from conversations · file links in this folder.
- Transcripts are read incrementally, remembering the position per file.

## Plans · persona review (`plandocs.py` · `planreview.py`)

- **Finding**: scans the folder's `.html` files and sorts them into plans · reports · other by `<title>` and path. The conversation that made a plan is the one whose tool input first mentions its path.
- **Reading page**: adding `?rv=1` to the HTML preview (`/p/<key>/…`) injects a text locator (`preview.LOCATOR`). The page has an opaque origin, so it talks to Bridge only through `postMessage`.
- **Review**: two calls per reviewer. ① write comments → ② check each against the plan (`wrong` · `known` are removed). Code confirms that quotes really exist in the text (letters and digits only).
- Results go to `planreview/<path hash>.json`, progress is `{"t": "planrev"}`. Your own reviewers are in the `plan_personas` setting.
- "My persona" is called with `local_only`. Persona data is never put into other reviewers' requests.

## MCP servers (`mcpman.py`)

- The source of truth is Claude Code's config (`~/.claude.json` · `.mcp.json`). Sessions start without `--strict-mcp-config` and inherit it.
- Reads go to the files directly; edits go through `claude mcp add-json <name> -` (stdin) · `claude mcp remove`. The CLI refuses stdin when `CLAUDE*` variables are set, so it is called with them removed.
- The masked-value marker (`__bridge_keep__`) restores the original value; on failure the old config is put back.
- The server runs the connection test itself: Streamable HTTP (JSON · SSE, `Mcp-Session-Id`) and stdio. `${VAR}` · `${VAR:-default}` are expanded in the same environment as sessions.
- Sessions started before the change are marked "restart needed"; applying stops idle ones now and busy ones after the turn.

## List upkeep · conversation references · preview

- **Automatic titles** (`tidy.py`): only conversations with `title_by` = `auto`. Once after the first turn, then every 4 turns + 15 minutes. Renaming sets `user`, which is left alone.
- **Auto-archive**: conversations unopened for more than `auto_archive_days` only get `archived` (files stay). Pinned · working · unseen ones are skipped.
- **Conversation references** (`sessref.py`): on send, the composer markers `@세션(…)` (summary) · `@세션전체(…)` (full) attach the summary or full text (up to 80,000 characters) in a `<bridge-session-refs>` block.
- **HTML preview** (`preview.py`): `/p/<key>/<path>`. The key is the permission (unguessable · read-only for that folder · 6 hours · memory only), and `sandbox` (without allow-same-origin) keeps the page away from Bridge cookies · API.

## Working remotely

- **Dev-server relay** (`relay.py`): `/l/<key>/<path>` → `127.0.0.1:N` (all methods · chunked · WebSocket). Keys last 6 hours · extend on use · memory only. Absolute-path requests are matched by `Referer`, then the relay cookie `bridge_relay`. **It runs same-origin**, so only open your own dev servers.
- **File links** (`preview.grant_file`): `/p/<key>/<file>` (`?dl=1` to download). Kept in `filelinks.json` (600) for the chosen period.
- **Entire Mac**: the file API's `project=fs` is the root `/` (the same power as the terminal).
- **zip · upload**: `GET /api/files/zip` (50,000 files · 4 GB cap), `POST /api/files/put` (streamed, then swapped in; 409 if it exists → `overwrite=1`).
- **App push** (`push.py` · `web/sw.js`): standard Web Push, VAPID ES256 signed with the standard library. **Payload-less pushes** only wake the device; the service worker fetches the content from `/api/push/pull` (titles never pass through the push service). Skipped while a tab is watching.
- **Decision helper** (`decide.py`): last answer → gist · things to weigh · multiple choice. Up to 300 in `decide.json`, never put into the conversation.
- **Query summaries** (`qsum.py`): title + 1–6 key points, up to 2,000 in `qsum.json`.
- **5-hour usage** (`window.py`): finds the window start by binary search and reads only after it. Weight = (input + cache write×1.25 + cache read×0.1 + output×5) × model factor — a rough figure for ranking.

## Language

- **Browser**: Korean is the source text. `t(ko, …)` · `tn(n, ko, singular, plural)` · `L(ko, en)`. Dictionaries in `web/js/lang/en/<module>.js`. The language comes from `<html data-lang>` (filled in by the server).
- **Server**: `tr()` in `server/i18n.py` translates via `i18n_en.py`. Values the UI must compare carry a language-neutral `why` marker alongside.
- **Local model**: in English mode a language rule is appended to every call.
- `tools/i18n_check.mjs` catches unwrapped Korean · missing dictionary keys · placeholder mismatches. Exempt lines carry `// i18n-ok`.

## GPU panel

The server calls the GPU box's two APIs on the browser's behalf (2 s cache) and adds a one-line verdict. Utilisation is sampled every 10 s and kept for one hour. Approve · cancel are passed on to the job queue API. → [GPU box API](gpu-api.md)

## Source map

```
server/
  app.py         HTTP routes · SSE hub · static files · login check
  runner.py      session lifecycle · CLI protocol · permission flow · model list · self-restart
  holder.py      keeps one CLI alive inside tmux (standalone file)
  engines.py  codexshim.py                engine · model · effort lists, Codex adapter
  transcript.py  usage.py  window.py      transcript reader, token totals, 5-hour window usage
  store.py  auth.py  config.py  setup.py  state.json, login, settings, environment setup
  files.py  term.py  links.py  archive.py files/git, terminal, URL list, archive
  btw.py  deep.py  sumup.py  kofix.py     side chat, deep/ultra, flow summary, Korean clean-up
  digest.py  persona.py                   At a glance, work persona
  sched.py                                scheduled messages
  autopick.py  checkpoint.py              persona auto-pick, restore points
  saferm.py                               rm auto-allow decisions
  llmstate.py  llmroute.py                local-model watch, per-feature model choice
  projinfo.py                             project window
  plandocs.py  planreview.py              finding plans · extracting text, persona review
  tidy.py  sessref.py  preview.py         titles · archive, conversation references, preview · file links
  relay.py  push.py  qsum.py  decide.py   dev-server relay, app push, query summaries, decision helper
  mcpman.py                               MCP servers
  tasks.py  tasksync.py  taskflow.py  taskread.py  taskapi.py  taskconv.py   task map
  gpu2.py  qwenuse.py  codexuse.py        GPU box client, local-model · Codex usage
  i18n.py  i18n_en.py                     UI language
web/             index.html · js/ (ES modules) · css/ · vendor/ (xterm, marked, highlight.js, DOMPurify)
bin/             bridge (admin command) · tb (task map CLI)
tools/           mock_gpu.py · i18n_check.mjs
tests/           tests that start their own server
```
