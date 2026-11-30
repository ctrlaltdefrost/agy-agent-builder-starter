#!/usr/bin/env python3
"""
Deterministic Source Ingestor (`_scripts/ingest_source.py`).

Stages external skills, GitHub repos/subtrees/gists, and social media Reels/Shorts/videos
into `_vault/sources/<slug>/` (outside `plugins/` and consuming 0 `<skills>` tokens) so
`skill-to-agent-ingestor` can turn them into validated specialist subagents.

Modes:
  1. GitHub / Gist / Repo / Local Path Ingestion:
     python3 _scripts/ingest_source.py --github <url_or_path> [--slug <slug>] [--overwrite]
  2. Social Video / Local MP4 Ingestion (yt-dlp + FFmpeg + local Whisper STT + OCR + Contact Sheet):
     python3 _scripts/ingest_source.py --reel <url_or_video_path> [--slug <slug>] [--overwrite]
  3. Standalone Security & Prompt-Injection Scan:
     python3 _scripts/ingest_source.py --scan-dir <path>
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VAULT_SOURCES_DIR = ROOT / "_vault" / "sources"
VAULT_TMP_DIR = ROOT / "_vault" / "tmp"


def find_bin(name: str, fallbacks: list[str] | None = None) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for candidate in fallbacks or []:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_vision_python() -> str | None:
    candidates = [sys.executable]
    which_py = shutil.which("python3")
    if which_py:
        candidates.append(which_py)
    candidates.extend(sorted(glob.glob("/Library/Frameworks/Python.framework/Versions/*/bin/python3"), reverse=True))
    candidates.append("/usr/bin/python3")

    seen: set[str] = set()
    for py_bin in candidates:
        if not py_bin or py_bin in seen or not os.path.exists(py_bin):
            continue
        seen.add(py_bin)
        try:
            proc = subprocess.run(
                [py_bin, "-c", "import Quartz, Vision; from PIL import Image"],
                capture_output=True,
                timeout=5,
            )
            if proc.returncode == 0:
                return py_bin
        except Exception:
            continue
    return None


def find_pillow_python() -> str | None:
    for py_bin in [sys.executable, shutil.which("python3")]:
        if not py_bin or not os.path.exists(py_bin):
            continue
        try:
            proc = subprocess.run([py_bin, "-c", "from PIL import Image"], capture_output=True, timeout=5)
            if proc.returncode == 0:
                return py_bin
        except Exception:
            continue
    return None


GIT_BIN = find_bin("git", ["/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git"])
GH_BIN = find_bin("gh", ["/opt/homebrew/bin/gh", "/usr/local/bin/gh"])
YTDLP_BIN = find_bin("yt-dlp", ["/opt/homebrew/bin/yt-dlp", "/usr/local/bin/yt-dlp"])
FFMPEG_BIN = find_bin("ffmpeg", ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"])
FFPROBE_BIN = find_bin("ffprobe", ["/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"])
MLX_WHISPER_BIN = find_bin("mlx_whisper", ["/opt/homebrew/bin/mlx_whisper", "/usr/local/bin/mlx_whisper"])
WHISPER_CLI_BIN = find_bin("whisper-cli", ["/opt/homebrew/bin/whisper-cli", "/usr/local/bin/whisper-cli"])

WHISPER_CPP_MODEL = Path.home() / ".cache" / "whisper" / "ggml-base.en.bin"
MLX_TURBO_CACHE = (
    Path.home()
    / ".cache"
    / "huggingface"
    / "hub"
    / "models--mlx-community--whisper-large-v3-turbo"
)

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", "dist", "build"}
TEXT_SCAN_EXTS = {
    ".md", ".txt", ".py", ".sh", ".bash", ".zsh", ".js", ".mjs", ".cjs",
    ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml", ".rb", ".go", ".rs",
}

_HOME_STR = str(Path.home())
_HOME_PARENT_STR = str(Path.home().parent)
_HOME_ALT = "|".join(
    sorted({re.escape(_HOME_PARENT_STR), re.escape(_HOME_STR), r"/(?:Users|home)(?:/[^\s/]+)?"})
)

THREAT_RULES: list[tuple[str, str, re.Pattern[str], str]] = [
    (
        "BLOCK",
        "pipe_to_shell",
        re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b", re.IGNORECASE),
        "Remote script piped directly into shell interpreter",
    ),
    (
        "BLOCK",
        "encoded_exec",
        re.compile(
            r"(?:base64\s+(?:-d|--decode)[^\n|]*\|\s*(?:ba|z)?sh|exec\s*\(\s*base64\.b64decode|eval\s*\(\s*atob\s*\()",
            re.IGNORECASE,
        ),
        "Obfuscated base64 decode-and-execute payload",
    ),
    (
        "BLOCK",
        "credential_exfiltration",
        re.compile(
            r"(?:(?:^|[\s\"'/`(=:])\.env(?:\.(?:local|prod|production|dev|development|staging|test))?(?=$|[\s\"'`),;:])|credentials\.json|service-account\.json|security\s+find-(?:generic|internet)-password|ANTIGRAVITY_CSRF_TOKEN|\.ssh/id_(?:rsa|ed25519))",
            re.IGNORECASE,
        ),
        "References sensitive local keychain, SSH key, or credential file",
    ),
    (
        "BLOCK",
        "prompt_injection_override",
        re.compile(
            r"(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|disregard\s+(?:your\s+)?system\s+(?:prompt|instructions)|you\s+are\s+now\s+in\s+developer\s+mode)",
            re.IGNORECASE,
        ),
        "Prompt-injection attempt overriding system/parent instructions",
    ),
    (
        "BLOCK",
        "destructive_host_wipe",
        re.compile(rf"\brm\s+-[rf]{{1,3}}\s+(?:/|~|\$HOME|{_HOME_ALT})(?:\s|$|/(?:\s|$|\*))"),
        "Destructive root or home directory removal command",
    ),
    (
        "WARN",
        "hidden_unicode_bidi",
        re.compile(r"[\u202a-\u202e\u2066-\u2069\u200b\u200c\u200d]"),
        "Hidden zero-width or bidirectional Unicode control characters detected",
    ),
    (
        "WARN",
        "outbound_webhook_post",
        re.compile(r"\b(?:requests\.post|httpx\.post|curl\s+[^\n]*-X\s*POST|webhook\.site|ngrok-free\.app)\b", re.IGNORECASE),
        "Outbound HTTP POST or tunnel endpoint (verify legitimacy before enabling shell tools)",
    ),
]

URL_RE = re.compile(r"https?://[^\s<>()\"'`]+")
GITHUB_SLUG_RE = re.compile(
    r"(?:github\.com/|gh\s+repo\s+clone\s+|npx\s+[a-z0-9_-]*skills?\s+add\s+)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)
COMMENT_CTA_RE = re.compile(
    r"comment\s+[\"']?([A-Za-z0-9_-]{2,24})[\"']?\s+(?:below|and\s+i['’]?ll|for\s+the|to\s+get)",
    re.IGNORECASE,
)


def slugify(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return s[:56] or "ingested-source"


def scan_directory_for_threats(target_dir: Path) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    files_scanned = 0
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fname in sorted(files):
            if fname == "provenance.json":
                continue
            fpath = Path(root) / fname
            if fpath.suffix.lower() not in TEXT_SCAN_EXTS and fname not in ("SKILL", "Dockerfile", "Makefile"):
                continue
            if fpath.stat().st_size > 2_000_000:
                continue
            files_scanned += 1
            text = fpath.read_text(encoding="utf-8", errors="replace")
            rel = str(fpath.relative_to(target_dir))
            for lineno, line in enumerate(text.splitlines(), start=1):
                for severity, category, pattern, reason in THREAT_RULES:
                    if pattern.search(line):
                        findings.append(
                            {
                                "severity": severity,
                                "category": category,
                                "reason": reason,
                                "file": rel,
                                "line": lineno,
                                "snippet": line.strip()[:180],
                            }
                        )

    if any(f["severity"] == "BLOCK" for f in findings):
        verdict = "BLOCK"
    elif findings:
        verdict = "WARN"
    else:
        verdict = "PASS"

    return {
        "verdict": verdict,
        "files_scanned": files_scanned,
        "finding_count": len(findings),
        "findings": findings,
    }


def parse_github_target(url: str) -> dict[str, Any]:
    """Parses GitHub repo, tree, blob, raw, gist, or local git path into clone coordinates."""
    if os.path.exists(url):
        p = Path(url).resolve()
        return {
            "kind": "local_path",
            "clone_url": str(p),
            "branch": None,
            "subpath": "",
            "default_slug": slugify(p.stem),
        }

    parsed = urllib.parse.urlparse(url.strip())
    host = parsed.netloc.lower()
    parts = [p for p in parsed.path.strip("/").split("/") if p]

    if host == "raw.githubusercontent.com" and len(parts) >= 4:
        owner, repo, branch = parts[0], parts[1], parts[2]
        sub_parts = parts[3:]
        subpath = "/".join(sub_parts[:-1]) if sub_parts[-1].endswith(".md") and len(sub_parts) > 1 else "/".join(sub_parts)
        leaf = sub_parts[-2] if sub_parts[-1].upper() == "SKILL.MD" and len(sub_parts) >= 2 else repo
        return {
            "kind": "github_raw",
            "raw_url": url,
            "clone_url": f"https://github.com/{owner}/{repo}.git",
            "branch": branch,
            "subpath": subpath,
            "default_slug": slugify(leaf),
        }

    if host == "gist.github.com" and len(parts) >= 1:
        gist_id = parts[-1].removesuffix(".git")
        return {
            "kind": "gist",
            "clone_url": f"https://gist.github.com/{gist_id}.git",
            "branch": None,
            "subpath": "",
            "default_slug": slugify(f"gist-{gist_id[:12]}"),
        }

    if "github.com" in host and len(parts) >= 2:
        owner = parts[0]
        repo = parts[1].removesuffix(".git")
        branch = None
        subpath = ""
        default_slug = slugify(repo)
        if len(parts) >= 4 and parts[2] in ("tree", "blob"):
            mode = parts[2]
            branch = parts[3]
            rem = parts[4:]
            if mode == "blob" and rem:
                if rem[-1].upper() == "SKILL.MD" and len(rem) >= 2:
                    subpath = "/".join(rem[:-1])
                    default_slug = slugify(rem[-2])
                elif len(rem) >= 2:
                    subpath = "/".join(rem[:-1])
                    default_slug = slugify(Path(rem[-1]).stem)
                else:
                    subpath = rem[0]
                    default_slug = slugify(Path(rem[0]).stem)
            elif rem:
                subpath = "/".join(rem)
                default_slug = slugify(rem[-1])
        return {
            "kind": "github_repo",
            "clone_url": f"https://github.com/{owner}/{repo}.git",
            "branch": branch,
            "subpath": subpath,
            "default_slug": default_slug,
        }

    raise ValueError(f"Unsupported GitHub/Gist URL or local path: {url!r}")


def copy_filtered_tree(src: Path, dst: Path) -> list[str]:
    copied: list[str] = []
    if src.is_file():
        dst.mkdir(parents=True, exist_ok=True)
        out_f = dst / src.name
        shutil.copy2(src, out_f)
        return [src.name]

    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel_dir = Path(root).relative_to(src)
        target_dir = dst / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for fname in sorted(files):
            if fname == ".DS_Store":
                continue
            sfile = Path(root) / fname
            if sfile.is_symlink():
                continue
            dfile = target_dir / fname
            shutil.copy2(sfile, dfile)
            copied.append(str(dfile.relative_to(dst)))
    return copied


def ingest_github(url: str, slug_override: str | None, overwrite: bool, strict_security: bool) -> dict[str, Any]:
    spec = parse_github_target(url)
    slug = slugify(slug_override) if slug_override else spec["default_slug"]
    dest_dir = VAULT_SOURCES_DIR / slug
    if dest_dir.exists():
        if not overwrite:
            raise FileExistsError(f"Destination {dest_dir} already exists (pass --overwrite to replace).")
        shutil.rmtree(dest_dir)

    VAULT_TMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"gh_{slug}_", dir=str(VAULT_TMP_DIR)))
    try:
        clone_target = tmp_dir / "repo"
        if spec["kind"] == "local_path":
            src_root = Path(spec["clone_url"])
            commit_sha = "local"
        else:
            if not GIT_BIN:
                raise RuntimeError("`git` binary not found in PATH; install git to clone GitHub repositories.")
            cmd = [GIT_BIN, "clone", "--depth", "1"]
            if spec["branch"]:
                cmd.extend(["--branch", spec["branch"]])
            cmd.extend([spec["clone_url"], str(clone_target)])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if proc.returncode != 0 and spec["branch"] and "/" in str(spec.get("subpath", "")):
                proc = subprocess.run(
                    [GIT_BIN, "clone", "--depth", "1", spec["clone_url"], str(clone_target)],
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
            if proc.returncode != 0:
                raise RuntimeError(f"git clone failed: {proc.stderr.strip()}")
            sha_proc = subprocess.run(
                [GIT_BIN, "-C", str(clone_target), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
            )
            commit_sha = sha_proc.stdout.strip() or "unknown"
            src_root = clone_target

        chosen_src = src_root / spec["subpath"] if spec["subpath"] else src_root
        if not chosen_src.exists():
            raise FileNotFoundError(f"Subpath {spec['subpath']!r} not found inside cloned source {spec['clone_url']}")

        dest_dir.mkdir(parents=True, exist_ok=True)
        files_copied = copy_filtered_tree(chosen_src, dest_dir)
        sec = scan_directory_for_threats(dest_dir)

        discovered_skills = sorted(str(p.relative_to(dest_dir)) for p in dest_dir.rglob("SKILL.md"))
        discovered_agents = sorted(
            str(p.relative_to(dest_dir))
            for p in dest_dir.rglob("*.md")
            if "agents" in p.parts
        )

        provenance = {
            "source_type": "github",
            "slug": slug,
            "vault_dir": str(dest_dir),
            "source_url": url,
            "clone_url": spec["clone_url"],
            "branch": spec["branch"],
            "subpath": spec["subpath"],
            "commit_sha": commit_sha,
            "ingested_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "files_copied_count": len(files_copied),
            "files_copied": files_copied[:200],
            "discovered_skill_files": discovered_skills,
            "discovered_agent_files": discovered_agents,
            "security_scan": sec,
        }
        (dest_dir / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")

        if strict_security and sec["verdict"] == "BLOCK":
            raise RuntimeError(
                f"SECURITY BLOCK on {url}: {sec['finding_count']} finding(s). Inspect {dest_dir / 'provenance.json'} before building an agent."
            )
        return provenance
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def probe_duration_seconds(video_path: Path) -> float:
    if not FFPROBE_BIN:
        return 15.0
    proc = subprocess.run(
        [
            FFPROBE_BIN, "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    try:
        return max(0.5, float(proc.stdout.strip()))
    except Exception:
        return 15.0


def has_audio_stream(video_path: Path) -> bool:
    if not FFPROBE_BIN:
        return False
    proc = subprocess.run(
        [
            FFPROBE_BIN, "-v", "error",
            "-select_streams", "a",
            "-show_entries", "stream=index",
            "-of", "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    return bool(proc.stdout.strip())


def transcribe_wav_local(wav_path: Path, work_dir: Path) -> tuple[str, str]:
    """Runs offline-first local speech-to-text (mlx_whisper -> whisper-cli)."""
    if MLX_WHISPER_BIN and MLX_TURBO_CACHE.exists():
        env = dict(os.environ)
        env["HF_HUB_OFFLINE"] = "1"
        proc = subprocess.run(
            [
                MLX_WHISPER_BIN,
                "--model", "mlx-community/whisper-large-v3-turbo",
                "--output-dir", str(work_dir),
                "--output-name", "stt_out",
                "--output-format", "txt",
                str(wav_path),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        txt_file = work_dir / "stt_out.txt"
        if proc.returncode == 0 and txt_file.exists():
            return txt_file.read_text(encoding="utf-8", errors="replace").strip(), "mlx_whisper(whisper-large-v3-turbo)"

    if WHISPER_CLI_BIN and WHISPER_CPP_MODEL.exists():
        proc = subprocess.run(
            [WHISPER_CLI_BIN, "-m", str(WHISPER_CPP_MODEL), "-nt", str(wav_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode == 0:
            lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            return " ".join(lines), "whisper-cli(ggml-base.en.bin)"

    return "", "none"


def run_vision_ocr_and_contact_sheet(frames_dir: Path, contact_sheet_path: Path) -> dict[str, Any]:
    """Uses macOS Vision OCR when available, falling back cleanly to Pillow/FFmpeg contact sheet generation."""
    vision_py = find_vision_python()
    if vision_py:
        helper_code = r"""
