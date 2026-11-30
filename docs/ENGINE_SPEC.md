# Antigravity Custom-Agent Engine Specification

> **Verification Basis**: Antigravity v1.5.9+ / App v2.30+ engine analysis (`jetski/cortex`), Language Server `GetAllPlugins` inspection, `agy plugin validate --strict --json`, and live `run_workflow` / `invoke_subagent` / `define_subagent` execution tests.

Every Agent Card, plugin manifest, and mount command in `agy-agent-builder-starter` is designed around the six hard engine invariants documented below.

---

## 1. The 6 Critical Antigravity Engine Invariants

1. **Two Separate `20,000`-Token Budgets Exist (`computeTruncatedCustomizations`)**:
   - **`defaultRulesBudget = 20,000` tokens**: Dedicated exclusively to `always_on` and global rules (`~/.gemini/AGENTS.md`, `~/.gemini/GEMINI.md`, `plugins/*/rules/AGENTS.md`). Rules **never** compete with skills, subagents, or MCP tools. Over-budget rules are gracefully demoted to `- <path>: <description>` pointers rather than dropped; individual rule files and `SKILL.md` bodies truncate at **`24,000` bytes (`24 KB`)**.
   - **`defaultCustomizationBudget = 20,000` tokens**: **Shared** across all connected **MCP server tool schemas + enabled Skills + Workflows + Subagents**.

2. **Largest-First Token Eviction (`sortTruncatableItems.func1`)**:
   - Whenever `[MCP tools + Skills + Workflows + Subagents]` exceeds `20,000` tokens, Antigravity sorts every individual leaf item **descending by token count (`item[i].Tokens > item[j].Tokens`)** and evicts the **largest** items first until the sum drops below `20,000` tokens.
   - That is why a single `browser` subagent (~4.5 KB / ~1,150 tokens) or a verbose `<example>` agent description (~300 tokens) gets evicted first during heavy MCP sessions, while concise **8–12 word (`<= 75` chars, ~16–18 tokens)** Agent Cards sit at the **very bottom** of the sort order — 60× smaller than `browser` and smaller than almost every MCP tool schema.

3. **Evicted or Disabled Plugin Subagents Cannot Be Invoked Directly (`findAgentByName`)**:
   - During `DiscoverTurn`, `(*Manager).GetCustomizations` executes `filterCustomizations`, which **strips evicted items directly out of `CustomizationSet.Subagents` (`AllowedSubagents`)**.
   - Calling `invoke_subagent(TypeName="<name>")` when `<name>` was evicted (or lives in a disabled pack) fails with:
     `subagent "<name>" not found or not allowed to be invoked`
   - Simultaneously, `DefineSubagentSubHandler.Handle` checks `(*Manager).GetAgentScriptItems` — the **untruncated** list of all agent files on disk — and rejects identical names with:
     `agent "<name>" already exists, please use a different name`
   - **Solution**: Keep total customization tokens safely below `20,000` via compact descriptions and modular toggleable packs, and use the **`<name>-dyn` rescue pattern** (`read_file` -> `define_subagent(name="<name>-dyn", ...)` -> `invoke_subagent(TypeName="<name>-dyn")`) whenever an agent is disabled or evicted.

4. **Frontmatter `model:` Tiering Accepts Only 4 Values (`ParseModelTier`)**:
   - `invoke_subagent` instructs the parent model to use `Model: "inherit"` unless overridden. When `Model` is `"inherit"` or omitted, Antigravity reads `model:` from the agent's YAML frontmatter (`agent.modelTier`) and runs that subagent on its declared tier automatically.
   - **ONLY four values are valid**: `"inherit"`, `"flash_lite"`, `"flash"`, and `"pro"`.
   - Any external model string (e.g., `"sonnet"`, `"opus"`, `"haiku"`, `"gpt-4o"`) triggers a fatal loader error (`Invalid model tier ... The loader skips this agent`) and drops the agent completely.

5. **Always Declare `subagent: true`, `mainAgent: false`, and Native `tools:`**:
   - `mainAgent` defaults to **`true`** when omitted, flooding `agy agents` and the primary UI agent switcher with hundreds of helper subagents. Always set `mainAgent: false` on specialist subagents.
   - Omitting `tools:` (without `excludeDefaultComponents: true`) restricts the subagent to `[send_message, view_file, search_web, schedule, generate_image]` — stripping `read_file`, `write_file`, `edit_file`, and `run_command`.
   - Listing unmapped Claude Code/Cursor tool names (`Read`, `Bash`, `Grep`, etc.) can cause subagent processes to hang; listing MCP wrapper tools in `tools:` crashes runtime startup (see Section 3).

