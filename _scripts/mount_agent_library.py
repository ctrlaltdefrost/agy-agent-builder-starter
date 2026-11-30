#!/usr/bin/env python3
"""
Safe Global Mount / Unmount & Budget Optimizer (`_scripts/mount_agent_library.py`).

Capabilities:
1. Atomically mounts `<repo>/plugins` via `$HOME/.gemini/config/plugins.json` (zero symlinks).
2. Optionally sets `"enabled": false` on specified legacy pure-skill plugins in
   `$HOME/.gemini/config/config.json` via `--disable-plugin <name>` (repeatable),
   preserving mode `0600` and keeping `"swarm"` enabled if present.
3. Saves timestamped `0600` backups (`plugins.json.bak`, `config.json.bak`,
   `backup_meta.json`) inside `_backups/<timestamp>/` so `--restore` reverts cleanly.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LIBRARY_PLUGINS_PATH = str(ROOT / "plugins")
INVENTORY_DIR = ROOT / "_inventory"
BACKUPS_DIR = ROOT / "_backups"
VALIDATOR_SCRIPT = ROOT / "_scripts" / "validate_all.py"
TARGET_PLUGINS_JSON = Path.home() / ".gemini" / "config" / "plugins.json"
TARGET_CONFIG_JSON = Path.home() / ".gemini" / "config" / "config.json"


def load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def build_merged_plugins_manifest(existing: dict[str, Any] | None, exclude_packs: list[str]) -> dict[str, Any]:
    base = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    entries = list(base.get("entries", []))
    updated = False
    new_entry: dict[str, Any] = {"path": LIBRARY_PLUGINS_PATH}
    if exclude_packs:
        new_entry["exclude"] = sorted(set(exclude_packs))

    for i, item in enumerate(entries):
        if isinstance(item, dict) and item.get("path") == LIBRARY_PLUGINS_PATH:
            entries[i] = new_entry
            updated = True
            break
    if not updated:
        entries.append(new_entry)
    base["entries"] = entries
    return base


def build_updated_config_json(existing_cfg: dict[str, Any], disable_plugins: list[str]) -> tuple[dict[str, Any], list[str]]:
    updated_cfg = copy.deepcopy(existing_cfg)
    plugins_map = updated_cfg.setdefault("plugins", {})
    toggled: list[str] = []
    for pdir in sorted(set(disable_plugins)):
        entry = dict(plugins_map.get(pdir, {}))
        prev = entry.get("enabled", True)
        entry["enabled"] = False
        plugins_map[pdir] = entry
        if prev is not False:
            toggled.append(pdir)
    if "swarm" in plugins_map and isinstance(plugins_map["swarm"], dict):
        plugins_map["swarm"]["enabled"] = True
    return updated_cfg, toggled


def write_atomic_json(target: Path, payload: dict[str, Any], mode_octal: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    raw = json.dumps(payload, indent=2) + "\n"
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode_octal)
    try:
        os.write(fd, raw.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp_path, mode_octal)
    os.replace(tmp_path, target)


def run_precheck() -> bool:
    cmd = [sys.executable, str(VALIDATOR_SCRIPT)]
    if (INVENTORY_DIR / "skills_and_agents_census.json").exists():
        cmd.append("--full-census")
    elif (INVENTORY_DIR / "skills_and_agents_census.example.json").exists():
        cmd.append("--example-census")

    proc = subprocess.run(cmd, capture_output=True, text=True)
    print(proc.stdout.rstrip())
    if proc.returncode != 0:
        print(proc.stderr, file=sys.stderr)
        return False
    return True


def cmd_status(disable_plugins: list[str]) -> int:
    existing = load_json_if_exists(TARGET_PLUGINS_JSON)
    mounted = False
    if existing:
        for item in existing.get("entries", []):
            if isinstance(item, dict) and item.get("path") == LIBRARY_PLUGINS_PATH:
                mounted = True
                break
    cfg = load_json_if_exists(TARGET_CONFIG_JSON) or {}
    pmap = cfg.get("plugins", {})
    disabled_all = sorted(k for k, v in pmap.items() if isinstance(v, dict) and v.get("enabled") is False)

    print(f"Target manifest        : {TARGET_PLUGINS_JSON}")
    print(f"Manifest exists        : {TARGET_PLUGINS_JSON.exists()}")
    print(f"Library plugins path   : {LIBRARY_PLUGINS_PATH}")
    print(f"Library mounted        : {mounted}")
    print(f"Disabled plugins count : {len(disabled_all)}")
    if disable_plugins:
        checked = {p: pmap.get(p, {}).get("enabled") for p in sorted(set(disable_plugins))}
        print(f"Requested plugins state: {checked}")
    if existing is not None:
        print("Current plugins.json   :")
        print(json.dumps(existing, indent=2))
    backups = sorted(BACKUPS_DIR.glob("*")) if BACKUPS_DIR.exists() else []
    print(f"Saved backups          : {len(backups)}")
    for b in backups[-5:]:
        print(f"  - {b}")
    return 0


def cmd_dry_run(exclude_packs: list[str], disable_plugins: list[str]) -> int:
    print("=== DRY RUN (NO FILES IN ~/.gemini MODIFIED) ===")
    ok = run_precheck()
    existing_p = load_json_if_exists(TARGET_PLUGINS_JSON)
    proposed_p = build_merged_plugins_manifest(existing_p, exclude_packs)
    print(f"\nTarget file: {TARGET_PLUGINS_JSON} (currently exists={existing_p is not None})")
    print("Proposed plugins.json content:")
    print(json.dumps(proposed_p, indent=2))

    if disable_plugins:
        if TARGET_CONFIG_JSON.exists():
            cfg = load_json_if_exists(TARGET_CONFIG_JSON) or {}
            _, toggled = build_updated_config_json(cfg, disable_plugins)
            print(f"\nConfig update (`--disable-plugin`): would set enabled=false on {len(toggled)} plugin(s): {toggled}")
        else:
            print(f"\nConfig update (`--disable-plugin`): {TARGET_CONFIG_JSON} does not exist yet; skipping.")

    if not ok:
        print("\nWARNING: Pre-flight validation reported issues above; fix before running --apply.", file=sys.stderr)
        return 1
    print("\nPre-flight validation PASSED.")
    return 0


def cmd_apply(exclude_packs: list[str], disable_plugins: list[str]) -> int:
    if not run_precheck():
        print("ABORTING --apply: validation failed.", file=sys.stderr)
        return 1

    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = BACKUPS_DIR / ts
    bdir.mkdir(parents=True, exist_ok=True)
    os.chmod(bdir, 0o700)

    existing_p = load_json_if_exists(TARGET_PLUGINS_JSON)
    cfg_existed = TARGET_CONFIG_JSON.exists()
    should_update_cfg = bool(disable_plugins and cfg_existed)

    meta = {
        "timestamp": ts,
        "plugins_json_target": str(TARGET_PLUGINS_JSON),
        "plugins_json_existed_before": TARGET_PLUGINS_JSON.exists(),
        "config_json_target": str(TARGET_CONFIG_JSON),
        "config_json_existed_before": cfg_existed,
        "disable_plugins_requested": sorted(set(disable_plugins)),
        "config_json_modified": should_update_cfg,
    }

    if TARGET_PLUGINS_JSON.exists():
        bak_p = bdir / "plugins.json.bak"
        shutil.copy2(TARGET_PLUGINS_JSON, bak_p)
        os.chmod(bak_p, 0o600)

    if cfg_existed:
        bak_c = bdir / "config.json.bak"
        shutil.copy2(TARGET_CONFIG_JSON, bak_c)
        os.chmod(bak_c, 0o600)

    meta_path = bdir / "backup_meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    os.chmod(meta_path, 0o600)

    proposed_p = build_merged_plugins_manifest(existing_p, exclude_packs)
    write_atomic_json(TARGET_PLUGINS_JSON, proposed_p, 0o644)

    toggled: list[str] = []
    if should_update_cfg:
        orig_mode = stat.S_IMODE(TARGET_CONFIG_JSON.stat().st_mode) or 0o600
        existing_cfg = load_json_if_exists(TARGET_CONFIG_JSON) or {}
        updated_cfg, toggled = build_updated_config_json(existing_cfg, disable_plugins)
        write_atomic_json(TARGET_CONFIG_JSON, updated_cfg, orig_mode)

    print(f"\nBackup saved to        : {bdir}")
    print(f"Mounted plugins.json   : {TARGET_PLUGINS_JSON} ({len(proposed_p.get('entries', []))} entry)")
    if should_update_cfg:
        print(f"Disabled legacy plugins: {toggled} in {TARGET_CONFIG_JSON} (mode 0600 preserved)")
    print("Global specialist agent library + Always-On Router are now mounted.")
    return 0


def cmd_restore(backup_arg: str | None) -> int:
    if not BACKUPS_DIR.exists():
        print("No _backups directory found.", file=sys.stderr)
        return 1
    if backup_arg:
        bdir = Path(backup_arg)
    else:
        candidates = sorted([p for p in BACKUPS_DIR.iterdir() if p.is_dir()])
        if not candidates:
            print("No backups available to restore.", file=sys.stderr)
            return 1
        bdir = candidates[-1]

    meta_path = bdir / "backup_meta.json"
    if not meta_path.exists():
        print(f"Invalid backup directory (missing backup_meta.json): {bdir}", file=sys.stderr)
        return 1

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("plugins_json_existed_before"):
        bak_p = bdir / "plugins.json.bak"
        shutil.copy2(bak_p, TARGET_PLUGINS_JSON)
        print(f"Restored {TARGET_PLUGINS_JSON} from {bak_p}")
    else:
        if TARGET_PLUGINS_JSON.exists():
            TARGET_PLUGINS_JSON.unlink()
        print(f"Removed {TARGET_PLUGINS_JSON} (did not exist prior to backup {bdir.name})")

    if meta.get("config_json_existed_before") and (bdir / "config.json.bak").exists():
        bak_c = bdir / "config.json.bak"
        tmp_c = TARGET_CONFIG_JSON.with_name(f".{TARGET_CONFIG_JSON.name}.restore.{os.getpid()}")
        shutil.copy2(bak_c, tmp_c)
        os.chmod(tmp_c, 0o600)
        os.replace(tmp_c, TARGET_CONFIG_JSON)
        print(f"Restored {TARGET_CONFIG_JSON} (mode 0600) from {bak_c}")

    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Safely mount plugins/ via ~/.gemini/config/plugins.json with atomic backups."
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview mount plan without modifying ~/.gemini (default).")
    mode.add_argument("--status", action="store_true", help="Inspect current mount state and saved backups.")
    mode.add_argument("--apply", action="store_true", help="Validate, back up, and mount plugins.json atomically.")
    mode.add_argument("--restore", nargs="?", const="", metavar="BACKUP_DIR", help="Restore plugins.json and config.json from backup.")
    ap.add_argument("--exclude-pack", action="append", default=[], help="Optional pack folder name(s) to exclude in plugins.json.")
    ap.add_argument(
        "--disable-plugin",
        action="append",
        default=[],
        help="Optional legacy pure-skill plugin name to mark enabled=false in config.json (repeatable).",
    )
    args = ap.parse_args()

    if args.status:
        return cmd_status(args.disable_plugin)
    if args.apply:
        return cmd_apply(args.exclude_pack, args.disable_plugin)
    if args.restore is not None:
        return cmd_restore(args.restore or None)
    return cmd_dry_run(args.exclude_pack, args.disable_plugin)


if __name__ == "__main__":
    sys.exit(main())