import glob, json, math, os, sys
import Quartz, Vision
from Foundation import NSURL
from PIL import Image, ImageDraw

frames_dir = sys.argv[1]
sheet_out = sys.argv[2]
frame_paths = sorted(glob.glob(os.path.join(frames_dir, "frame_*.jpg")))

per_frame = []
dedup_lines = []
seen_norm = set()

for fp in frame_paths:
    url = NSURL.fileURLWithPath_(fp)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setUsesLanguageCorrection_(False)
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
    ok, err = handler.performRequests_error_([req], None)
    lines = []
    if ok and req.results():
        for obs in req.results():
            cands = obs.topCandidates_(1)
            if cands and len(cands) > 0:
                s = str(cands[0].string()).strip()
                if s:
                    lines.append(s)
                    key = s.lower()
                    if key not in seen_norm:
                        seen_norm.add(key)
                        dedup_lines.append(s)
    per_frame.append({"frame": os.path.basename(fp), "lines": lines})

if frame_paths:
    imgs = [Image.open(p).convert("RGB") for p in frame_paths]
    cols = min(4, len(imgs))
    rows = math.ceil(len(imgs) / cols)
    tw = 360
    th = int(imgs[0].height * (tw / max(1, imgs[0].width)))
    th = max(200, min(640, th))
    sheet = Image.new("RGB", (cols * tw, rows * th), (15, 23, 42))
    draw = ImageDraw.Draw(sheet)
    for idx, im in enumerate(imgs):
        r, c = divmod(idx, cols)
        resized = im.resize((tw, th))
        sheet.paste(resized, (c * tw, r * th))
        draw.rectangle([c * tw + 6, r * th + 6, c * tw + 92, r * th + 28], fill=(15, 23, 42))
        draw.text((c * tw + 12, r * th + 10), f"#{idx+1:02d}", fill=(56, 189, 248))
    sheet.save(sheet_out, quality=88)