6. **Never Symlink Into `~/.gemini/config/plugins/` — Mount via `plugins.json`**:
   - Since `agy` v1.5.3, `agy plugin` CLI commands reject symlinks inside `~/.gemini/config/plugins/` (`refuse to write outside the plugins folder or through symbolic links`).
   - Mounting `<repo>/plugins` in `~/.gemini/config/plugins.json` (`computeUserPluginDirs`) scans immediate child pack folders cleanly with live next-turn reloads and 1-click UI pack toggles (`customization://<pack>`) backed by `~/.gemini/config/config.json`.

---

## 2. Runtime Discovery & Eviction Flowchart

```mermaid
flowchart TD
    A["DiscoverTurn (WithTruncation + withMcpToolsResolver)"] --> B["Manager.GetCustomizations (Skills, Workflows, Agents, Rules, Plugins, MCP)"]
    B --> C["computeTruncatedCustomizations (20k Customization Budget + 20k Rules Budget)"]
    C --> D["sortTruncatableItems (Sorts items DESCENDING by token count — largest evicted first)"]
    D --> E["filterCustomizations (Strips evicted items from CustomizationSet.Subagents)"]
    E --> F["InvokeSubagentHandler.findAgentByName (Reads post-filter AllowedSubagents)"]
    F -->|"In AllowedSubagents"| G["Load full agent .md body & spawn on YAML model tier"]
    F -->|"Evicted or Pack Disabled"| H["Check GetDefinedAgentByName (session artifactDir/.agents/agents/)"]
    H -->|"Not session-defined"| I["Fails: subagent not found or not allowed to be invoked"]
    H -->|"Defined via define_subagent as name-dyn"| G
```

---

## 3. Complete `agents/<name>.md` Frontmatter Schema (`customizations.AgentFrontmatter`)

### 3.1 Supported Discovery Paths

Antigravity scans agent definitions **one level deep** inside `agents/` directories (nested paths like `agents/group/worker.md` are ignored; `README.md` inside `agents/` is ignored; `agent.json` is rejected on external builds):

| Scope | Accepted File Paths | Behavior |
| :--- | :--- | :--- |
| **Plugin Bundle (Recommended)** | `<plugin_root>/agents/<name>.md` or `<plugin_root>/agents/<name>/agent.md` | Modular domain packs toggleable via `customization://<pack>`. |
| **Global Personal** | `~/.gemini/config/agents/<name>.md` or `~/.gemini/config/agents/<name>/agent.md` | Always loaded globally unless excluded. |
| **Workspace** | `<workspace>/.agents/agents/<name>.md` or `<workspace>/.agents/agents/<name>/agent.md` | Project-local scope only. |
| **Session-Dynamic (`define_subagent`)** | `<artifactDir>/.agents/agents/<name>/agent.md` | Written dynamically for the active conversation only (`-dyn` rescue target). |

### 3.2 YAML Frontmatter Fields

