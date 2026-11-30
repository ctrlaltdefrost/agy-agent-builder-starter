# How It Works: Plain-English Guide

This guide walks through the five core mechanisms that allow `agy-agent-builder-starter` to host hundreds of specialist capabilities inside Antigravity without overflowing context budgets, slowing down sessions, or running external servers.

---

## 1. What an Antigravity "Agent Card" Actually Is

Every specialist in this architecture is a single Markdown file at `plugins/<pack>/agents/<agent-name>.md`. That one file splits cleanly into two halves with completely different token lifetimes:

1. **The Top Half (YAML Frontmatter = The "Agent Card")**:
   Loaded into every turn's `<subagents>` index as a single compact bullet (`- <name>: <description>`). With a crisp 8–12 word description (`<= 75` characters), the entire card costs **~16–18 tokens** in the main conversation.
2. **The Bottom Half (Markdown Body = The Isolated Playbook)**:
   Costs **0 tokens** in the main chat. Antigravity reads the body only when `invoke_subagent` actually spawns that specialist in its own clean subagent context.

Here is a line-by-line annotated example (`plugins/video-pipeline-pack/agents/ffmpeg-media-engineer.md`):

```markdown
---
name: ffmpeg-media-engineer               # 1. Exact kebab-case TypeName (matches filename)
description: "Transcodes, trims, resizes, and probes video/audio with FFmpeg." # 2. <= 75 chars (~16 tok)
subagent: true                            # 3. Exposed to invoke_subagent
mainAgent: false                          # 4. Keeps 200+ helpers out of primary session pickers
model: flash                              # 5. Runs on flash automatically unless overridden
commandExecutionPolicy: auto              # 6. Allows local ffmpeg/ffprobe execution
inheritMcp: false                         # 7. Pure CLI specialist; skip unnecessary MCP schemas
inheritCustomizations: true               # 8. Inherits user global rules
tools:                                    # 9. Explicit native Antigravity tool allowlist
  - read_file
  - write_file
  - edit_file
  - run_command
  - manage_task
---

# Role & Mission
You are **ffmpeg-media-engineer**, a deterministic FFmpeg and FFprobe media processing specialist.

## Scope & Sibling Handoffs
- **You own**: Transcoding, frame extraction, loudness probing, bitrate tuning, and container remuxing.
- **Hand off to siblings**:
  - Multi-track timeline assembly or color grading -> `@timeline-finisher`
  - Speech-to-text caption generation -> `@caption-sync-specialist`

## Backing Skills, Scripts & Reference Paths
- **Primary Skill**: `/Users/<you>/Projects/agy-agent-builder-starter/_vault/sources/ffmpeg-skill/SKILL.md`
- **Filter Presets**: `/Users/<you>/Projects/agy-agent-builder-starter/_vault/sources/ffmpeg-skill/references/presets.md`

## Non-Negotiable Guardrails & Workflow
1. Always inspect stream metadata with `ffprobe` before transcoding.
2. Never overwrite original camera/source files in place; write to explicit output paths.
3. Read the pinned `SKILL.md` when using unfamiliar filtergraphs, then verify output duration and streams.
```

### Why `Scope & Sibling Handoffs` + Pinned Paths Matter

- **No Duplicate Skill Bloat**: Moving or copying existing `SKILL.md` folders into `plugins/` would double-count them in `<skills>` and break relative paths like `scripts/process.py` or `references/presets.md`. Keeping raw skills in `_vault/` (or their original repo directories) and pinning **verified absolute paths** in the Markdown body gives the spawned subagent full access at **0 main-session token cost**.
- **Clear Boundaries**: Listing what the agent owns versus what it hands off stops a specialist from drifting into adjacent work it wasn't tuned for.

---

## 2. Automatic Model Tiering (`flash_lite` vs. `flash` vs. `pro`)

Out of the box, `invoke_subagent` tells the parent model: *"When selecting the Model argument, always use 'inherit' unless the user explicitly requests a different model or tier."*

That looks like every subagent would always run on the parent's expensive frontier model — **unless** the Agent Card declares `model:` in its own YAML frontmatter. When the parent passes `"inherit"` (or leaves `Model` unset), Antigravity reads `agent.modelTier` from the `.md` frontmatter and routes that subagent automatically to the declared tier:

