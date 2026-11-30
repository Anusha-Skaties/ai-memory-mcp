# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.2,<2", "pyyaml>=6"]
# ///
"""Skills Hub: one MCP server that shares your agent skills with every AI tool.

It scans the skill folders of Codex, Claude, Cursor, Kiro, etc. (any folder
holding `<skill>/SKILL.md`) and exposes them over MCP, so a skill written once
can be used from any MCP client without re-creating it.

It also shares context between tools: read each other's recent chats, leave
handoff notes, and ask the other AI a question directly.

Run:   uv run --script skills_hub.py
Extra folders: set SKILLS_HUB_DIRS to a list of paths separated by ":".
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml
from mcp.server.fastmcp import FastMCP

HOME = Path.home()

# (source label, folder or glob). Missing folders are skipped.
DEFAULT_ROOTS: list[tuple[str, str]] = [
    ("shared", str(HOME / ".skills")),
    ("codex", str(HOME / ".codex/skills")),
    ("codex-system", str(HOME / ".codex/skills/.system")),
    ("claude", str(HOME / ".claude/skills")),
    ("agents", str(HOME / ".agents/skills")),
    ("cursor", str(HOME / ".cursor/skills")),
    ("kiro", str(HOME / ".kiro/skills")),
    ("opencode", str(HOME / ".config/opencode/skills")),
    ("copilot", str(HOME / ".copilot/skills")),
    # Claude desktop app copies its skills into a per-session folder; use the newest.
    (
        "claude-desktop",
        str(HOME / "Library/Application Support/Claude/local-agent-mode-sessions/skills-plugin/*/*/skills"),
    ),
]

TEXT_SUFFIXES = {".md", ".txt", ".py", ".js", ".ts", ".sh", ".json", ".yaml", ".yml", ".toml", ".csv", ".html", ".css"}
MAX_READ_BYTES = 200_000


@dataclass
class Skill:
    name: str
    description: str
    source: str
    path: Path
    also_in: list[str] = field(default_factory=list)

    @property
    def skill_md(self) -> Path:
        return self.path / "SKILL.md"


def _roots() -> list[tuple[str, Path]]:
    entries = list(DEFAULT_ROOTS)
    for extra in filter(None, os.environ.get("SKILLS_HUB_DIRS", "").split(":")):
        entries.insert(0, ("custom", os.path.expanduser(extra)))

    roots: list[tuple[str, Path]] = []
    for label, pattern in entries:
        matches = [Path(p) for p in glob.glob(pattern)] if any(c in pattern for c in "*?[") else [Path(pattern)]
        matches = [m for m in matches if m.is_dir()]
        if not matches:
            continue
        if label == "claude-desktop":
            matches = [max(matches, key=lambda p: p.stat().st_mtime)]
        roots.extend((label, m) for m in matches)
    return roots


def _parse_frontmatter(text: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
        return data if isinstance(data, dict) else {}
    except yaml.YAMLError:
        # Fall back to naive `key: value` lines for slightly invalid YAML.
        out = {}
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip().strip("\"'")
        return out


def discover() -> dict[str, Skill]:
    """Scan every root; the first folder that defines a skill name wins."""
    skills: dict[str, Skill] = {}
    for label, root in _roots():
        for skill_md in sorted(root.glob("*/SKILL.md")):
            try:
                meta = _parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            name = str(meta.get("name") or skill_md.parent.name).strip()
            if name in skills:
                skills[name].also_in.append(label)
                continue
            skills[name] = Skill(
                name=name,
                description=" ".join(str(meta.get("description", "")).split()),
                source=label,
                path=skill_md.parent.resolve(),
            )
    return skills


def _get(name: str) -> Skill:
    skills = discover()
    if name in skills:
        return skills[name]
    lowered = {k.lower(): v for k, v in skills.items()}
    if name.lower() in lowered:
        return lowered[name.lower()]
    raise ValueError(f"No skill named {name!r}. Call list_skills to see what is available.")


def _files(skill: Skill) -> list[str]:
    out = []
    for p in sorted(skill.path.rglob("*")):
        rel = p.relative_to(skill.path)
        if p.is_file() and not any(part.startswith(".") for part in rel.parts):
            out.append(str(rel))
    return out


mcp = FastMCP(
    "ai-memory",
    instructions=(
        "This server shares the user's reusable agent skills (playbooks written for Codex, Claude, "
        "Cursor and other tools). At the start of a task, call list_skills (or search_skills) and, if a "
        "skill's description matches what the user wants, call get_skill and follow its instructions "
        "exactly as if it were one of your own skills. Paths inside a skill are relative to the "
        "skill_dir that get_skill returns; read extra files with read_skill_file.\n\n"
        "It also shares context between the user's AI tools. When the user wants to continue work "
        "started in another tool, call list_handoffs/read_handoff first, then list_sessions and "
        "read_session to read that tool's chat. When the user is stopping, switching tools or running "
        "out of credits, call save_handoff. When they want another AI's opinion, call ask_codex or "
        "ask_claude and show its answer next to yours."
    ),
)


@mcp.tool()
def list_skills(source: str | None = None) -> list[dict]:
    """List every available skill with its name, description and which tool it came from.

    Args:
        source: optional filter such as "codex", "claude", "claude-desktop", "cursor", "shared".
    """
    return [
        {"name": s.name, "description": s.description, "source": s.source}
        for s in discover().values()
        if source is None or s.source == source
    ]


@mcp.tool()
def search_skills(query: str, limit: int = 10) -> list[dict]:
    """Find skills relevant to a task by keyword match on name and description."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    scored = []
    for s in discover().values():
        hay_name, hay_desc = s.name.lower(), s.description.lower()
        score = sum(3 * (w in hay_name) + (w in hay_desc) for w in words)
        if score:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [{"name": s.name, "description": s.description, "source": s.source} for _, s in scored[:limit]]


