#!/usr/bin/env python3
"""
Deterministic Specialist Agent Registrar (`_scripts/register_agent.py`).

Installs or updates a specialist agent `.md` inside `plugins/<pack>/agents/`
(optionally scaffolding a brand-new pack with `--create-pack-title`), records
its metadata in `_registry/slice_<pack>.json`, runs `merge_and_finalize.py`,
and runs strict `validate_all.py` + `agy plugin validate --strict --json`.

Usage:
  python3 _scripts/register_agent.py \
    --pack example-domain-pack \
    --agent-file /path/to/new-agent.md \
    --skill-id new-skill-slug \
    [--create-pack-title "My Domain Pack"] \
    [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = ROOT / "plugins"
INVENTORY_DIR = ROOT / "_inventory"
REGISTRY_DIR = ROOT / "_registry"
SCRIPTS_DIR = ROOT / "_scripts"
PACKS_JSON = REGISTRY_DIR / "packs.json"
AGY_BIN = (
    os.environ.get("AGY_BIN")
    or shutil.which("agy")
    or str(Path.home() / ".local" / "bin" / "agy")
)

sys.path.insert(0, str(SCRIPTS_DIR))
from validate_all import (  # noqa: E402
    FORBIDDEN_MCP_TOOLS_IN_FRONTMATTER,
    KEBAB_RE,
    RESERVED_AGENT_NAMES,
    VALID_CMD_POLICIES,
    VALID_MODELS,
    VALID_TOOLS,
    extract_cited_paths,
    parse_simple_frontmatter,
)

DEFAULT_PACK_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <rect x="16" y="16" width="96" height="96" rx="22" fill="#0F172A" stroke="#38BDF8" stroke-width="4"/>
  <rect x="34" y="34" width="24" height="24" rx="6" fill="#38BDF8"/>
  <rect x="70" y="34" width="24" height="24" rx="6" fill="#22C55E"/>
  <rect x="34" y="70" width="24" height="24" rx="6" fill="#A855F7"/>
  <rect x="70" y="70" width="24" height="24" rx="6" fill="#F59E0B"/>
</svg>
"""


def get_router_pack() -> str:
    if PACKS_JSON.exists():
        try:
            return str(json.loads(PACKS_JSON.read_text(encoding="utf-8")).get("router_pack") or "core-router")
        except Exception:
            pass
    return "core-router"


def to_repo_relative_if_inside(path_str: str) -> str:
    p = Path(path_str)
    resolved = p.resolve() if p.is_absolute() else (ROOT / p).resolve()
    if resolved.is_relative_to(ROOT.resolve()):
        return str(resolved.relative_to(ROOT.resolve()))
    return str(p)


def scaffold_new_pack(
    pack_name: str,
    title: str,
    description: str | None,
    disabled_by_default: bool,
) -> Path:
    pack_dir = PLUGINS_DIR / pack_name
    (pack_dir / "agents").mkdir(parents=True, exist_ok=True)
    (pack_dir / "assets").mkdir(parents=True, exist_ok=True)

    logo_path = pack_dir / "assets" / "logo.svg"
    if not logo_path.exists():
        logo_path.write_text(DEFAULT_PACK_SVG, encoding="utf-8")

    manifest_path = pack_dir / "plugin.json"
    if not manifest_path.exists():
        manifest: dict[str, Any] = {
            "$schema": "https://antigravity.google/schemas/v1/plugin.json",
            "name": pack_name,
            "displayName": title,
            "version": "1.0.0",
            "description": description or f"Specialist Antigravity agents for {title}.",
            "logo": "assets/logo.svg",
            "author": {"name": "Agent Builder Starter"},
            "license": "MIT",
            "keywords": [tok for tok in pack_name.split("-") if tok] or ["agents"],
            "suggestedPrompts": [f"Use {title} specialist subagents to analyze or build deliverables"],
        }
        if disabled_by_default:
            manifest["disabled"] = True
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if PACKS_JSON.exists():
        packs_data = json.loads(PACKS_JSON.read_text(encoding="utf-8"))
        packs_list = packs_data.setdefault("packs", [])
        if not any(isinstance(item, dict) and item.get("pack") == pack_name for item in packs_list):
            packs_list.append(
                {
                    "pack": pack_name,
                    "domain_summary": description or title,
                }
            )
            PACKS_JSON.write_text(json.dumps(packs_data, indent=2) + "\n", encoding="utf-8")

    return pack_dir


