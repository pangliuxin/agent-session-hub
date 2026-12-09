# agent-session-hub

**Unified session hub for AI coding agents** — search, resume, and hand off conversations across Claude Code, OpenCode, and Codex from a single CLI.

English | [中文文档](./README.zh-CN.md)

![agent-session-hub demo](https://raw.githubusercontent.com/pangliuxin/agent-session-hub/main/assets/demo.png)

## The problem

When you run multiple AI agents (Claude Code, OpenCode, Codex) in parallel across projects and machines, your sessions scatter across incompatible formats and locations. Finding "what did I do last week on the k8s RBAC thing?" means hunting through four different history stores. Resuming a session in a different agent means starting from zero.

**agent-session-hub** fixes that:

- **Unified index** — all sessions from all agents, full-text searchable
- **One-command resume** — search by keyword, pick from a ranked list, the right agent launches with full context
- **Cross-agent handoff** — take an OpenCode session and continue it in Claude Code (or vice versa), with an LLM-compressed summary bridging the gap
- **Event-driven indexing** — sessions index automatically when an agent goes idle, not on a timer
- **Herdr sidebar panel** — see live agent status and search sessions without leaving the window

## Supported agents

| Agent | Session store | Resume |
|---|---|---|
| Claude Code | `~/.claude/projects/**/*.jsonl` | `claude --resume <id>` |
| OpenCode | `~/.local/share/opencode/opencode.db` | `opencode --session <id>` |
| Codex | `~/.codex/sessions/**/*.jsonl.zst` | `codex resume <id>` |
| Antigravity (Gemini) | `~/.gemini/antigravity-cli/conversation_summaries.db` | `agy --conversation <id>` |

## Install

```bash
git clone https://github.com/pangliuxin/agent-session-hub ~/.local/share/agent-session-hub
cd ~/.local/share/agent-session-hub
pip install zstandard   # for Codex .zst decompression

# add CLI to PATH
ln -sf ~/.local/share/agent-session-hub/hub.py ~/.local/bin/hub
chmod +x ~/.local/bin/hub

# build initial index
hub index
```

## Usage

```bash
# full-text search across all agents
hub search kubeconfig
hub search "k8s rbac"
hub search 容灾

# list sessions
hub list
hub list --source claude
hub list --project k8s

# inspect a session
hub show 4f71898e          # full transcript
hub summary 4f71898e       # task + final conclusions only

# resume — search → pick from ranked list → agent launches with full context
hub resume k8s rbac
hub resume 容灾
hub resume 4f71898e        # direct by id prefix

# cross-agent handoff (long sessions get LLM-compressed summary)
hub handoff k8s rbac opencode    # claude session → opencode
hub handoff ses_db06 claude      # opencode session → claude
hub handoff 95bbdf5d antigravity # any session → Antigravity

# live agent status (via Herdr)
hub live
hub read t23               # read an agent's screen
hub send t23 "continue"    # send a message to an agent

# update index manually
hub index
hub index --rebuild        # full rebuild from scratch
```

## Search syntax (SQLite FTS5)

```bash
hub search "k8s rbac"          # AND: both terms must appear
hub search "k8s OR 多活"        # OR
hub search "kube*"             # prefix match
hub search "\"同城多活\""       # exact phrase
hub search "密钥 NOT 证书"      # NOT
```

Hyphenated keywords (`wink-deploy`) are handled automatically — bare hyphens are treated as word separators so they never trigger FTS5 column-subtraction errors. If you write an explicit FTS5 expression (with `OR` / `NOT` / `*` / quotes), it is passed through untouched.

## Troubleshooting

- **`索引库不存在`** — run `hub index` first.
- **Search misses recent sessions** — the event daemon may not be running; run `hub index`, or start the daemon (see below). Incremental indexing only picks up files whose mtime changed, so `--rebuild` forces a full rescan if something looks stale.
- **`sqlite3.OperationalError: no such column`** — you hit an old version that passed hyphenated keywords straight to FTS5; pull the latest `hub.py`.
- **Codex sessions missing** — `pip install zstandard` and re-run `hub index --rebuild`.
- **Mod panel doesn't appear** — check the panel is in `~/.config/herdr-app/mods/hub-panel/` and the sidebar layout lists it; Herdr hot-reloads on file change.

## Roadmap

- [ ] Cursor / Gemini CLI session support
- [ ] Cross-machine index sync
- [ ] Interactive handoff wizard
- [ ] Web UI

## Event-driven indexing with Herdr

If you use [Herdr](https://herdr.dev), sessions index automatically whenever a local agent goes idle:

```bash
# start the event daemon (keep-alive background terminal)
hc run --bg --keep ~/.local/share/agent-session-hub/hub-event-daemon.sh

# check it's running
hc ls --all
```

## Herdr sidebar panel

Copy `herdr-mod-hub-panel/` into `~/.config/herdr-app/mods/hub-panel/`.  
Herdr hot-reloads it immediately. The panel appears in the sidebar with:

- Live list of local agents (click to focus)
- Session search (copy a keyword, click the search box)
- Clicking a result copies `hub resume <id>` to the clipboard

## Security

- **Secrets are redacted before indexing** — patterns matching `LTAI…` (Alibaba Cloud), `AKIA…` (AWS), `sk-…` (OpenAI), and `password=/token=` key-value pairs are replaced with `[REDACTED]` in the index. Original session files are never modified.
- `index.sqlite` contains full session text. Keep it on an encrypted volume (FileVault on macOS: `fdesetup status`).
- Set `chmod 700 ~/.local/share/agent-session-hub` to restrict access.

## Architecture

```
~/.claude/projects/**/*.jsonl          ─┐
~/.local/share/opencode/opencode.db    ─┼─ indexer.py ──► index.sqlite (FTS5)
~/.codex/sessions/**/*.jsonl.zst       ─┘
                                              │
                                           hub.py
                              ┌────────────────────────────┐
                              │  search / list / show       │
                              │  resume / handoff           │
                              │  live / read / send (hc)   │
                              └────────────────────────────┘
```

## Files

| File | Purpose |
|---|---|
| `hub.py` | CLI: search, list, show, summary, resume, handoff, live, read, send, index |
| `indexer.py` | Parses Claude / OpenCode / Codex sessions → SQLite FTS5 |
| `hub-event-daemon.py` | Listens to `hc events`, triggers index on agent idle |
| `hub-event-daemon.sh` | Wrapper for Herdr keep-alive terminal |
| `herdr-mod-hub-panel/` | Herdr sidebar mod |

## Requirements

- Python 3.10+
- `zstandard` pip package (Codex support)
- Claude Code, OpenCode, or Codex (at least one)
- [Herdr](https://herdr.dev) for `hub live/read/send` and the sidebar panel (optional)

## License

MIT