@mcp.tool()
def get_skill(name: str) -> dict:
    """Load a skill's full instructions (SKILL.md) plus the list of its supporting files.

    Follow the returned instructions. Bundled scripts can be run from skill_dir.
    """
    s = _get(name)
    return {
        "name": s.name,
        "source": s.source,
        "skill_dir": str(s.path),
        "instructions": s.skill_md.read_text(encoding="utf-8", errors="replace"),
        "files": _files(s),
    }


@mcp.tool()
def read_skill_file(name: str, path: str) -> str:
    """Read a supporting file inside a skill (e.g. "references/answers.md")."""
    s = _get(name)
    target = (s.path / path).resolve()
    if not target.is_relative_to(s.path):
        raise ValueError("Path must stay inside the skill folder.")
    if not target.is_file():
        raise ValueError(f"{path!r} not found in skill {s.name!r}. Files: {_files(s)}")
    if target.suffix.lower() not in TEXT_SUFFIXES and target.suffix:
        return f"(binary file, {target.stat().st_size} bytes) at {target}"
    data = target.read_bytes()[:MAX_READ_BYTES]
    return data.decode("utf-8", errors="replace")


@mcp.resource("skill://{name}")
def skill_resource(name: str) -> str:
    """The SKILL.md of a skill, as a resource clients can attach."""
    return _get(name).skill_md.read_text(encoding="utf-8", errors="replace")


@mcp.prompt()
def use_skill(name: str, task: str = "") -> str:
    """Run one of your skills on a task (shows up as a slash command in many clients)."""
    s = _get(name)
    body = s.skill_md.read_text(encoding="utf-8", errors="replace")
    ask = f"\n\nTask: {task}" if task else ""
    return (
        f"Use the skill below (files live in {s.path}; read extras with read_skill_file).\n\n"
        f"{body}{ask}"
    )


# ---------------------------------------------------------------------------
# Shared context: chat history, handoff notes, asking the other AI
# ---------------------------------------------------------------------------

HUB_DIR = Path(os.environ.get("SKILLS_HUB_HOME", HOME / ".skills-hub"))
HANDOFF_DIR = HUB_DIR / "handoffs"
CODEX_SESSIONS = [HOME / ".codex/sessions", HOME / ".codex/archived_sessions"]
CLAUDE_SESSIONS = HOME / ".claude/projects"
# Wrapper messages the apps inject into the user turn; not something the user typed.
_NOISE = re.compile(r"^\s*(<|# Files mentioned by the user|# AGENTS\.md|Caveat:)")


