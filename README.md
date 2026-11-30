# AI Memory (MCP server)

One MCP server that shares your skills with every AI tool. Write a skill once in
Codex, Claude, Cursor, etc., and use it everywhere, without copying it.

## What it reads

Any folder of `<skill-name>/SKILL.md`, in this order (first one wins on name clashes):

| Source label     | Folder |
|------------------|--------|
| `custom`         | anything in `SKILLS_HUB_DIRS` (`:`-separated) |
| `shared`         | `~/.skills` (a neutral home for skills you want everywhere) |
| `codex`          | `~/.codex/skills` |
| `codex-system`   | `~/.codex/skills/.system` |
| `claude`         | `~/.claude/skills` |
| `agents`         | `~/.agents/skills` |
| `cursor`         | `~/.cursor/skills` |
| `kiro`           | `~/.kiro/skills` |
| `opencode`       | `~/.config/opencode/skills` |
| `copilot`        | `~/.copilot/skills` |
| `claude-desktop` | newest copy of the Claude desktop app's skills |

Skills are re-scanned on every call, so new or edited skills show up immediately.

## What it gives AI tools

- `list_skills(source?)`: every skill, its description and where it came from
- `search_skills(query)`: find the skills that match a task
- `get_skill(name)`: full `SKILL.md` instructions, the skill folder path and its file list
- `read_skill_file(name, path)`: read a reference/script inside a skill (cannot leave the skill folder)
- Resource `skill://<name>` and prompt `use_skill(name, task)`

## Shared context between tools

| Tool | What it does |
|------|--------------|
| `list_sessions(app)` | Recent Codex / Claude Code chats on this Mac (`app` = `codex`, `claude`, `all`) |
| `read_session(id="latest", app)` | The user + assistant messages of a chat, so another tool can continue it |
| `save_handoff(title, summary, next_steps, from_app, …)` | Writes a note to `~/.skills-hub/handoffs/` |
| `list_handoffs()` / `read_handoff("latest")` | Read those notes from any tool |
| `ask_codex(question, folder?)` | Runs Codex once (read-only) and returns its answer |
| `ask_claude(question, folder?)` | Runs Claude Code once (can read files, can't change them) and returns its answer |

Examples:

- Codex ran out of credits → in Claude: *"continue my latest Codex chat"*. Claude reads the
  Codex transcript straight from `~/.codex/sessions`, so Codex doesn't need credits for this.
- Before switching on purpose → in Codex: *"save a handoff for this"*. Then in Claude:
  *"pick up the latest handoff"*. A handoff is cleaner than a raw transcript.
- Second opinion → in Claude: *"ask Codex the same question and compare"*.

Limits:

- Only chats stored on this Mac can be read: Codex (app and CLI) and Claude Code (terminal
  and the desktop app's Code tab). Claude's regular chat tab and claude.ai keep chats online,
  so for those use `save_handoff` instead.
- `ask_codex` uses your Codex credits; `ask_claude` uses your Claude plan. Neither sees the
  current chat, so the asking AI must include the context in the question.
- `ask_claude` needs the `claude` command signed in once: run `claude` in Terminal and type `/login`.
- Asking can take a few minutes. Codex stops waiting on MCP tools after 60s by default, so add
  `tool_timeout_sec = 600` under `[mcp_servers.ai-memory]` in `~/.codex/config.toml`.

## Check it

```bash
uv run --script skills_hub.py --list
```

## Connect your tools

Replace `<FOLDER>` with the folder holding `skills_hub.py`. The full path to `uv` is used
because desktop apps don't load your shell `PATH`.

**Claude Code**

```bash
claude mcp add --scope user ai-memory -- /Users/anushayaramala/.local/bin/uv run --script <FOLDER>/skills_hub.py
```

**Codex** (CLI and app share `~/.codex/config.toml`)

```bash
codex mcp add ai-memory -- /Users/anushayaramala/.local/bin/uv run --script <FOLDER>/skills_hub.py
```

or add to `~/.codex/config.toml`:

```toml
[mcp_servers.ai-memory]
command = "/Users/anushayaramala/.local/bin/uv"
args = ["run", "--script", "<FOLDER>/skills_hub.py"]
tool_timeout_sec = 600
```

**Claude desktop app**: the Code tab uses the Claude Code setup above. For the Chat tab, quit
Claude (Cmd+Q) and run `./add_to_claude_desktop.sh` from Terminal; the app overwrites
`claude_desktop_config.json` while it is open.
**Cursor**: `~/.cursor/mcp.json`. **Kiro**: `~/.kiro/settings/mcp.json`. Same JSON shape for all three:

```json
{
  "mcpServers": {
    "ai-memory": {
      "command": "/Users/anushayaramala/.local/bin/uv",
      "args": ["run", "--script", "<FOLDER>/skills_hub.py"]
    }
  }
}
```

Restart the app after editing its config.

## Using it

Just ask normally ("tailor my resume for this JD"). The server tells the model to check
`search_skills` first. To force it: "use the resume-tuner skill from ai-memory".

## Notes

- Skills that drive a browser or local scripts still need the tool using them to have
  that ability (e.g. a Claude-in-Chrome skill run from Codex needs Codex's browser tools).
- The `claude-desktop` folder is a per-session copy managed by the app. For skills you
  wrote in Claude (e.g. `fde-job-tracker`, `fde-job-screener`), copy them into `~/.skills`
  for a stable home.
