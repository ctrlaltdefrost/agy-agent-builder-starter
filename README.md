# Antigravity Specialist Agent Library Starter (`agy-agent-builder-starter`)

Turn sprawling `SKILL.md` folders, GitHub repositories, and social tutorial videos into a clean, token-budget-proof library of **Antigravity Agent Cards** (`plugins/<pack>/agents/<name>.md`) wired through an **Always-On Global Router** — with **zero servers, zero Docker containers, and zero databases**.

Instead of loading dozens of multi-kilobyte `SKILL.md` files into every chat session or standing up Kubernetes/Postgres infrastructure, you store deep domain playbooks on disk as modular Antigravity plugins and expose only ultra-compact **~16-token Agent Cards** to the parent model until a specialist is actually called.

---

## Why Raw `SKILL.md` Sprawl Breaks at Scale

Antigravity enforces a strict **`20,000`-token `defaultCustomizationBudget`** on every turn. That single budget is **shared** across every active customization:

`MCP Tool Schemas + Enabled Skills + Workflows + Subagents <= 20,000 tokens`

When that sum crosses `20,000` tokens, Antigravity sorts every individual item **descending by token size** (`sortTruncatableItems`) and **evicts the largest items first** until the remainder fits under budget.

| Approach | How It Hits the `20,000`-Token Ceiling | Typical Per-Item Cost | What Happens Under Pressure |
| :--- | :--- | :--- | :--- |
| **Raw `SKILL.md` + Verbose Agent Sprawl** | Every active `SKILL.md` summary (~60–120 tok) and verbose `<example>` agent (~300 tok) competes directly with MCP servers and built-in `browser` (~1,150 tok). | **60–300+ tokens** per entry | Largest items (`browser`, verbose `code-reviewer` agents, heavy skills) get silently evicted; `SKILL.md` bodies > `24,000` bytes get truncated; unmounted skills go unused. |
| **Modular Agent Cards + Global Router + Vault (This Starter)** | Raw `SKILL.md` repos live in `_vault/` (`0` tokens). Each capability becomes a compact Agent Card (`<= 75`-char description) inside toggleable domain packs, routed via `rules/AGENTS.md` in a **separate** `20,000`-token rules budget. | **~16–18 tokens** per specialist | **250–350+ specialists** consume only ~4,000–5,600 customization tokens and sit at the **very bottom** of eviction sorting — protecting `browser` and every specialist from eviction. |

Because the parent session only sees `- <agent-name>: <8-12 word description>`, the full `2–16 KB` operational playbook inside `agents/<name>.md` costs **0 tokens in the main conversation** and loads only inside the isolated subagent context when invoked.

---

## Architecture Overview

```mermaid
flowchart TD
    User["Mac User or Antigravity Session"] --> Mount["~/.gemini/config/plugins.json (Non-symlink mount)"]
    Mount --> RouterPack["plugins/core-router/rules/AGENTS.md (Always-On Global Router)"]
    Mount --> DomainPacks["plugins/domain-pack/agents/*.md (Modular Agent Card Packs)"]

    RouterPack -->|"Separate 20,000-token defaultRulesBudget"| MainModel["Parent Session Context"]
    DomainPacks -->|"Shared 20,000-token budget (~16 tok/card)"| MainModel
    MainModel -->|"Toggle packs live via customization://pack-name"| ConfigJson["~/.gemini/config/config.json (Per-pack enabled state)"]

    MainModel -->|"invoke_subagent(TypeName)"| Subagent["Isolated Subagent Context (Loads full 2-16 KB playbook + model tier)"]
    Vault["_vault/sources/slug/ (0 active tokens: raw SKILL.md, scripts, OCR'd Reels)"] -->|"Pinned absolute paths inside agent body"| Subagent
    Registry["_registry/agent_catalog.json + routing_matrix.md"] -->|"Index & -dyn rescue lookup"| MainModel
```

### Key Building Blocks

- **`plugins/core-router/rules/AGENTS.md`**: Always-on Agent-First routing protocol and compact `TypeName` index. Lives in Antigravity's separate `20,000`-token `defaultRulesBudget` (`0` customization tokens).
- **`plugins/<domain-pack>/agents/<name>.md`**: Modular Agent Cards with strict `<= 75`-character descriptions, automatic `flash_lite` / `flash` / `pro` model tiering, native Antigravity `tools:` allowlists, and verified absolute paths to scripts on disk.
- **`_vault/sources/<slug>/`**: Zero-token staging directory for external GitHub repos, Gists, and transcribed/OCR'd tutorial Reels.
- **`~/.gemini/config/plugins.json`**: Mounts `plugins/` globally without symlinks (which `agy plugin` rejects) so edits hot-reload on the very next turn and domain packs can be toggled cleanly via `customization://<pack>`.

---

## How This Compares to `aregistry.ai` / A2A Agent Cards

If you have looked at Google's **A2A (Agent-to-Agent)** specification or **`aregistry.ai`**, the mental model maps almost 1-to-1 — except everything runs locally on plain files:

| Concept | `aregistry.ai` / Remote A2A Stack | `agy-agent-builder-starter` (Local Antigravity) |
| :--- | :--- | :--- |
| **Agent Card** | Hosted `/.well-known/agent.json` metadata describing identity, skills, capabilities, and endpoint | YAML frontmatter in `plugins/<pack>/agents/<name>.md` (`name`, `description`, `model`, `tools`, `inheritMcp`) |
| **Central Registry & Discovery** | PostgreSQL database + REST/gRPC registry API (`kagent` / registry service) | `_registry/agent_catalog.json` + `_registry/routing_matrix.md` + `plugins/core-router/rules/AGENTS.md` |
| **Execution Runtime** | Docker containers, Kubernetes pods, and HTTP/JSON-RPC endpoints | Native Antigravity `invoke_subagent` isolated contexts + local Python/Bash scripts pinned in `_vault/` |
| **Environment Toggling** | Namespace deployments / service meshes | `"disabled": true` in `plugin.json` or 1-click `customization://<pack>` toggles in `~/.gemini/config/config.json` |
| **Operational Overhead** | Docker, Kubernetes, Postgres, auth proxies | **Zero daemons** — pure Markdown, JSON, and 6 deterministic Python scripts |

---

## 2-Minute Quickstart

### Option A: 1-Prompt Automated Setup (Recommended)

1. **Clone the repository** anywhere on your Mac (recommended location):
   ```bash
   git clone https://github.com/ctrlaltdefrost/agy-agent-builder-starter.git ~/Projects/agy-agent-builder-starter
   cd ~/Projects/agy-agent-builder-starter
   ```
2. **Open the folder in Antigravity** (App or CLI `agy`).
3. **Copy and paste [`BOOTSTRAP_PROMPT.md`](./BOOTSTRAP_PROMPT.md)** into a fresh chat. The agent will run a read-only census of your existing skills and plugins, propose clean domain packs for your approval, compile validated Agent Cards, and safely preview + mount `~/.gemini/config/plugins.json` with a timestamped backup.

### Option B: Manual CLI Workflow

Run the deterministic toolchain step by step from the repository root:

```bash
# 1. Inventory existing skills, plugins, and agents on your Mac (read-only)
python3 _scripts/scan_skills_census.py

# 2. Stage a GitHub skill repo or social video into _vault/sources/<slug>/ (0 active tokens)
python3 _scripts/ingest_source.py --github "https://github.com/owner/repo"
# Or extract transcript + Vision OCR + contact sheet from a tutorial Reel/MP4:
python3 _scripts/ingest_source.py --reel "https://www.instagram.com/reel/EXAMPLE/"

# 3. Validate and register a new specialist Agent Card into a pack + catalog + router
python3 _scripts/register_agent.py \
  --pack example-domain-pack \
  --agent-file /path/to/my-specialist.md \
  --skill-id my-skill-slug

# 4. Or after batch-editing packs, rebuild _registry/* and core-router/rules/AGENTS.md
python3 _scripts/merge_and_finalize.py

# 5. Run full validation + `agy plugin validate --strict --json` across every pack
# (Use --example-census before running scan_skills_census.py, or --full-census after)
python3 _scripts/validate_all.py --full-census

# 6. Preview global mounting in ~/.gemini/config/plugins.json (no files modified)
python3 _scripts/mount_agent_library.py --dry-run

# 7. Apply mount atomically (saves timestamped 0600 backups in _backups/)
python3 _scripts/mount_agent_library.py --apply

# Roll back completely in 1 second if needed:
python3 _scripts/mount_agent_library.py --restore
```

---

## Repository Map & Documentation

```text
agy-agent-builder-starter/
├── README.md                       # Overview, architecture diagram, and quickstart
├── BOOTSTRAP_PROMPT.md             # 1-prompt gated setup workflow for your own Mac
├── docs/
│   ├── HOW_IT_WORKS.md             # Plain-English guide: Agent Cards, model tiers, router, -dyn, Reels
│   ├── ENGINE_SPEC.md              # Binary-verified Antigravity limits, schemas, tools, and budgets
│   └── AGENT_CARD_TEMPLATE.md      # Copy-paste Agent Card, plugin.json, tool profiles, and checklist
├── _inventory/                     # Machine-wide skill & agent census outputs
├── _registry/                      # packs.json, slice_*.json, agent_catalog.json, routing_matrix.md
├── _scripts/                       # Census, ingestion, registration, merge, validation, and mount CLIs
├── _vault/                         # Zero-token staged sources (GitHub repos, Reels, OCR, transcripts)
└── plugins/                        # Mounted globally via ~/.gemini/config/plugins.json
    ├── core-router/                # Always-On Global Router (rules/AGENTS.md) + meta specialists
    └── example-domain-pack/        # Starter pack template (replace or expand with your own domains)
```

### Read Next

- [**`BOOTSTRAP_PROMPT.md`**](./BOOTSTRAP_PROMPT.md) — Copy-paste prompt to compile your Mac's existing skills into domain packs.
- [**`docs/HOW_IT_WORKS.md`**](./docs/HOW_IT_WORKS.md) — Plain-English guide to Agent Cards, `flash_lite`/`flash`/`pro` tiering, Always-On Routing, `-dyn` eviction rescue, and Reel/GitHub ingestion.
- [**`docs/ENGINE_SPEC.md`**](./docs/ENGINE_SPEC.md) — Complete technical specification of Antigravity's dual `20,000`-token budgets, eviction algorithm, `AgentFrontmatter` schema, and `tools:` rules.
- [**`docs/AGENT_CARD_TEMPLATE.md`**](./docs/AGENT_CARD_TEMPLATE.md) — Copy-paste `.md` and `plugin.json` templates plus the 10-point validation checklist.