def _text_parts(content) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        c.get("text", "")
        for c in content
        if isinstance(c, dict) and c.get("type") in ("text", "input_text", "output_text")
    )


def _codex_messages(path: Path) -> tuple[dict, list[tuple[str, str]]]:
    meta, msgs = {}, []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            p = d.get("payload") or {}
            if d.get("type") == "session_meta":
                meta = {"id": p.get("id"), "cwd": p.get("cwd"), "started": p.get("timestamp")}
            elif d.get("type") == "response_item" and p.get("type") == "message" and p.get("role") in ("user", "assistant"):
                text = _text_parts(p.get("content")).strip()
                if text and not (p["role"] == "user" and _NOISE.match(text)):
                    msgs.append((p["role"], text))
    return meta, msgs


def _claude_messages(path: Path) -> tuple[dict, list[tuple[str, str]]]:
    meta, msgs = {"id": path.stem}, []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("type") not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
                continue
            meta.setdefault("cwd", d.get("cwd"))
            meta.setdefault("started", d.get("timestamp"))
            text = _text_parts((d.get("message") or {}).get("content")).strip()
            if text and not (d["type"] == "user" and _NOISE.match(text)):
                msgs.append((d["type"], text))
    return meta, msgs


def _session_files(app: str) -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    if app in ("codex", "all"):
        for root in CODEX_SESSIONS:
            files += [("codex", p) for p in root.rglob("*.jsonl")] if root.is_dir() else []
    if app in ("claude", "all") and CLAUDE_SESSIONS.is_dir():
        files += [("claude", p) for p in CLAUDE_SESSIONS.glob("*/*.jsonl")]
    return sorted(files, key=lambda x: x[1].stat().st_mtime, reverse=True)


def _load_session(app: str, path: Path):
    return _codex_messages(path) if app == "codex" else _claude_messages(path)


@mcp.tool()
def list_sessions(app: str = "all", limit: int = 10) -> list[dict]:
    """List recent chats from Codex and/or Claude Code on this Mac, newest first.

    Args:
        app: "codex", "claude" or "all".
        limit: how many chats to return.
    """
    out = []
    for source, path in _session_files(app):
        meta, msgs = _load_session(source, path)
        first_user = next((t for r, t in msgs if r == "user"), "")
        if not first_user:
            continue
        out.append({
            "app": source,
            "id": meta.get("id") or path.stem,
            "folder": meta.get("cwd"),
            "last_active": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="minutes"),
            "first_message": " ".join(first_user.split())[:200],
            "messages": len(msgs),
        })
        if len(out) >= limit:
            break
    return out


@mcp.tool()
def read_session(id: str = "latest", app: str = "all", last_messages: int = 30) -> dict:
    """Read the conversation (user and assistant text only) of a Codex or Claude Code chat.

    Use it to pick up where another tool left off. Tool calls are omitted.

    Args:
        id: a session id from list_sessions, or "latest" for the most recent chat of `app`.
        app: "codex", "claude" or "all" (narrows which chats "latest" looks at).
        last_messages: how many of the most recent messages to include.
    """
    for source, path in _session_files(app):
        if id != "latest" and id not in path.stem:
            continue
        meta, msgs = _load_session(source, path)
        if not msgs:
            continue
        shown = msgs[-last_messages:]
        return {
            "app": source,
            "id": meta.get("id") or path.stem,
            "folder": meta.get("cwd"),
            "total_messages": len(msgs),
            "transcript": "\n\n".join(f"[{r}]\n{t[:4000]}" for r, t in shown),
        }
    raise ValueError(f"No {app} session matching {id!r}. Call list_sessions to see ids.")