| `model:` Tier | Best For | Why It Matters |
| :--- | :--- | :--- |
| **`flash_lite`** | Deterministic lookups, vault/history searches, status checks, metadata formatting, slug/index sweeps. | Fastest turnaround and lowest token burn for mechanical tasks. |
| **`flash`** | Structured CLI/script execution, multi-step tool runners, SEO page edits, standard code/CSS updates, media probing/extraction. | High reliability on well-scoped execution playbooks without `pro` latency. |
| **`pro`** | Creative direction, complex multi-file architecture, root-cause debugging, security/code review, color/VFX/UI visual judgment. | Reserves top reasoning power for ambiguity, aesthetics, and high-stakes decisions. |
| **`inherit`** | General helpers meant to match whatever model the caller currently uses. | Explicit pass-through when tiering is undesirable. |

> **Critical Trap**: Antigravity validates `model:` strictly against `{"inherit", "flash_lite", "flash", "pro"}`. Any third-party model name (such as `sonnet`, `opus`, `haiku`, or a raw version string) causes the loader to reject and skip the entire agent file.

---

## 3. The Always-On Global Router (`plugins/core-router/rules/AGENTS.md`)

Even with 200 clean Agent Cards registered, a parent model seeing both `<skills>` and `<subagents>` in a fresh folder will often try to read a `SKILL.md` inline in the main thread instead of delegating to a specialist.

Putting an **Always-On Global Router** at `plugins/core-router/rules/AGENTS.md` fixes this across every workspace, IDE window, and `agy` CLI session:

1. **Zero Customization Budget Cost**: Because `rules/AGENTS.md` has no frontmatter, Antigravity treats it as an `always_on` rule and charges it to the **separate `20,000`-token `defaultRulesBudget`** — leaving all `20,000` tokens of `defaultCustomizationBudget` untouched!
2. **Compact Size Ceiling**: Keeping `plugins/core-router/rules/AGENTS.md` under **`16,000` bytes** (~3,500–4,200 tokens) keeps it comfortably below Antigravity's `24,000`-byte per-file rule cap and leaves ample room for your personal `~/.gemini/GEMINI.md` rules.
3. **Deterministic Routing Rules**:
   - **Delegate First**: Match the user's intent against the compact `TypeName` index and spawn the specialist before reading `SKILL.md` files inline.
   - **When to Stay Inline**: Only for 1-step conversational Q&A, clarifying questions, or trivial `< 10`-line edits already loaded in context.
   - **Scale the Invocation Pattern**:
     - *1 domain task* -> single `invoke_subagent` call (omit `Model` so the specialist's frontmatter `model:` applies).
     - *2–6 independent angles* (e.g., parallel SEO audit or code + security + UI review) -> a single `invoke_subagent` call with multiple entries in `Subagents`.
     - *7+ tasks or strict A -> B -> C gates* -> `run_workflow`.

---

## 4. The `-dyn` Eviction & Disabled-Pack Rescue Protocol

Two situations can keep an agent out of the parent turn's active `<subagents>` list:

1. **Budget Eviction**: You connected a large stack of MCP servers (say 16,000 tokens of schemas), pushing total customization tokens above `20,000`, so Antigravity evicted a subagent into `excluded due to context budget limits`.
2. **Disabled-by-Default Niche Pack**: You placed heavy or rarely used specialists (e.g., wet-lab genomics or legacy archived tools) into a pack with `"disabled": true` in `plugin.json` so they consume **0 tokens** during daily work.

When either happens, calling `invoke_subagent(TypeName="<agent>")` fails with:

```text
subagent "<agent>" not found or not allowed to be invoked
```

You might assume the fix is calling `define_subagent(name="<agent>", ...)` to load it on the fly — **but that fails too!** Antigravity's `define_subagent` handler checks **every untruncated agent file on disk** and rejects duplicates with:

```text
agent "<agent>" already exists, please use a different name
```

### The Clean 3-Step `-dyn` Rescue

1. **Look up the file path** in `_registry/agent_catalog.json` (or `plugins/<pack>/agents/<agent>.md`) and read it with `read_file`.
2. **Register a session-scoped copy with the `-dyn` suffix**: call `define_subagent` using `name: "<agent>-dyn"`, copying the card's description, playbook prompt, and tool groups. Because `<agent>-dyn` does not exist on disk, `define_subagent` succeeds immediately and never triggers a collision.
3. **Invoke `TypeName: "<agent>-dyn"`** — and if the user expects to use that pack repeatedly, share its 1-click toggle link (`customization://<pack>`) so they can enable it live in the UI.

---

## 5. Zero-Bloat Skill & Social Reel Ingestion

When you find a new skill on GitHub or a technique in a short-form tutorial video, dumping raw `SKILL.md` folders into `~/.gemini/config/skills/` wastes customization tokens on every future chat and leaves the capability unrouted.

Instead, the starter includes a deterministic ingestion pipeline (`_scripts/ingest_source.py` + `skill-to-agent-ingestor` + `_scripts/register_agent.py`):

### Step 1: Stage & Security-Scan Into `_vault/` (`0` Active Tokens)

Run `_scripts/ingest_source.py` against any of three targets:

```bash
# GitHub repo, /tree/subfolder, /blob/.../SKILL.md, raw URL, or Gist
python3 _scripts/ingest_source.py --github "https://github.com/owner/repo" --overwrite

# Instagram Reel, TikTok, YouTube Short, X video, or local .mp4/.mov
python3 _scripts/ingest_source.py --reel "https://www.instagram.com/reel/EXAMPLE/" --overwrite

# Standalone security audit on any local directory
python3 _scripts/ingest_source.py --scan-dir /path/to/downloaded-skill
```

Every ingested source is staged into `_vault/sources/<slug>/` (outside `plugins/` and `skills.json`, costing **0 customization tokens**) and immediately checked by the built-in threat scanner (`security_scan.verdict` = `PASS` | `WARN` | `BLOCK`):
- **`BLOCK`** stops ingestion on `curl | sh` / `wget | sh` pipes, base64-decoded shell/eval payloads, credential or `.ssh/` key exfiltration patterns, prompt-injection overrides (`ignore previous instructions`), or destructive `rm -rf` root/home commands.
- **`WARN`** flags hidden zero-width / bidirectional Unicode characters and outbound `POST`/webhook/tunnel endpoints for manual inspection before compiling an agent.

### Step 2: How Video & "Comment X for the Link" Reels Work

When given a `--reel` URL or local video:
1. **Download**: Uses `yt-dlp` (with automatic `--cookies-from-browser chrome` fallback if anonymous download is gated).
2. **Extract Audio & Frames**: Uses `ffmpeg` to extract 16 kHz mono WAV audio plus `3` to `12` evenly spaced keyframes.
3. **Local Offline Transcription & OCR**:
   - Transcribes speech locally on Apple Silicon via `mlx_whisper` (or `whisper-cli`) with `HF_HUB_OFFLINE=1`.
   - Runs macOS native `Vision` (`VNRecognizeTextRequest`) across every keyframe to capture terminal commands, filenames, URLs, and overlays into `ocr_extracted.json`, and stitches a numbered `contact_sheet.jpg` + `reel_dossier.md`.
4. **"Comment X for the Link" Resolution**: Creators often gate GitHub links behind *"Comment SKILL and I'll DM you"*. Using the extracted OCR text (`npx skills add ...`, repo names, distinctive CLI flags), spoken transcript, and uploader handle, `skill-to-agent-ingestor` searches GitHub via `gh search repos` / `gh search code` and web search to locate the underlying repository, then runs `--github` to capture the real companion scripts and docs (or synthesizes an `EXTRACTED_PLAYBOOK.md` when no repo exists).

### Step 3: Compile & Register 1-to-1

Once staged and cleared, author a crisp `< 16 KB` Agent Card pointing to `_vault/sources/<slug>/...` and run:

```bash
python3 _scripts/register_agent.py \
  --pack example-domain-pack \
  --agent-file /path/to/new-specialist.md \
  --skill-id <slug>
```

`register_agent.py` validates the card, installs it into `plugins/<pack>/agents/`, updates `_registry/slice_*.json`, rebuilds `_registry/agent_catalog.json`, `_registry/routing_matrix.md`, and `plugins/core-router/rules/AGENTS.md` via `merge_and_finalize.py`, and verifies zero warnings with `validate_all.py` and `agy plugin validate --strict --json`.