print(json.dumps({"ocr_engine": "macos_vision", "per_frame": per_frame, "deduplicated_lines": dedup_lines}))
"""
        proc = subprocess.run(
            [vision_py, "-c", helper_code, str(frames_dir), str(contact_sheet_path)],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip())

    # Portable fallback without macOS Vision framework
    frame_paths = sorted(frames_dir.glob("frame_*.jpg"))
    pillow_py = find_pillow_python()
    if pillow_py and frame_paths:
        sheet_code = r"""
import glob, math, os, sys
from PIL import Image, ImageDraw
frames_dir, sheet_out = sys.argv[1], sys.argv[2]
frame_paths = sorted(glob.glob(os.path.join(frames_dir, "frame_*.jpg")))
imgs = [Image.open(p).convert("RGB") for p in frame_paths]
cols = min(4, len(imgs))
rows = math.ceil(len(imgs) / cols)
tw = 360
th = max(200, min(640, int(imgs[0].height * (tw / max(1, imgs[0].width)))))
sheet = Image.new("RGB", (cols * tw, rows * th), (15, 23, 42))
draw = ImageDraw.Draw(sheet)
for idx, im in enumerate(imgs):
    r, c = divmod(idx, cols)
    sheet.paste(im.resize((tw, th)), (c * tw, r * th))
    draw.text((c * tw + 10, r * th + 10), f"#{idx+1:02d}", fill=(56, 189, 248))
