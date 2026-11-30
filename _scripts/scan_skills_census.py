#!/usr/bin/env python3
"""
Read-Only Machine Skills & Custom Agents Census Scanner (`_scripts/scan_skills_census.py`).

Scans the current user's Antigravity configuration directories read-only for `SKILL.md`
files and `.md` custom agent definitions across:
  - $HOME/.gemini/config/skills
  - $HOME/.gemini/config/plugins
  - $HOME/.gemini/config/agents
  - $HOME/.gemini/antigravity/skills
  - $HOME/.gemini/antigravity/builtin/skills

Outputs `_inventory/skills_and_agents_census.json` and `_inventory/skills_and_agents_census.md`
(with byte sizes and estimated token counts), or prints a preview in `--dry-run` mode.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
INVENTORY_DIR = ROOT / "_inventory"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache"}

VALID_MODELS = {"flash_lite", "flash", "pro", "inherit"}
CLAUDE_TOOL_NAMES = {"Read", "Write", "Edit", "MultiEdit", "Bash", "Grep", "Glob", "WebFetch", "WebSearch"}
FORBIDDEN_MCP_TOOLS = {"call_mcp_tool", "list_resources", "read_resource"}


def estimate_tokens(byte_count: int) -> int:
    return math.ceil(byte_count / 3.8)


def estimate_text_tokens(text: str) -> int:
    return estimate_tokens(len(text.encode("utf-8")))


def parse_frontmatter(md_text: str) -> dict[str, Any]:
    """Permissive read-only YAML frontmatter extractor for census diagnostics."""
    if not md_text.startswith("---\n"):
        return {}
    end_idx = md_text.find("\n---\n", 4)
    if end_idx == -1:
        return {}
    fm: dict[str, Any] = {}
    lines = md_text[4:end_idx].splitlines()
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or ":" not in raw_line or raw_line.startswith((" ", "\t", "-")):
            i += 1
            continue
        key, val = raw_line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val in (">", ">-", "|", "|-"):
            block_lines: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block_lines.append(lines[i].strip())
                i += 1
            joiner = " " if val.startswith(">") else "\n"
            fm[key] = joiner.join(ln for ln in block_lines if ln).strip()
            continue
        if val == "":
            items: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or lines[i].startswith("-")):
                item_line = lines[i].strip()
                if item_line.startswith("- "):
                    items.append(item_line[2:].strip().strip("\"'"))
                i += 1
            fm[key] = items
            continue
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            fm[key] = [x.strip().strip("\"'") for x in inner.split(",") if x.strip()] if inner else []
        elif val in ("true", "false"):
            fm[key] = val == "true"
        elif (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            fm[key] = val[1:-1]
        else:
            fm[key] = val
        i += 1
    return fm


def get_scan_roots() -> list[tuple[str, Path, int]]:
    home = Path.home()
    return [
        ("user_skills", home / ".gemini" / "config" / "skills", 1),
        ("agy_plugin", home / ".gemini" / "config" / "plugins", 2),
        ("user_agents", home / ".gemini" / "config" / "agents", 3),
        ("legacy_agy_skills", home / ".gemini" / "antigravity" / "skills", 4),
        ("builtin_skills", home / ".gemini" / "antigravity" / "builtin" / "skills", 5),
    ]


def extract_plugin_name(path: Path, plugins_root: Path) -> str | None:
    try:
        rel = path.relative_to(plugins_root)
        return rel.parts[0] if rel.parts else None
    except ValueError:
        return None


def inspect_companions(skill_dir: Path) -> dict[str, Any]:
    subdirs: dict[str, int] = {}
    for sub in ("scripts", "references", "resources", "assets", "examples", "agents"):
        p = skill_dir / sub
        if p.is_dir():
            count = sum(1 for item in p.rglob("*") if item.is_file())
            if count:
                subdirs[sub] = count
    return {
        "has_scripts": "scripts" in subdirs,
        "has_references": "references" in subdirs,
        "has_resources": "resources" in subdirs or "assets" in subdirs,
        "file_counts": subdirs,
    }


def lint_agent_record(path: Path, text: str, fm: dict[str, Any], is_plugin_agent: bool) -> list[str]:
    issues: list[str] = []
    if fm.get("subagent") is not True:
        issues.append("missing_subagent_true")
    if fm.get("mainAgent") is not False:
        issues.append("missing_main_agent_false")
    model = fm.get("model")
    if model is not None and model not in VALID_MODELS:
        issues.append(f"invalid_model:{model}")
    tools = fm.get("tools")
    if not isinstance(tools, list) or not tools:
        issues.append("missing_or_empty_tools")
    else:
        if any(t in CLAUDE_TOOL_NAMES for t in tools):
            issues.append("claude_code_tool_names")
        if any(t in FORBIDDEN_MCP_TOOLS for t in tools):
            issues.append("forbidden_mcp_tool_in_frontmatter")
    desc = str(fm.get("description") or "")
    if not desc:
        issues.append("missing_description")
    else:
        if len(desc) > 75:
            issues.append(f"description_over_75_chars:{len(desc)}")
        if "<example>" in desc.lower():
            issues.append("example_tag_in_description")
    if is_plugin_agent and "skills" in fm:
        issues.append("frontmatter_skills_in_plugin_agent")
    if "~/" in text:
        issues.append("unexpanded_tilde_path")
    return issues


def read_safe_mcp_names() -> dict[str, list[str]]:
    """Reads ONLY MCP server names (never credentials/env/headers) from config files if present."""
    home = Path.home()
    out: dict[str, list[str]] = {}
    candidates = [
        ("~/.gemini/config/mcp_config.json", home / ".gemini" / "config" / "mcp_config.json"),
        ("~/.gemini/antigravity/mcp_config.json", home / ".gemini" / "antigravity" / "mcp_config.json"),
    ]
    plugins_dir = home / ".gemini" / "config" / "plugins"
    if plugins_dir.is_dir():
        for pdir in sorted(plugins_dir.iterdir()):
            if not pdir.is_dir():
                continue
            for fn in (".mcp.json", "mcp_config.json"):
                fp = pdir / fn
                if fp.is_file():
                    candidates.append((f"plugin:{pdir.name}", fp))

    for label, path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            servers = data.get("mcpServers") if isinstance(data, dict) else None
            if isinstance(servers, dict) and servers:
                out[label] = sorted(str(k) for k in servers.keys())
        except Exception:
            continue
    return out


def scan_machine() -> dict[str, Any]:
    home = Path.home()
    roots = get_scan_roots()
    plugins_root = home / ".gemini" / "config" / "plugins"

    raw_skills: list[dict[str, Any]] = []
    raw_agents: list[dict[str, Any]] = []
    misplaced_plugin_agents_md: list[str] = []
    discovered_plugins: set[str] = set()

    if plugins_root.is_dir():
        for pdir in sorted(plugins_root.iterdir()):
            if pdir.is_dir():
                discovered_plugins.add(pdir.name)
                misplaced = pdir / "AGENTS.md"
                if misplaced.is_file():
                    misplaced_plugin_agents_md.append(str(misplaced))

    for source_tier, root_path, priority in roots:
        if not root_path.exists():
            continue
        for cur_root, dirs, files in os.walk(root_path, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            cur_path = Path(cur_root)

            for fname in sorted(files):
                fpath = cur_path / fname
                if fname == "SKILL.md":
                    text = fpath.read_text(encoding="utf-8", errors="replace")
                    byte_size = fpath.stat().st_size
                    fm = parse_frontmatter(text)
                    sid = fpath.parent.name
                    desc = str(fm.get("description") or "").replace("\n", " ").strip()
                    plugin_name = extract_plugin_name(fpath, plugins_root) if source_tier == "agy_plugin" else None
                    summary_line = f"- {sid}: {desc}\n" if desc else f"- {sid}\n"
                    raw_skills.append(
                        {
                            "id": sid,
                            "frontmatter_name": str(fm.get("name") or sid),
                            "description": desc,
                            "source": source_tier,
                            "priority": priority,
                            "plugin_name": plugin_name,
                            "path": str(fpath),
                            "bytes": byte_size,
                            "estimated_tokens": estimate_tokens(byte_size),
                            "summary_tokens": estimate_text_tokens(summary_line),
                            "exceeds_24kb_cap": byte_size > 24000,
                            "companions": inspect_companions(fpath.parent),
                        }
                    )
                elif fname.endswith(".md") and fname.lower() != "readme.md":
                    is_user_agent = source_tier == "user_agents" and cur_path == root_path
                    is_plugin_agent = source_tier == "agy_plugin" and cur_path.name == "agents"
                    if not (is_user_agent or is_plugin_agent):
                        continue
                    text = fpath.read_text(encoding="utf-8", errors="replace")
                    byte_size = fpath.stat().st_size
                    fm = parse_frontmatter(text)
                    aname = str(fm.get("name") or fpath.stem)
                    desc = str(fm.get("description") or "").replace("\n", " ").strip()
                    plugin_name = extract_plugin_name(fpath, plugins_root) if is_plugin_agent else None
                    card_line = f"- {aname}: {desc}\n" if desc else f"- {aname}\n"
                    raw_agents.append(
                        {
                            "id": aname,
                            "name": aname,
                            "source": source_tier,
                            "plugin_name": plugin_name,
                            "path": str(fpath),
                            "model": fm.get("model"),
                            "subagent": fm.get("subagent"),
                            "mainAgent": fm.get("mainAgent"),
                            "description": desc,
                            "bytes": byte_size,
                            "estimated_tokens": estimate_tokens(byte_size),
                            "prompt_card_tokens": estimate_text_tokens(card_line),
                            "lint_issues": lint_agent_record(fpath, text, fm, is_plugin_agent),
                        }
                    )

    # Deduplicate skills by id keeping highest Antigravity loading priority
    skills_by_id: dict[str, dict[str, Any]] = {}
    all_paths_by_id: dict[str, list[str]] = {}
    for rec in sorted(raw_skills, key=lambda r: (r["priority"], r["path"])):
        sid = rec["id"]
        all_paths_by_id.setdefault(sid, []).append(rec["path"])
        if sid not in skills_by_id:
            skills_by_id[sid] = dict(rec)

    dedup_skills: list[dict[str, Any]] = []
    for sid in sorted(skills_by_id):
        item = skills_by_id[sid]
        paths = all_paths_by_id[sid]
        item["duplicate_count"] = len(paths)
        item["all_paths"] = paths
        item.pop("priority", None)
        dedup_skills.append(item)

    dedup_agents = sorted(raw_agents, key=lambda a: (a["source"], a.get("plugin_name") or "", a["id"], a["path"]))

    by_source: dict[str, dict[str, int]] = {}
    for s in raw_skills:
        bucket = by_source.setdefault(s["source"], {"raw_skill_files": 0, "skill_bytes": 0, "skill_tokens_est": 0, "agent_files": 0, "agent_bytes": 0, "agent_tokens_est": 0})
        bucket["raw_skill_files"] += 1
        bucket["skill_bytes"] += s["bytes"]
        bucket["skill_tokens_est"] += s["estimated_tokens"]
    for a in raw_agents:
        bucket = by_source.setdefault(a["source"], {"raw_skill_files": 0, "skill_bytes": 0, "skill_tokens_est": 0, "agent_files": 0, "agent_bytes": 0, "agent_tokens_est": 0})
        bucket["agent_files"] += 1
        bucket["agent_bytes"] += a["bytes"]
        bucket["agent_tokens_est"] += a["estimated_tokens"]

    skills_over_24kb = [s["path"] for s in dedup_skills if s["exceeds_24kb_cap"]]
    agents_with_lint_issues = [
        {"name": a["name"], "path": a["path"], "issues": a["lint_issues"]}
        for a in dedup_agents
        if a["lint_issues"]
    ]
    mcp_servers = read_safe_mcp_names()

    total_skill_bytes = sum(s["bytes"] for s in dedup_skills)
    total_agent_bytes = sum(a["bytes"] for a in dedup_agents)
    est_active_skill_prompt_tokens = sum(
        s["summary_tokens"] for s in dedup_skills if s["source"] in ("user_skills", "agy_plugin", "builtin_skills")
    )
    est_active_agent_prompt_tokens = sum(a["prompt_card_tokens"] for a in dedup_agents)

    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "roots_scanned": [
            {"source": tier, "path": str(p), "exists": p.exists()}
            for tier, p, _ in roots
        ],
        "summary": {
            "raw_skill_files_found": len(raw_skills),
            "unique_skills_found": len(dedup_skills),
            "unique_skills_total_bytes": total_skill_bytes,
            "unique_skills_total_body_tokens_est": estimate_tokens(total_skill_bytes),
            "est_active_skill_prompt_tokens": est_active_skill_prompt_tokens,
            "custom_agents_found": len(dedup_agents),
            "custom_agents_total_bytes": total_agent_bytes,
            "custom_agents_total_body_tokens_est": estimate_tokens(total_agent_bytes),
            "est_active_agent_prompt_tokens": est_active_agent_prompt_tokens,
            "plugins_discovered_count": len(discovered_plugins),
            "plugins_discovered": sorted(discovered_plugins),
            "skills_over_24kb_cap": skills_over_24kb,
            "agents_with_lint_issues_count": len(agents_with_lint_issues),
            "misplaced_plugin_agents_md": misplaced_plugin_agents_md,
            "mcp_servers_by_source": mcp_servers,
            "by_source": by_source,
        },
        "risk_findings": {
            "skills_over_24kb_cap": skills_over_24kb,
            "agents_with_lint_issues": agents_with_lint_issues,
            "misplaced_plugin_agents_md": misplaced_plugin_agents_md,
        },
        "skills": dedup_skills,
        "agents": dedup_agents,
    }


def render_markdown_report(census: dict[str, Any]) -> str:
    s = census["summary"]
    lines = [
        "# Machine Skills & Custom Agents Census",
        "",
        f"- **Generated At**: `{census['generated_at']}`",
        f"- **Unique Skills Found**: `{s['unique_skills_found']}` (`{s['raw_skill_files_found']}` raw `SKILL.md` files, `{s['unique_skills_total_bytes']:,}` bytes / ~`{s['unique_skills_total_body_tokens_est']:,}` body tokens)",
        f"- **Estimated Active Skill Summary Footprint**: ~`{s['est_active_skill_prompt_tokens']:,}` tokens (against `20,000` `defaultCustomizationBudget`)",
        f"- **Custom Agents Found**: `{s['custom_agents_found']}` (`{s['custom_agents_total_bytes']:,}` bytes / ~`{s['custom_agents_total_body_tokens_est']:,}` body tokens, ~`{s['est_active_agent_prompt_tokens']:,}` prompt-card tokens)",
        f"- **Installed Plugins Discovered**: `{s['plugins_discovered_count']}`",
        "",
        "## Scanned Roots",
        "",
        "| Source Tier | Path | Exists |",
        "| :--- | :--- | :---: |",
    ]
    for r in census["roots_scanned"]:
        lines.append(f"| `{r['source']}` | `{r['path']}` | {'yes' if r['exists'] else 'no'} |")

    lines.extend(
        [
            "",
            "## Breakdown by Source Tier",
            "",
            "| Source Tier | Raw Skills | Skill Bytes | Skill Est. Tokens | Agent Files | Agent Bytes | Agent Est. Tokens |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for tier, stats in sorted(s["by_source"].items()):
        lines.append(
            f"| `{tier}` | {stats['raw_skill_files']} | {stats['skill_bytes']:,} | {stats['skill_tokens_est']:,} "
            f"| {stats['agent_files']} | {stats['agent_bytes']:,} | {stats['agent_tokens_est']:,} |"
        )

    lines.extend(["", "## Risk & Schema Diagnostics", ""])
    lines.append(f"- **Skills exceeding `24,000`B loader cap**: `{len(s['skills_over_24kb_cap'])}`")
    for p in s["skills_over_24kb_cap"][:20]:
        lines.append(f"  - `{p}`")
    lines.append(f"- **Misplaced plugin-root `AGENTS.md` files**: `{len(s['misplaced_plugin_agents_md'])}`")
    for p in s["misplaced_plugin_agents_md"][:20]:
        lines.append(f"  - `{p}`")
    lines.append(f"- **Custom agents with frontmatter/schema flags**: `{s['agents_with_lint_issues_count']}`")
    for item in census["risk_findings"]["agents_with_lint_issues"][:30]:
        lines.append(f"  - `{item['name']}` (`{item['path']}`): {', '.join(item['issues'])}")

    if s["mcp_servers_by_source"]:
        lines.extend(["", "## Configured MCP Servers (Names Only)", ""])
        for src, names in sorted(s["mcp_servers_by_source"].items()):
            lines.append(f"- `{src}`: {', '.join(f'`{n}`' for n in names)}")

    lines.extend(
        [
            "",
            "## Unique Skills Inventory",
            "",
            "| Skill ID | Source | Bytes | Est. Tokens | Copies | Path |",
            "| :--- | :--- | ---: | ---: | ---: | :--- |",
        ]
    )
    for sk in census["skills"]:
        lines.append(
            f"| `{sk['id']}` | `{sk['source']}` | {sk['bytes']:,} | {sk['estimated_tokens']:,} | {sk['duplicate_count']} | `{sk['path']}` |"
        )

    if census["agents"]:
        lines.extend(
            [
                "",
                "## Custom Agents Inventory",
                "",
                "| Agent Name | Source | Model | Bytes | Est. Tokens | Lint Flags | Path |",
                "| :--- | :--- | :--- | ---: | ---: | :--- | :--- |",
            ]
        )
        for ag in census["agents"]:
            flags = ", ".join(ag["lint_issues"]) if ag["lint_issues"] else "none"
            lines.append(
                f"| `{ag['name']}` | `{ag['source']}` | `{ag['model'] or 'unset'}` | {ag['bytes']:,} | {ag['estimated_tokens']:,} | {flags} | `{ag['path']}` |"
            )

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Read-only scanner for local Antigravity skills, plugins, and custom agents."
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Print summary counts and JSON preview to stdout without writing files.",
    )
    ap.add_argument(
        "--json",
        action="store_true",
        help="Print full JSON census output to stdout.",
    )
    args = ap.parse_args()

    census = scan_machine()
    s = census["summary"]

    if args.dry_run:
        if args.json:
            print(json.dumps(census, indent=2))
            return 0
        print("=== DRY RUN: MACHINE SKILLS & AGENTS CENSUS (NO FILES WRITTEN) ===")
        print(
            f"Raw SKILL.md files : {s['raw_skill_files_found']} | "
            f"Unique skills: {s['unique_skills_found']} "
            f"({s['unique_skills_total_bytes']:,}B, ~{s['unique_skills_total_body_tokens_est']:,} body tok)"
        )
        print(
            f"Custom agents      : {s['custom_agents_found']} "
            f"({s['custom_agents_total_bytes']:,}B, ~{s['custom_agents_total_body_tokens_est']:,} body tok)"
        )
        print(
            f"Active est. tokens : skills ~{s['est_active_skill_prompt_tokens']:,} | "
            f"agents ~{s['est_active_agent_prompt_tokens']:,}"
        )
        print(
            f"Diagnostics        : >24KB skills={len(s['skills_over_24kb_cap'])} | "
            f"flagged agents={s['agents_with_lint_issues_count']} | "
            f"misplaced AGENTS.md={len(s['misplaced_plugin_agents_md'])}"
        )
        preview = {
            "generated_at": census["generated_at"],
            "roots_scanned": census["roots_scanned"],
            "summary": s,
            "sample_skills": census["skills"][:3],
            "sample_agents": census["agents"][:3],
        }
        print("\nJSON Preview:")
        print(json.dumps(preview, indent=2))
        return 0

    INVENTORY_DIR.mkdir(parents=True, exist_ok=True)
    json_out = INVENTORY_DIR / "skills_and_agents_census.json"
    md_out = INVENTORY_DIR / "skills_and_agents_census.md"
    json_out.write_text(json.dumps(census, indent=2) + "\n", encoding="utf-8")
    md_out.write_text(render_markdown_report(census), encoding="utf-8")

    if args.json:
        print(json.dumps(census, indent=2))
    else:
        print(
            f"Census written: {s['unique_skills_found']} unique skills "
            f"({s['unique_skills_total_bytes']:,}B, ~{s['unique_skills_total_body_tokens_est']:,} tok) | "
            f"{s['custom_agents_found']} custom agents -> {json_out} & {md_out}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