def prevalidate_agent_file(md_path: Path, pack_name: str) -> tuple[dict[str, Any], list[str], list[str]]:
    errs: list[str] = []
    if not md_path.exists():
        return {}, [], [f"Agent file does not exist: {md_path}"]
    raw = md_path.read_bytes()
    if len(raw) < 1200 or len(raw) > 16000:
        errs.append(f"File size {len(raw)}B outside allowed 1,200..16,000B range")
    text = raw.decode("utf-8", errors="replace")
    if "~/" in text:
        errs.append("Contains unexpanded '~/' path (use repo-relative or $HOME/... paths)")

    fm, _, fm_errs = parse_simple_frontmatter(text)
    errs.extend(fm_errs)

    name = str(fm.get("name", ""))
    if name != md_path.stem:
        errs.append(f"Frontmatter name {name!r} must match filename stem {md_path.stem!r}")
    if not KEBAB_RE.match(name) or len(name.encode("utf-8")) > 64:
        errs.append(f"Invalid kebab-case / >64B agent name: {name!r}")
    if name in RESERVED_AGENT_NAMES:
        errs.append(f"Reserved agent name: {name!r}")

    if PLUGINS_DIR.exists():
        for pdir in sorted(PLUGINS_DIR.iterdir()):
            if not pdir.is_dir() or pdir.name == pack_name:
                continue
            clash = pdir / "agents" / f"{name}.md"
            if clash.exists():
                errs.append(f"Agent name {name!r} already exists in another pack: {pdir.name}")

    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errs.append("Missing non-empty string description")
    else:
        if len(desc.strip()) > 75:
            errs.append(f"description exceeds 75 chars ({len(desc.strip())}): {desc!r}")
        if "<example>" in desc.lower() or "\n" in desc:
            errs.append("description contains <example> or newline")

    if fm.get("subagent") is not True:
        errs.append(f"subagent must be true (got {fm.get('subagent')!r})")
    if fm.get("mainAgent") is not False:
        errs.append(f"mainAgent must be false (got {fm.get('mainAgent')!r})")
    if fm.get("model") not in VALID_MODELS:
        errs.append(f"Invalid model {fm.get('model')!r}")
    if "commandExecutionPolicy" in fm and fm["commandExecutionPolicy"] not in VALID_CMD_POLICIES:
        errs.append(f"Invalid commandExecutionPolicy {fm['commandExecutionPolicy']!r}")
    if "skills" in fm:
        errs.append("Frontmatter 'skills:' is forbidden inside plugin agents; cite paths in Markdown body")

    tools = fm.get("tools")
    if not isinstance(tools, list) or not tools:
        errs.append("Missing or empty tools list")
    else:
        mcp_tools = [t for t in tools if t in FORBIDDEN_MCP_TOOLS_IN_FRONTMATTER]
        if mcp_tools:
            errs.append(
                f"Forbidden MCP tool names in tools: {mcp_tools} "
                "(crashes subagent runtime with 'unknown component: tool ... not found in registry'; "
                "remove from tools: and set 'inheritMcp: true' instead)"
            )
        bad = [
            t for t in tools
            if t not in VALID_TOOLS and t not in FORBIDDEN_MCP_TOOLS_IN_FRONTMATTER
        ]
        if bad:
            errs.append(f"Invalid tool names: {bad}")

    home_cited, rel_cited = extract_cited_paths(text)
    missing_home = [p for p in home_cited if not os.path.exists(p)]
    missing_rel = [rp for rp in rel_cited if not (ROOT / rp).exists()]
    if missing_home:
        errs.append(f"Non-existent home paths cited in body: {missing_home}")
    if missing_rel:
        errs.append(f"Non-existent repo-relative paths cited in body: {missing_rel}")

    cited_all = [to_repo_relative_if_inside(p) for p in home_cited] + rel_cited
    return fm, cited_all, errs