| YAML Key | Type | Required | Default | Engine Behavior & Constraints |
| :--- | :--- | :--- | :--- | :--- |
| `name` | `string` | **Yes** | — | Unique `kebab-case` slug (`1–64` bytes max). Must match `<name>.md`. Cannot be `.` / `..`, cannot contain `/` or `\`, and cannot match reserved names (`self`, `browser`, `research`, `computer`, `image_generator`, `deepagent`, `deepcoder`, `deepinvestigator`, `teamwork`, `review-agent`, `all`, `coordinator`). Duplicate names across active packs collide or drop silently. |
| `description` | `string` | **Yes** | — | Injected as `- <name>: <description>` against `defaultCustomizationBudget`. **Strict Starter Standard**: Single-line quoted string, **8–12 words, `<= 75` characters**, zero `<example>` tags (~16–18 tokens). |
| `subagent` | `boolean` | Recommended | `true` | Enables background invocation via `invoke_subagent`. Set `subagent: true` explicitly. |
| `mainAgent` | `boolean` | Recommended | `true` | Exposes the agent in `agy agents`, `agy --agent`, and the App switcher. **Always set `mainAgent: false`** on specialist helpers. |
| `model` | `string` | Recommended | `"inherit"` | Validated by `ParseModelTier`. **ONLY `"inherit"`, `"flash_lite"`, `"flash"`, or `"pro"`**. Invalid strings skip the entire file. |
| `tools` | `string[]` | **Yes** (practical) | Minimal read-only | Native Antigravity component tool identifiers (`send_message` is always auto-added). **Never** list `call_mcp_tool`, `list_resources`, or `read_resource` here (runtime crash — use `inheritMcp: true`). |
| `commandExecutionPolicy` | `string` | No | `"sandbox"` | Validated by `ParseCommandExecutionPolicy`. **ONLY `"off"`, `"auto"`, `"eager"`, or `"sandbox"`**. Child subagents remain bounded by parent session permissions. |
| `inheritMcp` | `boolean` | No | `true` | When `true`, inherits active MCP servers and injects `call_mcp_tool`, `list_resources`, and `read_resource` dynamically at runtime. Set `false` on pure code/text helpers to keep their child context clean. |
| `mcpServers` | `map \| array` | No | — | Optional agent-scoped MCP server definitions. Omit when inheriting global/plugin MCPs via `inheritMcp: true`. |
| `inheritCustomizations` | `boolean` | No | `true` | Controls inheritance of ambient user skills, rules, plugins, and hooks. **Mutually exclusive with `inheritScopes`**. |
| `inheritScopes` | `string` | No | — | Validated by `parseInheritScopesMode`: **ONLY `"all"`, `"none"`, or `"repo_and_org"`**. Cannot be set alongside `inheritCustomizations`. Use `"none"` only when the specialist must stay isolated from ambient rules. |
| `skills` | `string[]` | **Avoid in plugins** | `[]` | **Validator Trap**: Inside `plugins/<pack>/`, `agy plugin validate` checks that `skills:` relative paths exist inside that same plugin directory (`doesn't exist in the plugin`). Omit `skills:` and pin absolute `/Users/<you>/...` paths in the Markdown body instead. |
| `preloadSkills` | `string[]` | No | `[]` | Skill identifiers/paths pre-injected on startup. Prefer embedding distilled essentials in the `.md` body (`<= 16 KB`). |
| `agents` | `string[]` | No | `[]` | Optional dependent subagent paths for orchestrators. |
| `plugins` | `string[]` | No | `[]` | Optional dependent plugin paths. |
| `rules` | `string[]` | No | `[]` | Optional agent-scoped rule file paths. |
| `hooks` | `string[]` | No | `[]` | Optional agent-scoped hook file paths. |
| `excludeDefaultComponents` | `boolean` | No | `false` | Opts out of default system prompt sections (`mcp_servers`, `skills`, `artifacts`) and default tools. Keep `false` for normal specialists. |
| `disabled` | `boolean` | No | `false` | Skips loading the agent without deleting the `.md` file. |
| `hidden` | `boolean` | No | `false` | Hides the agent from interactive pickers while keeping it registered. |

---

## 4. Valid Antigravity `tools:` Allowlist Profiles & Crash Traps

> [!CAUTION]
> **1. Never list Claude Code / Cursor tool names** (`Read`, `Write`, `Edit`, `MultiEdit`, `Bash`, `Glob`, `Grep`, `WebSearch`, `WebFetch`, `Task`, `NotebookEdit`). Unmapped tool names can hang subagents at execution time.
>
> **2. Never list `call_mcp_tool`, `list_resources`, or `read_resource` inside `tools:`!** Static `agy plugin validate --strict` passes them, **but the runtime subagent executor crashes** with:
> `failed to resolve components: unknown component: tool "call_mcp_tool" not found in registry`
> Always remove those three names from `tools:` and set `inheritMcp: true` in frontmatter instead.

### Verified Native Antigravity Tool Identifiers

Modern baseline tools: `read_file`, `write_file`, `edit_file`, `run_command`, `manage_task`, `search_web`, `generate_image`, `schedule`, `ask_question`, `send_message`, `invoke_subagent`, `define_subagent`, `run_workflow`, `update_focus`, `update_steps`, `search_marketplace`, `list_plugin_accounts`.

*(Legacy opt-in identifiers `view_file`, `grep_search`, `find_by_name`, `list_dir`, `replace_file_content`, `multi_replace_file_content`, and `read_url_content` remain valid when listed explicitly, though `read_file` + `run_command` are preferred for modern agents.)*

### Standard Tool Profiles (Profiles A–E)

| Profile | Use Case | Frontmatter Snippet |
| :--- | :--- | :--- |
| **Profile A — Read-Only Auditor / Researcher** | Static audits, code/cut/SEO reviews, vault queries | `tools: [read_file, run_command, manage_task, search_web]` *(or drop `run_command`/`manage_task` for zero shell access: `[read_file, search_web, grep_search, find_by_name, list_dir]`)* |
| **Profile B — Standard Code, Config & CLI** | Edits source files and runs Python/Node/Bash scripts | `tools: [read_file, write_file, edit_file, run_command, manage_task, search_web]` |
| **Profile C — MCP + Full-Stack Domain Specialist** | Specialists needing Resolve, Blender, Chrome DevTools, Mail, or external MCP servers | `inheritMcp: true` + `tools: [read_file, write_file, edit_file, run_command, manage_task, search_web]` |
| **Profile D — Visual / Asset Producer** | Generates raster imagery alongside file and CLI tools | `tools: [read_file, write_file, edit_file, run_command, manage_task, search_web, generate_image]` |
| **Profile E — Domain Lead / Multi-Agent Orchestrator** | Spawns child subagents or staged workflows plus MCP tools | `inheritMcp: true` + `tools: [read_file, write_file, edit_file, run_command, manage_task, search_web, invoke_subagent, define_subagent, run_workflow]` |

