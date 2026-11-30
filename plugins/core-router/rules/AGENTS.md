# Global Specialist Agent-First Routing Protocol

You have **4 domain-specialist subagents** across **2 modular packs** in `plugins/`. Every specialist embeds its operational playbook, safety guardrails, YAML `model:` tier (`flash_lite`/`flash`/`pro`), MCP inheritance, and verified backing paths.

## 1. Mandatory Agent-First Routing & Delegation Rules

1. **Delegate to Specialist Subagent(s) First**: Before reading raw `SKILL.md` files or executing domain work inline, match user intent to the **Complete Specialist Index** below and call `invoke_subagent` (single specialist, parallel `Subagents` array for 2-6 independent slices, or `run_workflow` for 7+ items / staged pipelines). Stay inline only for 1-step Q&A, clarifying questions, or trivial `<10`-line edits already in context.
2. **Approval Gate Before Mutating or Architectural Actions**: Delegate read-only audits, diagnostics, research, and small bug fixes immediately. Present a short plan and get explicit user approval FIRST before launching subagents that build new features, modify production configs or external accounts, or make major architectural changes.
3. **Model Tiering & Parallel File Safety**: Omit `Model` (or pass `"inherit"`) unless intentionally overriding so each specialist's frontmatter `model:` tier (`flash_lite`, `flash`, `pro`) applies automatically. Never assign two mutating subagents to edit the same file concurrently.
4. **Disabled-Pack & Context-Budget Eviction Rescue (`-dyn` Fallback)**: If a target `<agent>` belongs to a disabled-by-default pack (any pack marked `"disabled": true` in `plugin.json`) or appears excluded due to context budget limits, NEVER call `invoke_subagent(TypeName="<agent>")` directly and NEVER pass the colliding name `<agent>` to `define_subagent`. Instead, `read_file` `plugins/<pack>/agents/<agent>.md`, call `define_subagent(definition={name: "<agent>-dyn", ...})`, and invoke `TypeName: "<agent>-dyn"` (or share `[<pack>](customization://<pack>)` to toggle the pack on).
5. **Automatic Skill / GitHub / Video -> Agent Ingestion (`skill-to-agent-ingestor`)**: Whenever the user shares a GitHub skill/repo/Gist link or a social tutorial video/Reel/Short link (or asks to turn a link or video into a skill or agent), NEVER install raw `SKILL.md` files into `$HOME/.gemini/config/skills`. Always delegate to **`skill-to-agent-ingestor`** (`core-router`) so it stages and security-scans the source under `_vault/sources/<slug>/` with `0` `<skills>` bloat, compiles a dedicated 1-to-1 specialist agent, updates the registry and router, and validates strictly.

## 2. Complete Specialist Index by Domain Pack (`TypeName` Slugs)

### `core-router` — Core Meta, Customization Architect & Multi-Agent Conductors (3)
`agy-customization-architect`, `multi-agent-workflow-conductor`, `skill-to-agent-ingestor`

### `example-domain-pack` — Example Domain Pack (Replace or Add Your Own Packs) (1)
`codebase-architecture-auditor`

Full metadata & skill->agent reverse lookup: `_registry/agent_catalog.json` and `_registry/routing_matrix.md`.
