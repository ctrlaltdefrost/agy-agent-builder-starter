# 1-Prompt Machine Bootstrapper

After cloning this repository (for example, to `~/Projects/agy-agent-builder-starter`), open the repository folder in **Antigravity** (App or `agy` CLI) and paste the entire prompt below into a fresh chat.

> **Prerequisites**: `agy` CLI (`agy --version`) and Python 3.9+ installed. Optional tools for future GitHub/video ingestion: `gh`, `yt-dlp`, `ffmpeg`, and `mlx_whisper` or `whisper-cli`.

---

## Copy & Paste This Prompt Into Antigravity

````markdown
You are setting up my modular Antigravity Specialist Agent Library inside this repository (`agy-agent-builder-starter`). Follow a strict, approval-gated 5-phase workflow. Do NOT modify `~/.gemini/config/` or create domain packs until I approve the Phase 2 architecture plan.

### Phase 1 — Read-Only Inventory & Engine Calibration
1. Read `docs/ENGINE_SPEC.md`, `docs/HOW_IT_WORKS.md`, and `docs/AGENT_CARD_TEMPLATE.md` so every Agent Card you author follows Antigravity's verified schema, `tools:` allowlist, and token-budget invariants.
2. Run the read-only machine census:
   ```bash
   python3 _scripts/scan_skills_census.py
   ```
3. Inspect the generated census under `_inventory/` and report back:
   - Total existing skills, plugins, MCP servers, and custom agents found on my machine.
   - Any broken or risky legacy customizations discovered (for example: invalid `model:` names like `sonnet` or `opus`, missing `mainAgent: false`, omitted `tools:`, Claude Code tool names like `Read`/`Bash`, `call_mcp_tool` listed inside `tools:`, `SKILL.md` files over `24,000` bytes, or `AGENTS.md` placed at plugin roots instead of `rules/AGENTS.md`).
   - Current estimated token footprint against the `20,000`-token `defaultCustomizationBudget`.

### Phase 2 — Domain Pack Architecture Proposal (APPROVAL GATE)
1. Group all discovered skills into **4 to 12 logical domain packs** (for example: `web-ui-pack`, `video-pipeline-pack`, `devops-pack`, `docs-research-pack`, `engineering-core-pack`, plus optional `"disabled": true` niche packs for rarely used tools).
2. Assign each proposed specialist agent:
   - A unique `kebab-case` `TypeName` (`<= 64` bytes, non-reserved),
   - A `model:` tier (`flash_lite`, `flash`, or `pro`),
   - Its target pack and backing `SKILL.md` / script / reference paths.
3. Estimate the post-build `<subagents>` token total (`~16–18` tokens per active Agent Card) and verify that `MCP + Active Skills + Workflows + Subagents` stays safely below `20,000` tokens.
4. **STOP AND ASK FOR MY APPROVAL** with the pack table, model-tier breakdown, and whether I want `plugins/example-domain-pack/` removed once my real packs are built. Do not write packs until I approve.

### Phase 3 — Parallel Agent Card Compilation
Once I approve the plan:
1. Scaffold each approved pack under `plugins/<pack-name>/` with:
   - `plugin.json` (valid manifest referencing `"logo": "assets/logo.svg"`, plus `"disabled": true` on on-demand niche packs),
   - `assets/logo.svg` (`128x128` SVG so `agy plugin validate --strict` passes with zero warnings),
   - `agents/<agent-name>.md` for every specialist (you may parallelize across packs, but NEVER assign two writers to the same file concurrently).
2. Every compiled `agents/<agent-name>.md` MUST satisfy all hard rules:
   - YAML `name` matches `<agent-name>.md`, `subagent: true`, `mainAgent: false`.
   - `description`: single-line quoted string, **8–12 words and `<= 75` characters**, zero `<example>` tags.
   - `model`: strictly `flash_lite`, `flash`, or `pro` (never `sonnet`/`opus`/`haiku`).
   - `commandExecutionPolicy`: `auto` or `sandbox`.
   - `tools`: explicit native Antigravity tool identifiers only (NEVER `Read`/`Write`/`Edit`/`Bash`/`Grep`, and NEVER `call_mcp_tool`/`list_resources`/`read_resource` — set `inheritMcp: true` instead).
   - Omit `skills:` in YAML frontmatter (inside plugins, relative `skills:` paths fail strict validation). Instead, include `## Scope & Sibling Handoffs` and `## Backing Skills, Scripts & Reference Paths` in the Markdown body using **verified existing absolute paths** on this machine (zero unexpanded `~/` paths).
   - File size strictly **`1,200` to `16,000` bytes** (well under the `24,000`-byte loader cap).
3. Update `_registry/packs.json` and `_registry/slice_<pack>.json` for every pack (and remove `plugins/example-domain-pack/` plus its slice entry if I approved replacing it).

### Phase 4 — Catalog Merge & Strict Validation Loop
1. Rebuild the global index, routing matrix, and Always-On Global Router:
   ```bash
   python3 _scripts/merge_and_finalize.py
   ```
   Confirm `plugins/core-router/rules/AGENTS.md` stays strictly under `16,000` bytes.
2. Run full validation and strict Antigravity plugin checks:
   ```bash
   python3 _scripts/validate_all.py --full-census
   ```
3. Fix every error or warning (`agy plugin validate --strict`, path integrity, description length, duplicate names, or census coverage gaps) and re-run until `validate_all.py --full-census` exits `0` with **zero errors and zero warnings**.

### Phase 5 — Dry-Run Preview & Safe Atomic Mount (FINAL CONFIRMATION GATE)
1. Preview the global mount without modifying `~/.gemini/config/`:
   ```bash
   python3 _scripts/mount_agent_library.py --dry-run
   ```
2. Show me:
   - The exact proposed `~/.gemini/config/plugins.json` entry (non-symlink mount to `<repo>/plugins`),
   - Any redundant legacy skill plugins proposed for disabling in `~/.gemini/config/config.json` (while preserving `0600` file permissions),
   - Where the timestamped backup (`_backups/<timestamp>/`) will be saved and the 1-second rollback command (`python3 _scripts/mount_agent_library.py --restore`).
3. **Ask for my explicit confirmation** before running:
   ```bash
   python3 _scripts/mount_agent_library.py --apply
   ```
4. Once applied, give me 2–3 short test prompts I can run in a fresh Antigravity session to verify Always-On Routing, specialist `invoke_subagent` delegation, and `customization://<pack>` toggling.
````