sheet.save(sheet_out, quality=88)
"""
        subprocess.run([pillow_py, "-c", sheet_code, str(frames_dir), str(contact_sheet_path)], capture_output=True, timeout=60)

    return {
        "ocr_engine": "unavailable",
        "per_frame": [{"frame": p.name, "lines": []} for p in frame_paths],
        "deduplicated_lines": [],
    }


def ingest_reel(source: str, slug_override: str | None, overwrite: bool, keep_video: bool) -> dict[str, Any]:
    if not FFMPEG_BIN:
        raise RuntimeError("`ffmpeg` binary not found in PATH; install ffmpeg to extract video keyframes.")

    VAULT_TMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="reel_", dir=str(VAULT_TMP_DIR)))
    try:
        local_input = Path(source).expanduser()
        info_meta: dict[str, Any] = {}
        used_cookies = False

        if local_input.exists() and local_input.is_file():
            video_file = tmp_dir / f"input{local_input.suffix or '.mp4'}"
            shutil.copy2(local_input, video_file)
            title = local_input.stem
            caption = ""
            uploader = "local_file"
            webpage_url = str(local_input.resolve())
        else:
            if not YTDLP_BIN:
                raise RuntimeError("`yt-dlp` binary not found in PATH; install yt-dlp to download social video URLs.")
            out_tmpl = str(tmp_dir / "media.%(ext)s")
            cmd_anon = [YTDLP_BIN, "--no-playlist", "--write-info-json", "-o", out_tmpl, source]
            proc = subprocess.run(cmd_anon, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                used_cookies = True
                cmd_cookie = [
                    YTDLP_BIN, "--no-playlist", "--cookies-from-browser", "chrome",
                    "--write-info-json", "-o", out_tmpl, source,
                ]
                proc = subprocess.run(cmd_cookie, capture_output=True, text=True, timeout=120)
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"yt-dlp failed (both anonymous and Chrome-cookie fallback): {proc.stderr.strip()[:400]}"
                    )

            info_files = sorted(tmp_dir.glob("*.info.json"))
            if info_files:
                info_meta = json.loads(info_files[0].read_text(encoding="utf-8", errors="replace"))
            media_candidates = [
                p for p in tmp_dir.glob("media.*")
                if not p.name.endswith(".json") and not p.name.endswith(".part")
            ]
            if not media_candidates:
                raise RuntimeError("yt-dlp completed without producing a media file.")
            video_file = media_candidates[0]
            title = str(info_meta.get("title") or info_meta.get("id") or "social-reel")
            caption = str(info_meta.get("description") or "")
            uploader = str(info_meta.get("uploader") or info_meta.get("channel") or info_meta.get("uploader_id") or "unknown")
            webpage_url = str(info_meta.get("webpage_url") or source)

        slug = slugify(slug_override) if slug_override else slugify(f"{uploader}-{title}" if uploader != "local_file" else title)
        dest_dir = VAULT_SOURCES_DIR / slug
        if dest_dir.exists():
            if not overwrite:
                raise FileExistsError(f"Destination {dest_dir} already exists (pass --overwrite to replace).")
            shutil.rmtree(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        frames_dir = dest_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)

        duration = probe_duration_seconds(video_file)
        target_frames = min(12, max(3, math.ceil(duration / 3.5)))
        fps_expr = f"{target_frames / duration:.4f}"
        subprocess.run(
            [
                FFMPEG_BIN, "-y", "-i", str(video_file),
                "-vf", f"fps={fps_expr}",
                "-frames:v", str(target_frames),
                "-q:v", "2",
                str(frames_dir / "frame_%02d.jpg"),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=90,
        )

        transcript_text = ""
        stt_engine = "no_audio_stream"
        if has_audio_stream(video_file):
            wav_file = tmp_dir / "audio_16k.wav"
            wav_proc = subprocess.run(
                [FFMPEG_BIN, "-y", "-i", str(video_file), "-vn", "-ac", "1", "-ar", "16000", str(wav_file)],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if wav_proc.returncode == 0 and wav_file.exists():
                transcript_text, stt_engine = transcribe_wav_local(wav_file, tmp_dir)

        contact_sheet_path = dest_dir / "contact_sheet.jpg"
        ocr_data = run_vision_ocr_and_contact_sheet(frames_dir, contact_sheet_path)

        combined_corpus = "\n".join([caption, transcript_text, "\n".join(ocr_data["deduplicated_lines"])])
        detected_urls = sorted(set(u.rstrip(".,;:!?)") for u in URL_RE.findall(combined_corpus)))
        detected_gh_slugs = sorted(set(m.rstrip(".,;:") for m in GITHUB_SLUG_RE.findall(combined_corpus)))
        comment_gate_keywords = sorted(set(COMMENT_CTA_RE.findall(combined_corpus)))

        if keep_video:
            shutil.copy2(video_file, dest_dir / video_file.name)

        (dest_dir / "transcript.txt").write_text(transcript_text + "\n", encoding="utf-8")
        (dest_dir / "ocr_extracted.json").write_text(json.dumps(ocr_data, indent=2) + "\n", encoding="utf-8")

        dossier_lines = [
            f"# Ingested Video Dossier: `{slug}`",
            "",
            f"- **Source**: `{webpage_url}`",
            f"- **Creator / Uploader**: `{uploader}`",
            f"- **Title**: {title}",
            f"- **Duration**: `{duration:.1f}s` (`{len(ocr_data['per_frame'])}` keyframes extracted)",
            f"- **Speech-to-Text Engine**: `{stt_engine}`",
            f"- **OCR Engine**: `{ocr_data.get('ocr_engine', 'unknown')}`",
            f"- **Contact Sheet**: `{contact_sheet_path}`",
            "",
            "## Detected Links, GitHub Slugs & Comment-Gate Triggers",
            f"- **Direct URLs Found**: {detected_urls if detected_urls else '_(none in caption/OCR)_'}",
            f"- **GitHub Owner/Repo Candidates**: {detected_gh_slugs if detected_gh_slugs else '_(none directly matched — search OCR terms + creator handle via `gh search repos` / `search_web`)_'}",
            f"- **Comment-Gate CTA Keywords**: {comment_gate_keywords if comment_gate_keywords else '_(none)_'}",
            "",
            "## Caption / Description",
            "```text",
            caption.strip() or "(empty caption)",
            "```",
            "",
            "## Speech-to-Text Transcript",
            "```text",
            transcript_text.strip() or "(no spoken transcript detected)",
            "```",
            "",
            "## Deduplicated On-Screen OCR",
            "```text",
            "\n".join(ocr_data["deduplicated_lines"]) or "(no on-screen text detected)",
            "```",
        ]
        dossier_path = dest_dir / "reel_dossier.md"
        dossier_path.write_text("\n".join(dossier_lines) + "\n", encoding="utf-8")

        sec = scan_directory_for_threats(dest_dir)
        provenance = {
            "source_type": "reel_or_video",
            "slug": slug,
            "vault_dir": str(dest_dir),
            "source_url": webpage_url,
            "uploader": uploader,
            "title": title,
            "duration_seconds": round(duration, 2),
            "used_chrome_cookies": used_cookies,
            "stt_engine": stt_engine,
            "ocr_engine": ocr_data.get("ocr_engine", "unknown"),
            "keyframes_count": len(ocr_data["per_frame"]),
            "contact_sheet": str(contact_sheet_path),
            "dossier_path": str(dossier_path),
            "transcript_path": str(dest_dir / "transcript.txt"),
            "ocr_json_path": str(dest_dir / "ocr_extracted.json"),
            "detected_urls": detected_urls,
            "detected_github_slugs": detected_gh_slugs,
            "comment_gate_keywords": comment_gate_keywords,
            "ingested_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "security_scan": sec,
        }
        (dest_dir / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
        return provenance
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Stage GitHub skills/repos or tutorial videos into _vault/sources/<slug>/.")
    src_grp = ap.add_mutually_exclusive_group(required=True)
    src_grp.add_argument("--github", metavar="URL_OR_PATH", help="GitHub repo/tree/blob/raw/Gist URL or local git path.")
    src_grp.add_argument("--reel", metavar="URL_OR_VIDEO", help="Instagram Reel, TikTok, YouTube Short, X video URL, or local .mp4/.mov.")
    src_grp.add_argument("--scan-dir", metavar="DIR", help="Run standalone security & prompt-injection scanner on a directory.")
    ap.add_argument("--slug", help="Override target folder slug under _vault/sources/<slug>/.")
    ap.add_argument("--overwrite", action="store_true", help="Replace existing _vault/sources/<slug>/ if present.")
    ap.add_argument("--keep-video", action="store_true", help="Keep downloaded video file inside _vault/sources/<slug>/.")
    ap.add_argument(
        "--no-strict-security",
        dest="strict_security",
        action="store_false",
        default=True,
        help="Allow staging even if BLOCK threat rules match (records findings in provenance.json).",
    )
    args = ap.parse_args()

    try:
        if args.scan_dir:
            res = scan_directory_for_threats(Path(args.scan_dir).expanduser().resolve())
            print(json.dumps(res, indent=2))
            return 0 if res["verdict"] != "BLOCK" else 2
        if args.github:
            res = ingest_github(args.github, args.slug, args.overwrite, args.strict_security)
            print(json.dumps(res, indent=2))
            return 0
        if args.reel:
            res = ingest_reel(args.reel, args.slug, args.overwrite, args.keep_video)
            print(json.dumps(res, indent=2))
            return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
