#!/usr/bin/env python3
"""
Strict Validator & Token-Budget Auditor for agy-agent-builder-starter.

Checks:
1. Official Antigravity CLI loader (`agy plugin validate --strict --json <pack>`) -> 0 errors, 0 warnings.
2. Agent Markdown (`agents/*.md`) schema & quality invariants:
   - `name` matches filename `<name>.md`, lowercase `kebab-case` (1..64 bytes), non-reserved.
   - Global name uniqueness across all packs (zero duplicate `name` definitions).
   - `description` present, single-line, <= 75 chars, zero `<example>` tags.
   - `subagent: true` and `mainAgent: false` explicitly set.
   - `model` strictly in `{"flash_lite", "flash", "pro", "inherit"}`.
   - `commandExecutionPolicy` (if set) strictly in `{"off", "auto", "eager", "sandbox"}`.
   - `tools` non-empty and strictly native Antigravity component tool identifiers (zero Claude
     `Read`/`Write`/`Bash`, and zero `call_mcp_tool`/`list_resources`/`read_resource` — use `inheritMcp: true` instead).
   - No `skills:` frontmatter key inside plugin agents.
   - File size strictly within `1200..16000` bytes (well below the 24,000-byte loader cap).
   - Zero unexpanded `~/` home paths; cited home-directory and repo-relative paths exist on disk.
3. Rules size & token budget (`rules/*.md` <= 16,000 bytes, < 20,000-token `defaultRulesBudget`).
4. Skill accounting against `_inventory/skills_and_agents_census.json` (`--full-census`)
   or `_inventory/skills_and_agents_census.example.json` (`--example-census`).
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = ROOT / "plugins"
INVENTORY_DIR = ROOT / "_inventory"
REGISTRY_DIR = ROOT / "_registry"
AGY_BIN = (
    os.environ.get("AGY_BIN")
    or shutil.which("agy")
    or str(Path.home() / ".local" / "bin" / "agy")
)

RESERVED_AGENT_NAMES = {
    "self",
    "browser",
    "research",
    "computer",
    "image_generator",
    "deepagent",
    "deepcoder",
    "deepinvestigator",
    "teamwork",
    "review-agent",
    "all",
    "coordinator",
}

VALID_MODELS = {"flash_lite", "flash", "pro", "inherit"}
VALID_CMD_POLICIES = {"off", "auto", "eager", "sandbox"}
VALID_INHERIT_SCOPES = {"all", "none", "repo_and_org"}

# MCP wrapper tools are injected dynamically via `inheritMcp: true` and are NOT in
# Antigravity's subagent `tools:` component registry (listing them passes static
# `agy plugin validate` but crashes runtime subagent execution).
FORBIDDEN_MCP_TOOLS_IN_FRONTMATTER = {
    "call_mcp_tool",
    "list_resources",
    "read_resource",
}

VALID_TOOLS = {
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "search_web",
    "generate_image",
    "schedule",
    "ask_question",
    "send_message",
    "invoke_subagent",
    "define_subagent",
    "run_workflow",
    "update_focus",
    "update_steps",
    "search_marketplace",
    "list_plugin_accounts",
    # Legacy opt-in built-in tools supported by Antigravity custom agents:
    "view_file",
    "grep_search",
    "find_by_name",
    "list_dir",
    "replace_file_content",
    "multi_replace_file_content",
    "read_url_content",
}

KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PLACEHOLDER_TOKENS = ("<", ">", "*", "{", "}")
REPO_REL_PREFIXES = ("_scripts/", "_registry/", "_inventory/", "_vault/", "plugins/")
CLI_ARG_SPLIT_EXT_RE = re.compile(
    r"^([^\s`]+?\.(?:py|sh|mjs|js|ts|rb|pl|md|json|yaml|yml|svg)|[^\s`]+?/\.local/bin/[A-Za-z0-9_-]+)\s+.+$"
)


def parse_simple_frontmatter(md_text: str) -> tuple[dict[str, Any], str, list[str]]:
    """Minimal, dependency-free YAML frontmatter parser tailored to AgentFrontmatter."""
    errs: list[str] = []
    if not md_text.startswith("---\n"):
        return {}, md_text, ["File does not start with YAML frontmatter delimiter '---'"]
    end_idx = md_text.find("\n---\n", 4)
    if end_idx == -1:
        return {}, md_text, ["Missing closing YAML frontmatter delimiter '---'"]

    fm_raw = md_text[4:end_idx]
    body = md_text[end_idx + 5 :]
    fm: dict[str, Any] = {}
    lines = fm_raw.splitlines()
    i = 0
    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if ":" not in raw_line or raw_line.startswith((" ", "\t", "-")):
            errs.append(f"Unexpected frontmatter line {i + 2}: {raw_line!r}")
            i += 1
            continue
        key, val = raw_line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val == "":
            items: list[str] = []
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or lines[i].startswith("-")):
                item_line = lines[i].strip()
                if item_line.startswith("- "):
                    iv = item_line[2:].strip().strip("\"'")
                    items.append(iv)
                elif item_line and not item_line.startswith("#"):
                    errs.append(f"Unsupported nested YAML line under {key}: {lines[i]!r}")
                i += 1
            fm[key] = items
            continue
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            fm[key] = (
                [x.strip().strip("\"'") for x in inner.split(",") if x.strip()]
                if inner
                else []
            )
        elif val in ("true", "false"):
            fm[key] = val == "true"
        elif (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            fm[key] = val[1:-1].replace('\\"', '"')
        else:
            if val in ("|", ">", ">-", "|-"):
                errs.append(
                    f"Multi-line block scalar {val!r} on key {key!r} is forbidden (use single-line string)"
                )
            fm[key] = val
        i += 1
    return fm, body, errs


def _strip_cli_args(candidate: str) -> str:
    m = CLI_ARG_SPLIT_EXT_RE.match(candidate)
    return m.group(1) if m else candidate


def _has_placeholder(candidate: str) -> bool:
    return any(tok in candidate for tok in PLACEHOLDER_TOKENS)


def extract_cited_paths(md_text: str) -> tuple[list[str], list[str]]:
    """
    Extracts cited home-absolute paths (`str(Path.home())/...`) and backticked repo-relative paths.

    Returns:
        (home_absolute_paths, repo_relative_paths)
    """
    home_prefix = str(Path.home()).rstrip("/") + "/"
    home_escaped = re.escape(home_prefix)
    found_home: set[str] = set()

    for m in re.finditer(rf"`({home_escaped}[^`\n]+)`", md_text):
        cand = _strip_cli_args(m.group(1).strip())
        if _has_placeholder(cand):
            continue
        found_home.add(cand.split("#", 1)[0].rstrip(".,;:"))

    for m in re.finditer(rf"file://{home_escaped}[^\s)\]`\"'>]+", md_text):
        uri = m.group(0).split("#", 1)[0]
        path_str = urllib.parse.unquote(uri[len("file://") :])
        if not _has_placeholder(path_str):
            found_home.add(path_str)

    for m in re.finditer(rf"(?<![A-Za-z0-9_`(/])({home_escaped}[^\s`\"')\]>,;:]+)", md_text):
        cand = m.group(1).split("#", 1)[0].rstrip(".,;:")
        if not _has_placeholder(cand):
            found_home.add(cand)

    cleaned_home: list[str] = []
    sorted_all = sorted(found_home, key=len, reverse=True)
    for p in sorted(found_home):
        if not os.path.exists(p) and any(
            longer != p and longer.startswith(p + " ") and os.path.exists(longer)
            for longer in sorted_all
        ):
            continue
        cleaned_home.append(p)

    active_rel_prefixes = list(REPO_REL_PREFIXES)
    if (ROOT / "docs").is_dir():
        active_rel_prefixes.append("docs/")

    found_rel: set[str] = set()
    for m in re.finditer(r"`([^`\n]+)`", md_text):
        cand = m.group(1).strip()
        if not any(cand.startswith(pref) for pref in active_rel_prefixes):
            continue
        cand = _strip_cli_args(cand)
        if _has_placeholder(cand):
            continue
        cand = cand.split("#", 1)[0].rstrip(".,;:")
        if cand:
            found_rel.add(cand)

    return cleaned_home, sorted(found_rel)


def extract_user_paths(md_text: str) -> list[str]:
    """Compatibility helper returning all cited filesystem paths (home + resolved repo-relative)."""
    home_paths, rel_paths = extract_cited_paths(md_text)
    return home_paths + [str(ROOT / rp) for rp in rel_paths]


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text.encode("utf-8")) / 3.8)


def _resolve_manifest_path(path_str: str) -> Path:
    p = Path(path_str)
    return p if p.is_absolute() else (ROOT / p)


def validate_pack(pack_dir: Path, skip_agy_cli: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = {
        "pack": pack_dir.name,
        "path": str(pack_dir),
        "disabled_by_default": False,
        "agy_errors": [],
        "agy_warnings": [],
        "agent_errors": [],
        "rule_errors": [],
        "agents": [],
        "subagent_prompt_tokens": 0,
        "rules_tokens": 0,
    }

    manifest_path = pack_dir / "plugin.json"
    if not manifest_path.exists():
        report["agy_errors"].append("Missing plugin.json")
        return report

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        report["disabled_by_default"] = bool(manifest.get("disabled", False))
    except Exception as exc:
        report["agy_errors"].append(f"Invalid plugin.json JSON: {exc}")
        return report

    if not skip_agy_cli:
        if AGY_BIN and os.path.exists(AGY_BIN):
            proc = subprocess.run(
                [AGY_BIN, "plugin", "validate", "--strict", "--json", str(pack_dir)],
                capture_output=True,
                text=True,
            )
            stdout = proc.stdout.strip()
            try:
                idx = stdout.index("{")
                ridx = stdout.rindex("}")
                val_json = json.loads(stdout[idx : ridx + 1])
                for f in val_json.get("findings", []):
                    sev = f.get("severity")
                    msg = f"{f.get('file')}: {f.get('message')}"
                    if sev == "error":
                        report["agy_errors"].append(msg)
                    elif sev == "warning":
                        report["agy_warnings"].append(msg)
            except Exception as exc:
                report["agy_errors"].append(
                    f"Failed to parse agy plugin validate output (rc={proc.returncode}): {exc} | {stdout[:200]} {proc.stderr[:200]}"
                )
        else:
            fallback_bin = Path.home() / ".local" / "bin" / "agy"
            report["agy_errors"].append(
                f"Antigravity CLI 'agy' not found (checked AGY_BIN, PATH, and {fallback_bin}). "
                "Install 'agy', set AGY_BIN=/path/to/agy, or pass --skip-agy-cli for schema-only validation."
            )

    agents_dir = pack_dir / "agents"
    if agents_dir.exists():
        for md_path in sorted(agents_dir.glob("*.md")):
            if md_path.name.lower() == "readme.md":
                continue
            raw_bytes = md_path.read_bytes()
            byte_len = len(raw_bytes)
            text = raw_bytes.decode("utf-8", errors="replace")
            fm, _, fm_errs = parse_simple_frontmatter(text)
            a_errs = list(fm_errs)

            expected_name = md_path.stem
            name = str(fm.get("name", ""))
            if name != expected_name:
                a_errs.append(f"name {name!r} != filename stem {expected_name!r}")
            if not KEBAB_RE.match(name) or len(name.encode("utf-8")) > 64:
                a_errs.append(f"Invalid kebab-case / >64B agent name: {name!r}")
            if name in RESERVED_AGENT_NAMES:
                a_errs.append(f"Reserved agent name: {name!r}")

            desc = fm.get("description")
            if not isinstance(desc, str) or not desc.strip():
                a_errs.append("Missing non-empty string description")
                desc_str = ""
            else:
                desc_str = desc.strip()
                if len(desc_str) > 75:
                    a_errs.append(f"description exceeds 75 chars ({len(desc_str)} chars): {desc_str!r}")
                if "<example>" in desc_str.lower() or "\n" in desc_str:
                    a_errs.append("description contains <example> or newline")

            if fm.get("subagent") is not True:
                a_errs.append(f"subagent must be true (got {fm.get('subagent')!r})")
            if fm.get("mainAgent") is not False:
                a_errs.append(f"mainAgent must be false (got {fm.get('mainAgent')!r})")

            model = fm.get("model")
            if model not in VALID_MODELS:
                a_errs.append(f"Invalid model {model!r} (must be in {sorted(VALID_MODELS)})")

            if "commandExecutionPolicy" in fm and fm["commandExecutionPolicy"] not in VALID_CMD_POLICIES:
                a_errs.append(f"Invalid commandExecutionPolicy {fm['commandExecutionPolicy']!r}")
            if "inheritScopes" in fm:
                if fm["inheritScopes"] not in VALID_INHERIT_SCOPES:
                    a_errs.append(f"Invalid inheritScopes {fm['inheritScopes']!r}")
                if "inheritCustomizations" in fm:
                    a_errs.append("inheritScopes and inheritCustomizations cannot both be set")
            if "skills" in fm:
                a_errs.append("Frontmatter 'skills:' is forbidden inside plugin agents; cite paths in body")

            tools = fm.get("tools")
            if not isinstance(tools, list) or not tools:
                a_errs.append("Missing or empty tools list")
            else:
                mcp_tools = [t for t in tools if t in FORBIDDEN_MCP_TOOLS_IN_FRONTMATTER]
                if mcp_tools:
                    a_errs.append(
                        f"Forbidden MCP tool names in tools: {mcp_tools} "
                        "(crashes subagent runtime with 'unknown component: tool ... not found in registry'; "
                        "remove from tools: and set 'inheritMcp: true' instead)"
                    )
                bad_tools = [
                    t for t in tools
                    if t not in VALID_TOOLS and t not in FORBIDDEN_MCP_TOOLS_IN_FRONTMATTER
                ]
                if bad_tools:
                    a_errs.append(f"Invalid/non-Antigravity tools {bad_tools}")

            if byte_len < 1200 or byte_len > 16000:
                a_errs.append(f"File size {byte_len}B outside allowed 1,200..16,000B range")

            if "~/" in text:
                a_errs.append("Contains unexpanded '~/' path")

            home_paths, rel_paths = extract_cited_paths(text)
            missing_home = [p for p in home_paths if not os.path.exists(p)]
            missing_rel = [rp for rp in rel_paths if not (ROOT / rp).exists()]
            if missing_home:
                a_errs.append(f"Non-existent home paths: {missing_home}")
            if missing_rel:
                a_errs.append(f"Non-existent repo-relative paths: {missing_rel}")

            line_tokens = estimate_tokens(f"- {name}: {desc_str}\n")
            report["subagent_prompt_tokens"] += line_tokens
            report["agents"].append(
                {
                    "name": name,
                    "pack": pack_dir.name,
                    "model": model,
                    "description": desc_str,
                    "description_len": len(desc_str),
                    "bytes": byte_len,
                    "prompt_tokens": line_tokens,
                    "cited_paths_count": len(home_paths) + len(rel_paths),
                }
            )
            for e in a_errs:
                report["agent_errors"].append(f"{md_path.name}: {e}")

    rules_dir = pack_dir / "rules"
    if rules_dir.exists():
        for rf in sorted(rules_dir.glob("*.md")):
            rb = rf.read_bytes()
            if len(rb) > 16000:
                report["rule_errors"].append(
                    f"{rf.name}: size {len(rb)}B exceeds 16,000B architecture cap (24,000B hard loader cap)"
                )
            rt = rb.decode("utf-8", errors="replace")
            if "~/" in rt:
                report["rule_errors"].append(f"{rf.name}: contains unexpanded '~/' path")
            home_r, rel_r = extract_cited_paths(rt)
            missing_home_r = [p for p in home_r if not os.path.exists(p)]
            missing_rel_r = [rp for rp in rel_r if not (ROOT / rp).exists()]
            if missing_home_r:
                report["rule_errors"].append(f"{rf.name}: missing home paths {missing_home_r}")
            if missing_rel_r:
                report["rule_errors"].append(f"{rf.name}: missing repo-relative paths {missing_rel_r}")
            report["rules_tokens"] += estimate_tokens(rt)

    return report


def run_census_check(census_path: Path) -> tuple[dict[str, Any], list[str]]:
    census_errors: list[str] = []
    if not census_path.exists():
        return {}, [f"Census file not found: {census_path}"]

    census_data = json.loads(census_path.read_text(encoding="utf-8"))
    all_skill_ids = {s["id"] for s in census_data.get("skills", [])}
    covered_by_agents: set[str] = set()
    accounted_non_standalone: set[str] = set()

    for sf in sorted(glob.glob(str(REGISTRY_DIR / "slice_*.json"))):
        sdata = json.loads(Path(sf).read_text(encoding="utf-8"))
        agents_list = sdata if isinstance(sdata, list) else sdata.get("agents", [])
        for a in agents_list:
            for sid in a.get("covered_skill_ids", []):
                covered_by_agents.add(sid)
            ap_str = a.get("agent_path", "")
            if not ap_str or not _resolve_manifest_path(ap_str).exists():
                census_errors.append(f"{os.path.basename(sf)}: missing agent_path {ap_str!r}")
            for bp in a.get("backing_paths", []):
                if not _resolve_manifest_path(bp).exists():
                    census_errors.append(
                        f"{os.path.basename(sf)} ({a.get('agent_name')}): missing backing_path {bp!r}"
                    )
        if isinstance(sdata, dict):
            for item in sdata.get("accounted_non_standalone_skills", []):
                accounted_non_standalone.add(item["skill_id"])

    accounted_union = covered_by_agents | accounted_non_standalone
    missing_skills = sorted(all_skill_ids - accounted_union)
    extra_ingested_skills = sorted(accounted_union - all_skill_ids)
    if missing_skills:
        census_errors.append(
            f"Unaccounted baseline census skills ({len(missing_skills)}): {missing_skills}"
        )

    summary = {
        "census_file": str(census_path.relative_to(ROOT)) if census_path.is_relative_to(ROOT) else str(census_path),
        "total_census_skills": len(all_skill_ids),
        "covered_by_specialist_agents": len(covered_by_agents & all_skill_ids),
        "accounted_deprecated_or_internal": len(accounted_non_standalone & all_skill_ids),
        "total_accounted": len(accounted_union & all_skill_ids),
        "newly_ingested_skills_count": len(extra_ingested_skills),
        "newly_ingested_skills": extra_ingested_skills,
        "missing_skills": missing_skills,
    }
    return summary, census_errors


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate Antigravity specialist plugin packs and census coverage.")
    ap.add_argument("--pack", action="append", help="Specific pack folder name(s) to validate (default: all).")
    census_grp = ap.add_mutually_exclusive_group()
    census_grp.add_argument(
        "--full-census",
        action="store_true",
        help="Verify 100%% census skill accounting against _inventory/skills_and_agents_census.json.",
    )
    census_grp.add_argument(
        "--example-census",
        action="store_true",
        help="Verify starter census skill accounting against _inventory/skills_and_agents_census.example.json.",
    )
    ap.add_argument(
        "--skip-agy-cli",
        action="store_true",
        help="Skip invoking `agy plugin validate --strict --json` (useful in CI without agy binary).",
    )
    ap.add_argument("--json", action="store_true", help="Emit JSON report.")
    args = ap.parse_args()

    if args.pack:
        pack_dirs = [PLUGINS_DIR / p for p in args.pack]
    else:
        pack_dirs = sorted([p for p in PLUGINS_DIR.iterdir() if p.is_dir()]) if PLUGINS_DIR.exists() else []

    pack_reports = [validate_pack(p, skip_agy_cli=args.skip_agy_cli) for p in pack_dirs]

    seen_agents: dict[str, str] = {}
    duplicate_agents: list[str] = []
    for pr in pack_reports:
        for ag in pr["agents"]:
            nm = ag["name"]
            if nm in seen_agents:
                duplicate_agents.append(f"{nm} defined in both {seen_agents[nm]} and {pr['pack']}")
            else:
                seen_agents[nm] = pr["pack"]

    active_agent_tokens = sum(
        pr["subagent_prompt_tokens"] for pr in pack_reports if not pr["disabled_by_default"]
    )
    disabled_agent_tokens = sum(
        pr["subagent_prompt_tokens"] for pr in pack_reports if pr["disabled_by_default"]
    )
    active_agents_count = sum(
        len(pr["agents"]) for pr in pack_reports if not pr["disabled_by_default"]
    )
    disabled_agents_count = sum(
        len(pr["agents"]) for pr in pack_reports if pr["disabled_by_default"]
    )
    total_rules_tokens = sum(pr["rules_tokens"] for pr in pack_reports if not pr["disabled_by_default"])

    census_errors: list[str] = []
    census_summary: dict[str, Any] = {}
    if args.full_census:
        census_summary, census_errors = run_census_check(INVENTORY_DIR / "skills_and_agents_census.json")
    elif args.example_census:
        census_summary, census_errors = run_census_check(INVENTORY_DIR / "skills_and_agents_census.example.json")

    total_errors = (
        sum(len(p["agy_errors"]) + len(p["agy_warnings"]) + len(p["agent_errors"]) + len(p["rule_errors"]) for p in pack_reports)
        + len(duplicate_agents)
        + len(census_errors)
    )

    summary = {
        "ok": total_errors == 0,
        "packs_checked": len(pack_reports),
        "total_agents": active_agents_count + disabled_agents_count,
        "active_agents_by_default": active_agents_count,
        "disabled_agents_by_default": disabled_agents_count,
        "active_subagent_prompt_tokens_est": active_agent_tokens,
        "disabled_subagent_prompt_tokens_est": disabled_agent_tokens,
        "active_rules_tokens_est": total_rules_tokens,
        "default_customization_budget_tokens": 20000,
        "default_rules_budget_tokens": 20000,
        "duplicate_agents": duplicate_agents,
        "census": census_summary,
        "packs": [
            {
                "pack": p["pack"],
                "disabled_by_default": p["disabled_by_default"],
                "agent_count": len(p["agents"]),
                "subagent_tokens": p["subagent_prompt_tokens"],
                "rules_tokens": p["rules_tokens"],
                "agy_errors": p["agy_errors"],
                "agy_warnings": p["agy_warnings"],
                "agent_errors": p["agent_errors"],
                "rule_errors": p["rule_errors"],
            }
            for p in pack_reports
        ],
        "census_errors": census_errors,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"=== AGENT BUILDER VALIDATION ({'PASS' if summary['ok'] else 'FAIL'}) ===")
        print(
            f"Packs: {summary['packs_checked']} | Total Agents: {summary['total_agents']} "
            f"(Active: {active_agents_count} -> ~{active_agent_tokens} tok | "
            f"Disabled-by-default: {disabled_agents_count} -> ~{disabled_agent_tokens} tok)"
        )
        print(f"Always-On Router Rules Tokens: ~{total_rules_tokens} / 20,000 defaultRulesBudget")
        for p in summary["packs"]:
            state = "disabled-default" if p["disabled_by_default"] else "enabled-default"
            errs = len(p["agy_errors"]) + len(p["agy_warnings"]) + len(p["agent_errors"]) + len(p["rule_errors"])
            print(
                f"  - {p['pack']:28} [{state:16}] agents={p['agent_count']:3} "
                f"tok=~{p['subagent_tokens']:4} issues={errs}"
            )
            for msg in p["agy_errors"] + p["agy_warnings"] + p["agent_errors"] + p["rule_errors"]:
                print(f"      ! {msg}")
        for dup in duplicate_agents:
            print(f"  ! DUPLICATE AGENT: {dup}")
        if census_summary:
            print(
                f"Census Coverage: {census_summary['total_accounted']}/{census_summary['total_census_skills']} "
                f"(Specialist-covered: {census_summary['covered_by_specialist_agents']}, "
                f"Deprecated/Internal accounted: {census_summary['accounted_deprecated_or_internal']})"
            )
        for ce in census_errors:
            print(f"  ! CENSUS ERROR: {ce}")

    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
