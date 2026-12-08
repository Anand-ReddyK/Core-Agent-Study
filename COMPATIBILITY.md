# Cross-agent compatibility

The learning state and recorder are independent of any AI vendor. They use Python 3.10+, JSON, JSONL, Markdown, CSS, and browser JavaScript. No MCP server, host-specific hook, API key, or proprietary tool is required.

## Skill discovery

| Agent | Canonical or adapter location | Invocation |
|---|---|---|
| OpenCode | `.agents/skills/<name>/SKILL.md` | Automatic from descriptions or explicit skill invocation |
| Codex | `.agents/skills/<name>/SKILL.md` | Implicit matching or explicit `$`/`/skills` selection |
| Antigravity | `.agents/skills/<name>/SKILL.md` | Autonomous or `/<name>` |
| Claude Code | `.claude/skills/<name>/SKILL.md` thin adapter | Automatic from descriptions or `/<name>` |

Sources: `OPENCODE-SKILLS`, `CODEX-SKILLS`, `ANTIGRAVITY-SKILLS`, and `CLAUDE-SKILLS` in `resources.md`.

Launch the agent from this project root. Some hosts stop discovery at a Git root or only inspect the current workspace when no Git repository exists. This project intentionally works from its root without requiring Git.

## Portable skill chaining

Canonical skills contain instructions such as “invoke `visualize`”.

1. If the host has native skill invocation, invoke the named skill.
2. Otherwise, read `.agents/skills/<name>/SKILL.md` and follow it in the same conversation.
3. Keep the same session ID while chaining; do not start a duplicate session.
4. Claude adapters only point to canonical instructions, so behaviour has one source of truth.

No host can be guaranteed to choose a skill autonomously in every conversation: model selection and permissions are host-controlled. The routing table in `AGENTS.md`, clear descriptions, and direct-file fallback make the behaviour recoverable regardless.

## Recorder guarantees

- Real UTC timestamps from Python's `datetime`, never model-authored times.
- Active-duration segments exclude pauses.
- Atomic JSON replacement reduces partial-file writes.
- One active session per project prevents duplicate metric updates.
- Detailed session files plus append-only activity JSONL preserve evidence.
- Standard-library unit tests cover timing, scoring, prerequisites, suggestions, and persistence.
- Dashboard data is generated JavaScript, so `artifacts/dashboard.html` works over `file://` without CORS or a local server.

## Host limitations

- Manually opening an HTML file cannot reliably update project JSON. Report external/manual study to an agent so it can record honest unverified study time.
- File permissions and simultaneous agents are environment concerns. Use one active session and avoid concurrent recorder commands.
- Skill auto-discovery may require a host reload/restart after adding files. The canonical files can always be read manually.
