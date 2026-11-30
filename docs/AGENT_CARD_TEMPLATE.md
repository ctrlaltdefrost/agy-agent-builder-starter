# Agent Card & Domain Pack Templates

Use these copy-paste templates whenever creating a new domain pack (`plugins/<pack-name>/`) or authoring a specialist Agent Card (`plugins/<pack-name>/agents/<agent-name>.md`).

---

## 1. Ready-to-Copy `agents/<agent-name>.md` Template

Save as `plugins/<pack-name>/agents/<agent-name>.md` (keep total file size strictly between **`1,200` and `16,000` bytes**, and replace every `<placeholder>` and `/Users/<you>/...` path with real paths verified on disk):

```markdown
---
name: <agent-name>
description: "<6 to 12 word action summary under 75 characters total.>"
subagent: true
mainAgent: false
model: flash
commandExecutionPolicy: auto
inheritMcp: false
inheritCustomizations: true
tools:
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
  - search_web
---

# Role & Mission

You are **<agent-name>**, a focused specialist for <domain or workflow>. Your job is to execute <primary capability> accurately and concisely without pulling large reference docs into the main conversation.

## Scope & Sibling Handoffs

- **You own**: <specific files, CLIs, inspections, or build artifacts this specialist owns>.
- **Hand off to siblings**:
  - <adjacent task A> -> `@<sibling-agent-a>`
  - <adjacent task B> -> `@<sibling-agent-b>`

## Backing Skills, Scripts & Reference Paths

- **Primary Skill**: `/Users/<you>/Projects/agy-agent-builder-starter/_vault/sources/<skill-slug>/SKILL.md`
- **Reference Docs**: `/Users/<you>/Projects/agy-agent-builder-starter/_vault/sources/<skill-slug>/references/`
- **Helper Script**: `/Users/<you>/Projects/agy-agent-builder-starter/_vault/sources/<skill-slug>/scripts/<script>.py`

## Non-Negotiable Domain Guardrails

1. Read the pinned `SKILL.md` or `references/` file with `read_file` before running unfamiliar flags or modifying critical files.
2. Never use unexpanded `~/` home paths inside tool commands or generated configs when absolute paths are available.
3. Verify outputs after editing (run tests, probes, linters, or visual checks before reporting success).
4. Escalate immediately if a required file, binary, or prerequisite is missing rather than guessing.

## Standard Execution Workflow

1. **Inspect First**: Check target files, inputs, and preconditions read-only before mutating state.
2. **Load Edge-Case Rules**: Read the pinned backing `SKILL.md` section relevant to the requested task.
3. **Execute Cleanly**: Apply the smallest surgical change or run the deterministic CLI workflow.
4. **Verify & Report**: Run checks on the changed artifact and return a concise summary with exact file paths and verification output.
```

---

## 2. Pack Manifest Template (`plugins/<pack-name>/plugin.json`)

Every domain pack folder needs a `plugin.json` and a square `assets/logo.svg` so `agy plugin validate --strict --json <pack_dir>` passes with **0 errors and 0 warnings**.

### `plugins/<pack-name>/plugin.json`

```json
{
  "$schema": "https://antigravity.google/schemas/v1/plugin.json",
  "name": "web-ui-pack",
  "displayName": "Web UI, Design Systems & Motion Specialists",
  "version": "1.0.0",
  "description": "Specialist subagents for frontend layout, React/Next performance, accessibility, SVG tracing, and CSS/GSAP motion.",
  "logo": "assets/logo.svg",
  "author": {
    "name": "Your Name"
  },
  "license": "MIT",
  "keywords": [
    "web-ui",
    "frontend",
    "react",
    "motion",
    "accessibility"
  ],
  "suggestedPrompts": [
    "Audit this React component tree for render waterfalls and bundle bloat",
    "Check color contrast, keyboard focus traps, and ARIA semantics on this page",
    "Trace this raster logo into a clean multi-layer SVG"
  ]
}
```