### Common Third-Party Plugin Pitfalls Caught by Validation

When auditing existing skills or migrated plugins on a machine, `validate_all.py` and `agy plugin validate --strict` routinely surface these four issues:
1. **Foreign `model:` tiers** (`sonnet`, `opus`, `haiku`) -> agent silently skipped at load time.
2. **Oversized `SKILL.md` files (`> 24,000` bytes)** -> instructions past 24 KB silently truncated when read into context.
3. **Verbose `<example>` descriptions (`~300` tokens) + missing `mainAgent: false` / `tools:`** -> triggers largest-first eviction and leaves the agent without `read_file`/`run_command`.
4. **`AGENTS.md` or `GEMINI.md` placed at plugin root** -> silently ignored unless moved to `<plugin>/rules/AGENTS.md`.

---

## 5. Token Budget Engineering Math

Estimating `~3.8` UTF-8 bytes per token on `- <name>: <description>\n`:

| Customization Category | Unstructured Sprawl (`> 20,000` tok — Evictions!) | Modular Starter Architecture (`< 20,000` tok — Zero Evictions) | Why It Scales |
| :--- | :--- | :--- | :--- |
| **Connected MCP Tool Schemas** | ~9,500–11,000 tokens | ~6,500–9,000 tokens | Deduplicate overlapping MCP servers and turn off unused niche MCP servers. |
| **Active Skills (`<skills>`)** | ~8,000–12,000 tokens (200+ raw `SKILL.md` entries) | ~2,000–4,500 tokens (or fewer as raw skills move to `_vault/`) | Newly ingested repos/Reels live in `_vault/sources/<slug>/` (`0` `<skills>` tokens); existing skill plugins already wrapped by Agent Cards can be disabled cleanly. |
| **Built-in `browser` + `research`** | ~1,200 tokens | ~1,200 tokens | Protected from eviction because every custom agent is ~65× smaller. |
| **250–400 Specialist Agent Cards** | ~1,500–3,000 tokens (just 10–15 verbose `<example>` agents) | **~4,000–4,800 tokens** for 250–300 active specialists (`~16 tok` each), plus 50–100 niche specialists in `"disabled": true` packs (`0` active tok) | `55–75` byte Agent Cards total ~16–18 tokens each; disabling rare packs (`"disabled": true`) drops their active footprint to zero until toggled on. |
| **Always-On Global Router (`rules/AGENTS.md`)** | N/A | **`0` customization tokens** | Charged to the **separate `20,000`-token `defaultRulesBudget`** (~3,500–4,200 tokens used, leaving ~80% rule headroom). |
| **Total `defaultCustomizationBudget` Load** | **~21,000–27,000+ tokens** *(Overflow!)* | **~13,700–19,500 tokens** *(Zero Evictions!)* | Full `2–16 KB` playbooks stay on disk until `invoke_subagent` runs. |

---

## 6. Global Mounting (`plugins.json`) & `0600` Config Safety

### 6.1 Non-Symlink `~/.gemini/config/plugins.json`

`_scripts/mount_agent_library.py` writes a single entry pointing directly to your repository's `plugins/` folder (replacing any stale path and never creating symlinks inside `~/.gemini/config/plugins/`):

```json
{
  "entries": [
    {
      "path": "/Users/<you>/Projects/agy-agent-builder-starter/plugins"
    }
  ]
}
```

You can also pass `--exclude-pack <pack-name>` to omit specific packs at the manifest level, or set `"disabled": true` inside any pack's `plugin.json` so it starts disabled until enabled via `customization://<pack>`.

### 6.2 Safe `config.json` Permissions (`0600`) & 1-Second Rollback

- `~/.gemini/config/config.json` stores plugin enablement toggles (`plugins.<pack-dir>.enabled`) alongside user settings and sidecar state.
- `mount_agent_library.py --apply` always:
  1. Runs `validate_all.py --full-census` first and aborts if anything fails.
  2. Saves timestamped `0600` backups of both `plugins.json` and `config.json` (plus `backup_meta.json`) into `_backups/<timestamp>/` (`0700` directory).
  3. Writes updates atomically via a temporary file (`O_CREAT | O_TRUNC` at mode `0600`, `fsync`, `os.chmod`, `os.replace`) so existing permissions, sidecars, and unrelated keys are never corrupted.
  4. Supports instant byte-for-byte rollback via `python3 _scripts/mount_agent_library.py --restore`.