@mcp.tool()
def save_handoff(title: str, summary: str, next_steps: str, from_app: str, files: str = "", folder: str = "") -> str:
    """Save a handoff note so another AI tool can continue this work.

    Args:
        title: short name of the work, e.g. "Dice job applications".
        summary: what was done and decided so far.
        next_steps: what should happen next, in order.
        from_app: the tool writing this note, e.g. "codex" or "claude".
        files: important files or links, one per line.
        folder: the project folder the work is in.
    """
    HANDOFF_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50] or "handoff"
    path = HANDOFF_DIR / f"{stamp}_{slug}.md"
    parts = [
        f"# {title}",
        f"From: {from_app} · {datetime.now().isoformat(timespec='minutes')}" + (f" · Folder: {folder}" if folder else ""),
        f"## Summary\n{summary}",
        f"## Next steps\n{next_steps}",
    ]
    if files:
        parts.append(f"## Files\n{files}")
    path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return f"Saved handoff {path.name}"


@mcp.tool()
def list_handoffs(limit: int = 10) -> list[dict]:
    """List saved handoff notes, newest first."""
    if not HANDOFF_DIR.is_dir():
        return []
    notes = sorted(HANDOFF_DIR.glob("*.md"), reverse=True)[:limit]
    return [{"name": p.name, "title": p.read_text(encoding="utf-8").splitlines()[0].lstrip("# ")} for p in notes]


@mcp.tool()
def read_handoff(name: str = "latest") -> str:
    """Read a handoff note by name, or the newest one with "latest"."""
    notes = sorted(HANDOFF_DIR.glob("*.md"), reverse=True) if HANDOFF_DIR.is_dir() else []
    if not notes:
        raise ValueError("No handoff notes saved yet.")
    note = notes[0] if name == "latest" else HANDOFF_DIR / Path(name).name
    if not note.is_file():
        raise ValueError(f"No handoff named {name!r}. Call list_handoffs.")
    return note.read_text(encoding="utf-8")


def _find_bin(env: str, name: str, fallbacks: list[str]) -> str:
    for candidate in [os.environ.get(env), shutil.which(name), *fallbacks]:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError(f"Could not find the {name} command. Set {env} to its full path.")


def _run(cmd: list[str], cwd: str, timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"Gave up after {timeout}s waiting for an answer.") from e


@mcp.tool()
def ask_codex(question: str, folder: str = "", timeout_sec: int = 600) -> str:
    """Ask Codex a question and return its answer, e.g. for a second opinion.

    Codex runs read-only: it can look at files in `folder` but not change them.
    Include any context Codex needs in the question; it can't see this chat.
    """
    codex = _find_bin("CODEX_BIN", "codex", ["/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex", "/Applications/Codex.app/Contents/Resources/codex"])
    with tempfile.TemporaryDirectory() as tmp:
        answer_file = Path(tmp) / "answer.txt"
        cwd = os.path.expanduser(folder) if folder else str(HOME)
        r = _run(
            [codex, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
             "--color", "never", "-o", str(answer_file), question],
            cwd, timeout_sec,
        )
        if answer_file.is_file() and answer_file.read_text().strip():
            return answer_file.read_text().strip()
    raise RuntimeError(f"Codex did not answer (exit {r.returncode}): {(r.stderr or r.stdout)[-1500:]}")


@mcp.tool()
def ask_claude(question: str, folder: str = "", timeout_sec: int = 600) -> str:
    """Ask Claude (via Claude Code) a question and return its answer, e.g. for a second opinion.

    Claude can read files in `folder` but not change them or run commands.
    Include any context Claude needs in the question; it can't see this chat.
    """
    claude = _find_bin("CLAUDE_BIN", "claude", [str(HOME / ".local/bin/claude"), "/opt/homebrew/bin/claude"])
    cwd = os.path.expanduser(folder) if folder else str(HOME)
    r = _run(
        [claude, "-p", question, "--output-format", "text", "--no-session-persistence",
         "--allowedTools", "Read,Grep,Glob,WebSearch,WebFetch", "--disallowedTools", "Bash,Edit,Write,NotebookEdit"],
        cwd, timeout_sec,
    )
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    raise RuntimeError(f"Claude did not answer (exit {r.returncode}): {(r.stderr or r.stdout)[-1500:]}")


def main() -> None:
    import sys

    if "--list" in sys.argv:
        for s in discover().values():
            extra = f" (also in {', '.join(s.also_in)})" if s.also_in else ""
            print(f"{s.name:40} [{s.source}]{extra}")
        return
    mcp.run()


if __name__ == "__main__":
    main()