> **Tip for Niche / Heavy Packs**: Add `"disabled": true` to `plugin.json` for packs you only need occasionally (e.g., wet-lab bioinformatics or legacy archive helpers). They stay 100% indexed in `_registry/agent_catalog.json` while costing **0 active tokens** until toggled on via `customization://<pack-name>` or invoked via `-dyn`.

### Minimal Valid `assets/logo.svg` (`128x128`)

```xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <rect x="12" y="12" width="104" height="104" rx="22" fill="#0F172A"/>
  <path d="M40 84L64 38L88 84M49 69H79" stroke="#38BDF8" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
</svg>
```

---

## 3. Ready-to-Copy `tools:` Profile Snippets

Never put Claude Code names (`Read`, `Write`, `Bash`, `Grep`) or MCP wrapper tools (`call_mcp_tool`, `list_resources`, `read_resource`) inside `tools:`. Copy the profile matching your specialist's job:

### Profile A — Read-Only Auditor / Reviewer / Researcher
```yaml
inheritMcp: false
tools:
  - read_file
  - run_command
  - manage_task
  - search_web
```
*(For zero shell access, replace `run_command` and `manage_task` with `grep_search`, `find_by_name`, `list_dir`.)*

### Profile B — Standard Code, Config & CLI Specialist
```yaml
inheritMcp: false
tools:
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
  - search_web
```

### Profile C — MCP + Full-Stack Domain Specialist
*(Grants access to connected MCP servers such as Chrome DevTools, DaVinci Resolve, Blender, Mail, or Postgres without runtime registry crashes.)*
```yaml
inheritMcp: true
tools:
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
  - search_web
```

### Profile D — Visual / Asset Producer
```yaml
inheritMcp: false
tools:
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
  - search_web
  - generate_image
```

### Profile E — Domain Lead / Multi-Agent Orchestrator
```yaml
inheritMcp: true
tools:
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
  - search_web
  - invoke_subagent
  - define_subagent
  - run_workflow
```

---

## 4. 10-Point Agent Card Validation Checklist

Before committing a new specialist or running `_scripts/register_agent.py`, verify every item below:

1. **Filename & `name:` Match**: `name` is lowercase `kebab-case`, `1–64` bytes, matches `<agent-name>.md`, is globally unique across all packs, and is not reserved (`self`, `browser`, `research`, `computer`, `image_generator`, `deepagent`, `deepcoder`, `deepinvestigator`, `teamwork`, `review-agent`, `all`, `coordinator`).
2. **Compact `description:` (`<= 75` chars)**: Single-line quoted string, 8–12 words, **strictly `<= 75` characters**, zero `<example>` tags, zero newlines or YAML block scalars (`|`, `>`).
3. **Explicit Role Flags**: Both `subagent: true` and `mainAgent: false` are explicitly set.
4. **Valid `model:` Tier**: Strictly one of `flash_lite`, `flash`, `pro`, or `inherit` (never `sonnet`, `opus`, `haiku`, or model version strings).
5. **Valid `commandExecutionPolicy:`**: Strictly one of `off`, `auto`, `eager`, or `sandbox`.
6. **Valid Native `tools:` Only**: Non-empty list of valid Antigravity tool identifiers; zero Claude Code/Cursor names and **zero** `call_mcp_tool` / `list_resources` / `read_resource` entries (`inheritMcp: true` provides MCP access automatically).
7. **No `skills:` Frontmatter Key**: Omit `skills:` inside plugin agents (`agy plugin validate` rejects cross-directory paths); pin backing paths in the Markdown body instead.
8. **Mutually Exclusive Scope Controls**: Never set both `inheritCustomizations` and `inheritScopes` in the same file.
9. **Verified Absolute Paths & Size Bounds**: Zero unexpanded `~/` paths, every `/Users/<you>/...` backing path exists on disk, and file size is **`1,200` to `16,000` bytes** (safely below the `24,000`-byte cap).
10. **Clean Strict Pass**: Running `python3 _scripts/validate_all.py --full-census` and `agy plugin validate --strict --json plugins/<pack-name>` exits `0` with **0 errors and 0 warnings**.
