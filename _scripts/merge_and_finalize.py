#!/usr/bin/env python3
"""
Global Catalog Merger & Router Populator (`_scripts/merge_and_finalize.py`).

Reads `_registry/packs.json`, `_registry/slice_*.json` manifests, and live
`plugins/*/agents/*.md` frontmatter to generate:
  1. `_registry/agent_catalog.json` (complete pack/agent catalog & skill reverse index)
  2. `_registry/routing_matrix.md` (human & agent routing reference table)
  3. `plugins/<router_pack>/rules/AGENTS.md` (< 16,000B Always-On Global Router)
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = ROOT / "plugins"
INVENTORY_DIR = ROOT / "_inventory"
REGISTRY_DIR = ROOT / "_registry"
PACKS_JSON = REGISTRY_DIR / "packs.json"

sys.path.insert(0, str(ROOT / "_scripts"))
from validate_all import estimate_tokens, parse_simple_frontmatter  # noqa: E402


def load_packs_config() -> tuple[str, list[tuple[str, str]]]:
    if not PACKS_JSON.exists():
        return "core-router", []
    data = json.loads(PACKS_JSON.read_text(encoding="utf-8"))
    router_pack = str(data.get("router_pack") or "core-router")
    ordered = [
        (str(item["pack"]), str(item.get("domain_summary") or ""))
        for item in data.get("packs", [])
        if isinstance(item, dict) and item.get("pack")
    ]
    return router_pack, ordered


def load_census_skills(census_override: str | None) -> tuple[dict[str, Any], str]:
    candidates: list[Path] = []
    if census_override:
        candidates.append(Path(census_override).expanduser().resolve())
    else:
        candidates.append(INVENTORY_DIR / "skills_and_agents_census.json")
        candidates.append(INVENTORY_DIR / "skills_and_agents_census.example.json")

    for path in candidates:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            skills = {s["id"]: s for s in data.get("skills", []) if "id" in s}
            rel_label = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
            return skills, rel_label
    return {}, "none"


def to_catalog_path(path_obj: Path, pin_local_paths: bool) -> str:
    resolved = path_obj.resolve()
    if pin_local_paths:
        return str(resolved)
    if resolved.is_relative_to(ROOT.resolve()):
        return str(resolved.relative_to(ROOT.resolve()))
    return str(resolved)


def normalize_backing_path(raw_bp: str, pin_local_paths: bool) -> str:
    p = Path(raw_bp)
    resolved = p.resolve() if p.is_absolute() else (ROOT / p).resolve()
    if pin_local_paths:
        return str(resolved)
    if resolved.is_relative_to(ROOT.resolve()):
        return str(resolved.relative_to(ROOT.resolve()))
    return raw_bp


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Merge slice manifests and plugin agent frontmatter into catalog, matrix, and AGENTS.md."
    )
    ap.add_argument(
        "--pin-local-paths",
        action="store_true",
        help="Write machine-local absolute ROOT paths instead of repo-relative paths.",
    )
    ap.add_argument(
        "--census",
        help="Optional explicit census JSON file path (defaults to skills_and_agents_census.json or .example.json).",
    )
    args = ap.parse_args()

    router_pack, pack_order_and_meta = load_packs_config()
    router_agents_md = PLUGINS_DIR / router_pack / "rules" / "AGENTS.md"
    census_skills, census_source = load_census_skills(args.census)

    slice_agents_by_name: dict[str, dict[str, Any]] = {}
    accounted_non_standalone: list[dict[str, Any]] = []

    for sf in sorted(glob.glob(str(REGISTRY_DIR / "slice_*.json"))):
        sdata = json.loads(Path(sf).read_text(encoding="utf-8"))
        alist = sdata if isinstance(sdata, list) else sdata.get("agents", [])
        for a in alist:
            nm = a["agent_name"]
            slice_agents_by_name[nm] = a
        if isinstance(sdata, dict):
            accounted_non_standalone.extend(sdata.get("accounted_non_standalone_skills", []))

    pack_order_map = {name: idx for idx, (name, _) in enumerate(pack_order_and_meta)}
    pack_label_map = dict(pack_order_and_meta)

    packs_out: list[dict[str, Any]] = []
    agents_out: list[dict[str, Any]] = []

    pack_dirs = sorted(
        [p for p in PLUGINS_DIR.iterdir() if p.is_dir() and (p / "plugin.json").exists()]
        if PLUGINS_DIR.exists()
        else [],
        key=lambda p: (pack_order_map.get(p.name, 999), p.name),
    )

    for pdir in pack_dirs:
        manifest = json.loads((pdir / "plugin.json").read_text(encoding="utf-8"))
        disabled_default = bool(manifest.get("disabled", False))
        domain_summary = pack_label_map.get(pdir.name) or str(manifest.get("description", "")).strip()
        p_agents: list[str] = []
        agents_sub = pdir / "agents"
        if agents_sub.exists():
            for md_file in sorted(agents_sub.glob("*.md")):
                if md_file.name.lower() == "readme.md":
                    continue
                fm, _, _ = parse_simple_frontmatter(md_file.read_text(encoding="utf-8"))
                nm = str(fm.get("name", md_file.stem))
                desc = str(fm.get("description", ""))
                model = str(fm.get("model", "inherit"))
                srec = slice_agents_by_name.get(nm, {})
                cov = list(srec.get("covered_skill_ids", []))
                bpaths = [
                    normalize_backing_path(bp, args.pin_local_paths)
                    for bp in srec.get("backing_paths", [])
                ]
                p_agents.append(nm)
                agents_out.append(
                    {
                        "agent_name": nm,
                        "pack": pdir.name,
                        "disabled_by_default": disabled_default,
                        "model": model,
                        "description": desc,
                        "covered_skill_ids": cov,
                        "agent_path": to_catalog_path(md_file, args.pin_local_paths),
                        "backing_paths": bpaths,
                    }
                )
        packs_out.append(
            {
                "pack": pdir.name,
                "display_name": manifest.get("displayName", pdir.name),
                "domain_summary": domain_summary,
                "disabled_by_default": disabled_default,
                "agent_count": len(p_agents),
                "agents": p_agents,
            }
        )

    skill_to_agents: dict[str, Any] = {}
    for a in agents_out:
        for sid in a["covered_skill_ids"]:
            skill_to_agents.setdefault(sid, []).append(
                {
                    "type": "specialist_agent",
                    "agent_name": a["agent_name"],
                    "pack": a["pack"],
                    "model": a["model"],
                }
            )
    for item in accounted_non_standalone:
        sid = item["skill_id"]
        skill_to_agents.setdefault(sid, []).append(
            {
                "type": item["disposition"],
                "lifecycle_status": item["lifecycle_status"],
                "target": item["target_skill_or_agent"],
            }
        )

    catalog = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "version": "1.0.0",
        "router_pack": router_pack,
        "census_source": census_source,
        "summary": {
            "total_packs": len(packs_out),
            "enabled_packs_by_default": sum(1 for p in packs_out if not p["disabled_by_default"]),
            "disabled_packs_by_default": sum(1 for p in packs_out if p["disabled_by_default"]),
            "total_agents": len(agents_out),
            "active_agents_by_default": sum(1 for a in agents_out if not a["disabled_by_default"]),
            "disabled_agents_by_default": sum(1 for a in agents_out if a["disabled_by_default"]),
            "total_census_skills": len(census_skills),
            "skills_accounted": len(skill_to_agents.keys() & census_skills.keys()),
            "skills_with_dedicated_specialist_agent": sum(
                1
                for sid in census_skills
                if any(x["type"] == "specialist_agent" for x in skill_to_agents.get(sid, []))
            ),
            "skills_deprecated_or_ide_internal": len(accounted_non_standalone),
        },
        "packs": packs_out,
        "agents": agents_out,
        "accounted_non_standalone_skills": accounted_non_standalone,
        "skill_to_agents": dict(sorted(skill_to_agents.items())),
    }

    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
    (REGISTRY_DIR / "agent_catalog.json").write_text(
        json.dumps(catalog, indent=2) + "\n", encoding="utf-8"
    )

    total_packs = catalog["summary"]["total_packs"]
    rm_lines = [
        f"# Specialist Agent Routing Matrix ({total_packs} Packs)",
        "",
        f"- **Total Packs**: `{total_packs}` (`{catalog['summary']['enabled_packs_by_default']}` enabled by default, `{catalog['summary']['disabled_packs_by_default']}` disabled by default)",
        f"- **Total Specialist Agents**: `{catalog['summary']['total_agents']}` (`{catalog['summary']['active_agents_by_default']}` active by default, `{catalog['summary']['disabled_agents_by_default']}` on-demand)",
        f"- **Census Skill Coverage (`{census_source}`)**: `{catalog['summary']['skills_accounted']}/{catalog['summary']['total_census_skills']}`",
        "",
    ]
    by_pack_agents: dict[str, list[dict[str, Any]]] = {}
    for a in agents_out:
        by_pack_agents.setdefault(a["pack"], []).append(a)

    for p in packs_out:
        pname = p["pack"]
        state = f"Disabled by default (`customization://{pname}`)" if p["disabled_by_default"] else "Enabled by default"
        noun = "agent" if p["agent_count"] == 1 else "agents"
        rm_lines.append(f"## `{pname}` — {p['domain_summary']} ({p['agent_count']} {noun}, {state})")
        rm_lines.append("")
        rm_lines.append("| Agent (`TypeName`) | Model | Covered Skill ID(s) | Description |")
        rm_lines.append("| :--- | :--- | :--- | :--- |")
        for a in by_pack_agents.get(pname, []):
            sids = ", ".join(f"`{s}`" for s in a["covered_skill_ids"]) if a["covered_skill_ids"] else "_(meta/QA)_"
            rm_lines.append(f"| `{a['agent_name']}` | `{a['model']}` | {sids} | {a['description']} |")
        rm_lines.append("")

    (REGISTRY_DIR / "routing_matrix.md").write_text("\n".join(rm_lines) + "\n", encoding="utf-8")

    plugins_ref = str(PLUGINS_DIR) if args.pin_local_paths else "plugins/"
    catalog_ref = str(REGISTRY_DIR / "agent_catalog.json") if args.pin_local_paths else "_registry/agent_catalog.json"
    matrix_ref = str(REGISTRY_DIR / "routing_matrix.md") if args.pin_local_paths else "_registry/routing_matrix.md"
    vault_ref = str(ROOT / "_vault" / "sources" / "<slug>") + "/" if args.pin_local_paths else "_vault/sources/<slug>/"
    agent_path_tmpl = str(PLUGINS_DIR / "<pack>" / "agents" / "<agent>.md") if args.pin_local_paths else "plugins/<pack>/agents/<agent>.md"

    disabled_packs = [p["pack"] for p in packs_out if p["disabled_by_default"]]
    disabled_note = (
        ", ".join(f"`{p}`" for p in disabled_packs)
        if disabled_packs
        else "any pack marked `\"disabled\": true` in `plugin.json`"
    )

    router_sections = [
        "# Global Specialist Agent-First Routing Protocol",
        "",
        (
            f"You have **{catalog['summary']['total_agents']} domain-specialist subagents** across "
            f"**{total_packs} modular packs** in `{plugins_ref}`. Every specialist embeds its operational "
            "playbook, safety guardrails, YAML `model:` tier (`flash_lite`/`flash`/`pro`), MCP inheritance, "
            "and verified backing paths."
        ),
        "",
        "## 1. Mandatory Agent-First Routing & Delegation Rules",
        "",
        (
            "1. **Delegate to Specialist Subagent(s) First**: Before reading raw `SKILL.md` files or executing "
            "domain work inline, match user intent to the **Complete Specialist Index** below and call "
            "`invoke_subagent` (single specialist, parallel `Subagents` array for 2-6 independent slices, or "
            "`run_workflow` for 7+ items / staged pipelines). Stay inline only for 1-step Q&A, clarifying "
            "questions, or trivial `<10`-line edits already in context."
        ),
        (
            "2. **Approval Gate Before Mutating or Architectural Actions**: Delegate read-only audits, "
            "diagnostics, research, and small bug fixes immediately. Present a short plan and get explicit "
            "user approval FIRST before launching subagents that build new features, modify production configs "
            "or external accounts, or make major architectural changes."
        ),
        (
            "3. **Model Tiering & Parallel File Safety**: Omit `Model` (or pass `\"inherit\"`) unless intentionally "
            "overriding so each specialist's frontmatter `model:` tier (`flash_lite`, `flash`, `pro`) applies "
            "automatically. Never assign two mutating subagents to edit the same file concurrently."
        ),
        (
            f"4. **Disabled-Pack & Context-Budget Eviction Rescue (`-dyn` Fallback)**: If a target `<agent>` "
            f"belongs to a disabled-by-default pack ({disabled_note}) or appears excluded due to context budget "
            "limits, NEVER call `invoke_subagent(TypeName=\"<agent>\")` directly and NEVER pass the colliding "
            f"name `<agent>` to `define_subagent`. Instead, `read_file` `{agent_path_tmpl}`, call "
            "`define_subagent(definition={name: \"<agent>-dyn\", ...})`, and invoke `TypeName: \"<agent>-dyn\"` "
            "(or share `[<pack>](customization://<pack>)` to toggle the pack on)."
        ),
        (
            "5. **Automatic Skill / GitHub / Video -> Agent Ingestion (`skill-to-agent-ingestor`)**: Whenever "
            "the user shares a GitHub skill/repo/Gist link or a social tutorial video/Reel/Short link (or asks "
            "to turn a link or video into a skill or agent), NEVER install raw `SKILL.md` files into "
            "`$HOME/.gemini/config/skills`. Always delegate to **`skill-to-agent-ingestor`** "
            f"(`{router_pack}`) so it stages and security-scans the source under `{vault_ref}` with `0` "
            "`<skills>` bloat, compiles a dedicated 1-to-1 specialist agent, updates the registry and router, "
            "and validates strictly."
        ),
        "",
        "## 2. Complete Specialist Index by Domain Pack (`TypeName` Slugs)",
        "",
    ]

    for p in packs_out:
        pname = p["pack"]
        badge = f" [DISABLED DEFAULT -> use -dyn or customization://{pname}]" if p["disabled_by_default"] else ""
        slugs = ", ".join(f"`{u}`" for u in p["agents"]) if p["agents"] else "_(no agents registered yet)_"
        router_sections.append(f"### `{pname}` — {p['domain_summary']} ({p['agent_count']}){badge}")
        router_sections.append(slugs)
        router_sections.append("")

    router_sections.append(
        f"Full metadata & skill->agent reverse lookup: `{catalog_ref}` and `{matrix_ref}`."
    )

    router_md = "\n".join(router_sections) + "\n"
    router_bytes = len(router_md.encode("utf-8"))
    if router_bytes >= 16000:
        print(f"ERROR: Generated AGENTS.md is {router_bytes}B (>= 16,000B limit)!", file=sys.stderr)
        return 1

    router_agents_md.parent.mkdir(parents=True, exist_ok=True)
    router_agents_md.write_text(router_md, encoding="utf-8")
    print(
        f"Merged {catalog['summary']['total_agents']} agents across {total_packs} packs | "
        f"Census ({census_source}): {catalog['summary']['skills_accounted']}/{catalog['summary']['total_census_skills']} | "
        f"AGENTS.md: {router_bytes} bytes (~{estimate_tokens(router_md)} tokens)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