def update_slice_manifest(slice_path: Path, pack_name: str, record: dict[str, Any]) -> None:
    if slice_path.exists():
        data = json.loads(slice_path.read_text(encoding="utf-8"))
    else:
        data = {
            "slice": pack_name,
            "owner": pack_name,
            "packs": [pack_name],
            "agents": [],
        }

    agents_list = data if isinstance(data, list) else data.setdefault("agents", [])
    replaced = False
    for idx, item in enumerate(agents_list):
        if item.get("agent_name") == record["agent_name"]:
            agents_list[idx] = record
            replaced = True
            break
    if not replaced:
        agents_list.append(record)

    slice_path.parent.mkdir(parents=True, exist_ok=True)
    slice_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate, install, and globally register a specialist agent.")
    ap.add_argument("--pack", required=True, help="Target plugin pack folder name under plugins/ (kebab-case).")
    ap.add_argument("--agent-file", required=True, help="Path to the candidate <agent-name>.md file.")
    ap.add_argument("--skill-id", action="append", default=[], help="Skill/source slug(s) covered by this agent.")
    ap.add_argument(
        "--backing-path",
        action="append",
        default=[],
        help="Explicit backing path(s) on disk (auto-extracted from body if omitted).",
    )
    ap.add_argument(
        "--create-pack-title",
        help="Optional display title to scaffold plugins/<pack>/plugin.json + assets/logo.svg if creating a new pack.",
    )
    ap.add_argument(
        "--create-pack-description",
        help="Optional description when scaffolding a new pack with --create-pack-title.",
    )
    ap.add_argument(
        "--disabled-by-default",
        action="store_true",
        help="Set \"disabled\": true when creating a new pack via --create-pack-title.",
    )
    ap.add_argument("--skip-agy-cli", action="store_true", help="Skip `agy plugin validate --strict`.")
    ap.add_argument("--dry-run", action="store_true", help="Validate candidate agent without writing to plugins/ or _registry/.")
    args = ap.parse_args()

    if not KEBAB_RE.match(args.pack) or len(args.pack.encode("utf-8")) > 64:
        print(
            json.dumps({"ok": False, "errors": [f"Invalid kebab-case pack name: {args.pack!r}"]}, indent=2),
            file=sys.stderr,
        )
        return 1

    pack_dir = PLUGINS_DIR / args.pack
    pack_exists = (pack_dir / "plugin.json").exists()
    if not pack_exists and not args.create_pack_title:
        print(
            json.dumps(
                {
                    "ok": False,
                    "errors": [
                        f"Pack {args.pack!r} does not exist under {PLUGINS_DIR}. "
                        "Pass --create-pack-title \"Pack Title\" to scaffold a new pack."
                    ],
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1

    candidate_path = Path(args.agent_file).expanduser().resolve()
    fm, cited_paths, errs = prevalidate_agent_file(candidate_path, args.pack)

    backing_paths = sorted({to_repo_relative_if_inside(bp) for bp in (args.backing_path or cited_paths)})
    for bp in backing_paths:
        resolved_bp = Path(bp) if os.path.isabs(bp) else (ROOT / bp)
        if not resolved_bp.exists():
            errs.append(f"Explicit backing-path does not exist: {bp}")

    if errs:
        print(json.dumps({"ok": False, "errors": errs}, indent=2), file=sys.stderr)
        return 1

    dest_md = pack_dir / "agents" / candidate_path.name
    record = {
        "agent_name": str(fm["name"]),
        "pack": args.pack,
        "model": str(fm["model"]),
        "description": str(fm["description"]).strip(),
        "covered_skill_ids": list(dict.fromkeys(args.skill_id)),
        "agent_path": f"plugins/{args.pack}/agents/{candidate_path.name}",
        "backing_paths": backing_paths,
    }

    if args.dry_run:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dry_run": True,
                    "would_create_pack": not pack_exists,
                    "record": record,
                },
                indent=2,
            )
        )
        return 0

    if not pack_exists:
        scaffold_new_pack(
            args.pack,
            args.create_pack_title,
            args.create_pack_description,
            args.disabled_by_default,
        )

    dest_md.parent.mkdir(parents=True, exist_ok=True)
    if candidate_path != dest_md:
        shutil.copy2(candidate_path, dest_md)

    slice_file = REGISTRY_DIR / f"slice_{args.pack}.json"
    update_slice_manifest(slice_file, args.pack, record)

    merge_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "merge_and_finalize.py")],
        capture_output=True,
        text=True,
    )
    if merge_proc.returncode != 0:
        print(merge_proc.stderr, file=sys.stderr)
        return 1

    val_cmd = [sys.executable, str(SCRIPTS_DIR / "validate_all.py")]
    if (INVENTORY_DIR / "skills_and_agents_census.json").exists():
        val_cmd.append("--full-census")
    if args.skip_agy_cli:
        val_cmd.append("--skip-agy-cli")

    val_proc = subprocess.run(val_cmd, capture_output=True, text=True)
    if val_proc.returncode != 0:
        print(val_proc.stdout + "\n" + val_proc.stderr, file=sys.stderr)
        return 1

    if not args.skip_agy_cli:
        router_pack = get_router_pack()
        if not (AGY_BIN and os.path.exists(AGY_BIN)):
            print(f"ERROR: agy binary not found at {AGY_BIN!r}", file=sys.stderr)
            return 1
        for check_pack in sorted({args.pack, router_pack}):
            agy_proc = subprocess.run(
                [AGY_BIN, "plugin", "validate", "--strict", "--json", str(PLUGINS_DIR / check_pack)],
                capture_output=True,
                text=True,
            )
            if agy_proc.returncode != 0:
                print(agy_proc.stdout + "\n" + agy_proc.stderr, file=sys.stderr)
                return 1

    print(
        json.dumps(
            {
                "ok": True,
                "installed_agent": record["agent_name"],
                "pack": args.pack,
                "agent_path": record["agent_path"],
                "slice_manifest": str(slice_file.relative_to(ROOT)),
                "merge_summary": merge_proc.stdout.strip(),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
