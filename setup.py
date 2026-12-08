#!/usr/bin/env python3
"""Threadline one-step installer (Windows, macOS, Linux).

    python setup.py            # interactive: asks for API keys and before large downloads
    python setup.py --yes      # non-interactive: accept defaults, skip key prompts, download the embedding model

One click, no Python needed:  Windows "Install Threadline.cmd" | macOS "Install Threadline.command" | Linux ./install.sh
(or, without a copy:  curl -fsSL https://raw.githubusercontent.com/th3hack3rwiz/Threadline/main/install.sh | bash)

What it does:
  1. installs uv (Python package manager) if missing; uv installs Python 3.12 + all Python dependencies (uv.lock)
  2. builds the dashboard with Node.js; if Node 20.19+ is missing it uses winget / Homebrew, otherwise a private copy
     of the official Node.js LTS in .tools/node (checksum-verified, no admin rights, nothing installed system-wide)
  3. creates .env from .env.example and asks for your API keys (all optional - demo mode needs none)
  4. checks Ollama (offers to install it on macOS / Linux) and the bge-m3 embedding model (~1.2 GB; optional,
     TF-IDF similarity is used without it)
  5. shortcuts: Windows desktop shortcuts, macOS Desktop launchers, Linux applications-menu entries
     ("Threadline" and "Threadline (phone access)")

This file is an installer script, not a packaging script: the package itself is defined in pyproject.toml.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"
IS_MAC = platform.system() == "Darwin"
NODE_DIR = ROOT / ".tools" / "node"                 # private Node.js (only when no suitable system Node exists)
NODE_MIN = ((20, 19), (22, 12))                      # Vite 7: Node 20.19+ or 22.12+
NODE_ERRORS: list[str] = []                          # why a Node.js candidate could not run (shown on failure)


# ---------------------------------------------------------------------------------------------------- helpers
def say(msg: str, kind: str = "info") -> None:
    colours = {"step": "\033[96m", "ok": "\033[92m", "warn": "\033[93m", "err": "\033[91m", "info": ""}
    end = "\033[0m" if kind != "info" else ""
    if IS_WIN:
        os.system("")          # enables ANSI colours in the Windows console
    print(f"{colours[kind]}{msg}{end}", flush=True)


def run(cmd: list[str], cwd: Path = ROOT, check: bool = True) -> int:
    say("  $ " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=cwd, shell=False)
    if check and r.returncode:
        say(f"Command failed (exit {r.returncode}): {' '.join(cmd)}", "err")
        sys.exit(r.returncode)
    return r.returncode


def refresh_path() -> None:
    """Pick up tools installed during this run (winget / installers update the registry PATH, not ours)."""
    # Our private Node.js wins; everything else is only APPENDED, without duplicates: a doubled PATH can exceed
    # cmd.exe's 8191-character limit, and then npm's scripts cannot find node any more.
    first = [NODE_DIR if IS_WIN else NODE_DIR / "bin"]
    later: list = [Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin"]
    if IS_MAC:
        later += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    if IS_WIN:
        try:
            import winreg
            for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                              (winreg.HKEY_CURRENT_USER, "Environment")):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        later += os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]).split(os.pathsep)
                except OSError:
                    pass
        except ImportError:
            pass
        later += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"]
    entries = [str(p) for p in first if p.is_dir()] + os.environ.get("PATH", "").split(os.pathsep)
    entries += [str(p) for p in later if str(p).strip() and Path(p).is_dir()]
    merged, seen = [], set()
    for p in entries:
        key = os.path.normcase(os.path.normpath(p)).rstrip("\\/") if p.strip() else ""
        if key and key not in seen:
            seen.add(key)
            merged.append(p)
    os.environ["PATH"] = os.pathsep.join(merged)


def ask(question: str, default: bool, assume_yes: bool) -> bool:
    if assume_yes or not sys.stdin.isatty():
        return default
    hint = "[Y/n]" if default else "[y/N]"
    answer = input(f"{question} {hint} ").strip().lower()
    return default if not answer else answer.startswith("y")


# ---------------------------------------------------------------------------------------------------- steps
def ensure_uv() -> list[str]:
    """Command prefix that runs uv."""
    if shutil.which("uv"):
        return ["uv"]
    say("uv not found - installing it ...", "warn")
    if IS_WIN:
        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             "irm https://astral.sh/uv/install.ps1 | iex"], check=False)
    elif shutil.which("curl") or shutil.which("wget"):
        get = "curl -LsSf" if shutil.which("curl") else "wget -qO-"
        run(["sh", "-c", f"{get} https://astral.sh/uv/install.sh | sh"], check=False)
    refresh_path()
    if shutil.which("uv"):
        return ["uv"]
    # last resort (may be refused on Linux distributions that protect the system Python, PEP 668)
    if run([sys.executable, "-m", "pip", "install", "--user", "--upgrade", "uv"], check=False) == 0:
        return [sys.executable, "-m", "uv"]
    say("uv could not be installed. Install it from https://docs.astral.sh/uv/ and run this script again.", "err")
    sys.exit(1)


def python_env(uv: list[str]) -> None:
    say("\n1/5  Python 3.12 + dependencies (uv) ...", "step")
    run(uv + ["python", "install", "3.12"])
    run(uv + ["sync"])
    (ROOT / ".venv" / ".threadline-synced").touch()       # the launchers re-sync only when uv.lock changes later
    say("     Python environment ready (.venv)", "ok")


def node_version(npm: str) -> tuple[int, int] | None:
    node = Path(npm).with_name("node.exe" if IS_WIN else "node")
    exe = str(node) if node.exists() else shutil.which("node")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
        major, minor = r.stdout.strip().lstrip("v").split(".")[:2]
        return int(major), int(minor)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        detail = (r.stderr.strip() if "r" in locals() and r.stderr else "") or str(e)
        NODE_ERRORS.append(f"{exe}: {detail}")
        return None


def node_ok(npm: str | None) -> bool:
    v = node_version(npm) if npm else None
    if not v:
        return False
    return v[0] > NODE_MIN[-1][0] or any(v[0] == major and v[1] >= minor for major, minor in NODE_MIN)


def download(url: str, timeout: int = 60) -> bytes:
    """HTTPS download; falls back to curl / wget when this Python cannot verify certificates on its own."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read()
    except Exception as first:
        for tool in (["curl", "-fsSL", "--max-time", str(timeout)], ["wget", "-qO-", f"--timeout={timeout}"]):
            if shutil.which(tool[0]):
                r = subprocess.run(tool + [url], capture_output=True)
                if r.returncode == 0:
                    return r.stdout
        raise first


def private_node() -> str | None:
    """Official Node.js LTS from nodejs.org into .tools/node: checksum-verified, no admin rights, removable."""
    system = {"Linux": "linux", "Darwin": "darwin", "Windows": "win"}.get(platform.system())
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
    if not system or not arch:
        say(f"     no official Node.js build for {platform.system()} {platform.machine()}", "warn")
        return None
    try:
        releases = json.loads(download("https://nodejs.org/dist/index.json"))
        version = next(rel["version"] for rel in releases if rel.get("lts"))          # newest LTS comes first
        name = f"node-{version}-{system}-{arch}." + ("zip" if IS_WIN else "tar.gz")
        base = f"https://nodejs.org/dist/{version}/"
        sums = dict(reversed(line.split()) for line in download(base + "SHASUMS256.txt").decode().splitlines()
                    if len(line.split()) == 2)
        if name not in sums:
            say(f"     nodejs.org has no {name}", "warn")
            return None
        say(f"     downloading Node.js {version} ({system}-{arch}) from nodejs.org ...")
        tools = NODE_DIR.parent
        tools.mkdir(exist_ok=True)
        # short folder names: npm's deepest files would exceed Windows' 260-character path limit in a temp dir
        archive, out = tools / ("_node.zip" if IS_WIN else "_node.tar.gz"), tools / "_x"
        try:
            archive.write_bytes(download(base + name, timeout=600))
            if hashlib.sha256(archive.read_bytes()).hexdigest() != sums[name]:
                say("     Node.js download failed its checksum - not used", "err")
                return None
            shutil.rmtree(out, ignore_errors=True)
            if IS_WIN:
                with zipfile.ZipFile(archive) as z:
                    z.extractall(out)
            else:
                with tarfile.open(archive) as t:
                    if hasattr(tarfile, "data_filter"):
                        t.extractall(out, filter="data")
                    else:
                        t.extractall(out)
            if NODE_DIR.exists():
                shutil.rmtree(NODE_DIR)
            next(out.iterdir()).rename(NODE_DIR)
        finally:
            archive.unlink(missing_ok=True)
            shutil.rmtree(out, ignore_errors=True)
    except Exception as e:                       # network, disk ... -> the caller explains the manual route
        say(f"     could not set up Node.js automatically: {e}", "warn")
        return None
    refresh_path()
    npm = NODE_DIR / ("npm.cmd" if IS_WIN else "bin/npm")
    return str(npm) if npm.exists() else None


# system packages that provide a shared library Node.js needs (minimal Linux installs and containers lack libatomic)
LIB_PACKAGES = {
    "apt-get": {"libatomic.so": "libatomic1", "libstdc++.so": "libstdc++6", "libgcc_s.so": "libgcc-s1"},
    "dnf": {"libatomic.so": "libatomic", "libstdc++.so": "libstdc++", "libgcc_s.so": "libgcc"},
    "yum": {"libatomic.so": "libatomic", "libstdc++.so": "libstdc++", "libgcc_s.so": "libgcc"},
    "zypper": {"libatomic.so": "libatomic1", "libstdc++.so": "libstdc++6", "libgcc_s.so": "libgcc_s1"},
    "pacman": {"libatomic.so": "gcc-libs", "libstdc++.so": "gcc-libs", "libgcc_s.so": "gcc-libs"},
}


def install_missing_libs(assume_yes: bool) -> bool:
    """Linux: Node.js failed with 'error while loading shared libraries: X' -> install X's package. True if done."""
    if IS_WIN or IS_MAC or not NODE_ERRORS:
        return False
    missing = sorted(set(re.findall(r"(lib[\w+-]+\.so)[.\d]*: cannot open shared object", NODE_ERRORS[-1])))
    manager = next((m for m in LIB_PACKAGES if shutil.which(m)), None)
    if not missing or not manager:
        return False
    packages = sorted({LIB_PACKAGES[manager].get(lib, "") for lib in missing} - {""})
    if not packages:
        return False
    root = hasattr(os, "geteuid") and os.geteuid() == 0
    prefix = [] if root else (["sudo"] if shutil.which("sudo") else None)
    install = {"apt-get": ["apt-get", "install", "-y"], "dnf": ["dnf", "install", "-y"], "yum": ["yum", "install", "-y"],
               "zypper": ["zypper", "--non-interactive", "install"], "pacman": ["pacman", "-S", "--noconfirm"]}[manager]
    command = " ".join(["sudo"] * (not root) + install + packages)
    say(f"     Node.js needs {', '.join(missing)} (system package {', '.join(packages)}).", "warn")
    # without a terminal, sudo could not ask for a password: only root installs automatically then
    if prefix is None or not (root or sys.stdin.isatty()) or not ask(f"     Install it now ({command})?", True,
                                                                      assume_yes and root):
        say(f"     Install it with:  {command}   then run this installer again.", "warn")
        return False
    if manager == "apt-get":
        run(prefix + ["apt-get", "update", "-qq"], check=False)
    run(prefix + install + packages, check=False)
    NODE_ERRORS.clear()
    return True


def ensure_node(assume_yes: bool) -> str:
    refresh_path()
    npm = shutil.which("npm")
    if npm and node_ok(npm):
        return npm
    if npm:
        v = node_version(npm)
        say(f"Node.js {'.'.join(map(str, v)) if v else '(unknown version)'} is too old for the dashboard build "
            f"(needs 20.19+ or 22.12+).", "warn")
    else:
        say("Node.js (npm) not found - it is needed to build the dashboard.", "warn")
    if not ask("Set up Node.js LTS now?", True, assume_yes):
        say("Please install Node.js 22 LTS from https://nodejs.org and run this script again.", "err")
        sys.exit(1)
    if IS_WIN and shutil.which("winget"):
        run(["winget", "install", "--id", "OpenJS.NodeJS.LTS", "-e", "--silent",
             "--accept-package-agreements", "--accept-source-agreements"], check=False)
    elif IS_MAC and shutil.which("brew"):
        run(["brew", "install", "node"], check=False)
    refresh_path()
    npm = shutil.which("npm")
    if not (npm and node_ok(npm)):
        npm = private_node()
    if npm and not node_ok(npm) and install_missing_libs(assume_yes):
        npm = npm if node_ok(npm) else None
    if not (npm and node_ok(npm)):
        for err in NODE_ERRORS[-3:]:
            say(f"     {err}", "warn")
        say("Please install Node.js 22 LTS from https://nodejs.org and run this script again.", "err")
        sys.exit(1)
    return npm


def dashboard(assume_yes: bool) -> None:
    say("\n2/5  Dashboard (React) build ...", "step")
    npm = ensure_node(assume_yes)
    web = ROOT / "web"
    if (web / "package-lock.json").exists():
        run([npm, "ci", "--no-audit", "--no-fund"], cwd=web)
    else:
        run([npm, "install", "--no-audit", "--no-fund"], cwd=web)
    run([npm, "run", "build"], cwd=web)
    say("     Dashboard built (web/dist)", "ok")


KEYS = [
    ("NVIDIA_API_KEY", "NVIDIA API key (AI for titles, claims, evidence judging) - free at https://build.nvidia.com"),
    ("YOUTUBE_API_KEY", "YouTube Data API v3 key (Google Cloud console)"),
    ("FACTCHECK_API_KEY", "Google Fact Check Tools API key (optional; can be the same Google key)"),
    ("TELEGRAM_API_ID", "Telegram API id (https://my.telegram.org -> API development tools)"),
    ("TELEGRAM_API_HASH", "Telegram API hash"),
    ("TELEGRAM_PHONE", "Telegram collector account phone, international format (+...)"),
]


def default_session_path() -> str:
    if IS_WIN:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return str(base / "SOCMINT" / "telegram" / "collector.session")


def configure(assume_yes: bool) -> None:
    say("\n3/5  Configuration (.env) ...", "step")
    env, example = ROOT / ".env", ROOT / ".env.example"
    if env.exists():
        say("     .env already exists - left unchanged (edit it to add or change keys)", "ok")
        return
    lines = example.read_text(encoding="utf-8").splitlines()
    values = {"TELEGRAM_SESSION_PATH": default_session_path()}
    if not assume_yes and sys.stdin.isatty():
        say("     Enter your API keys (press Enter to skip any - the synthetic demo works without keys).")
        for name, label in KEYS:
            v = input(f"     {label}\n     {name} = ").strip()
            if v:
                values[name] = v
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        out.append(f"{key}={values[key]}" if key in values and "=" in line and not line.lstrip().startswith("#")
                   else line)
    env.write_text("\n".join(out) + "\n", encoding="utf-8")
    say("     Created .env (never commit it; it is in .gitignore)", "ok")


def local_ai(assume_yes: bool) -> None:
    say("\n4/5  Local embedding model (optional) ...", "step")
    refresh_path()
    ollama = shutil.which("ollama")
    if not ollama and not IS_WIN and not IS_MAC and shutil.which("curl") and not assume_yes and sys.stdin.isatty():
        # Linux: the official script installs Ollama as a system service (it asks for your sudo password)
        if ask("     Ollama (runs the embedding model locally) is not installed. Install it now with the official "
               "script from ollama.com? (needs sudo)", False, assume_yes):
            run(["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"], check=False)
            refresh_path()
            ollama = shutil.which("ollama")
    if not ollama:
        say("     Ollama not found. Threadline will use TF-IDF similarity instead of embeddings.\n"
            "     For better cross-language narratives install Ollama (https://ollama.com/download) and run:\n"
            "     ollama pull bge-m3", "warn")
        return
    listed = subprocess.run([ollama, "list"], capture_output=True, text=True)
    if listed.returncode and not IS_WIN:
        # not running: start the server in its own session (it keeps running after this installer ends)
        mac_app = Path("/Applications/Ollama.app")
        if IS_MAC and mac_app.exists():
            subprocess.call(["open", "-g", str(mac_app)])
        else:
            subprocess.Popen([ollama, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        for _ in range(30):
            listed = subprocess.run([ollama, "list"], capture_output=True, text=True)
            if not listed.returncode:
                break
            time.sleep(1)
    if listed.returncode:
        say("     Ollama is installed but not running - start the Ollama app, then run: ollama pull bge-m3", "warn")
        return
    if "bge-m3" in listed.stdout:
        say("     bge-m3 already installed", "ok")
    elif ask("     Download the bge-m3 embedding model now (~1.2 GB)?", True, assume_yes):
        run([ollama, "pull", "bge-m3"], check=False)
    else:
        say("     Skipped. Later: ollama pull bge-m3", "warn")


def shortcuts(assume_yes: bool) -> None:
    say("\n5/5  Shortcuts ...", "step")
    for script in ("install.sh", "start.sh", "Install Threadline.command", "Start Threadline.command"):
        p = ROOT / script                   # a downloaded zip can lose the executable bit
        if not IS_WIN and p.exists():
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if IS_WIN:
        if ask("     Create desktop shortcuts 'Threadline' and 'Threadline (phone access)'?", True, assume_yes):
            run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(ROOT / "scripts" / "start.ps1"), "-CreateShortcut", "-NoBrowser", "-SkipAI"], check=False)
    elif IS_MAC:
        if ask("     Put 'Threadline' and 'Threadline (phone access)' launchers on the Desktop?", True, assume_yes):
            mac_launchers()
    elif ask("     Add 'Threadline' and 'Threadline (phone access)' to the applications menu?", True, assume_yes):
        linux_launchers()


def _sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def mac_launchers() -> None:
    """Double-clickable .command files on the Desktop (Terminal opens, close it to stop Threadline)."""
    desktop = Path.home() / "Desktop"
    start = _sh_quote(str(ROOT / "start.sh"))
    try:
        for name, extra in (("Threadline", ""), ("Threadline (phone access)", " --lan")):
            f = desktop / f"{name}.command"
            f.write_text(f"#!/bin/bash\nexec bash {start}{extra}\n", encoding="utf-8")
            f.chmod(0o755)
        say(f"     Desktop launchers created in {desktop}", "ok")
    except OSError as e:   # e.g. Terminal was not allowed to access the Desktop folder
        say(f"     could not write to {desktop} ({e}). Double-click 'Start Threadline.command' in {ROOT} instead.",
            "warn")


def _desktop_quote(s: str) -> str:
    """Quote one argument for the Exec= key of a .desktop file (freedesktop Desktop Entry spec)."""
    for ch in ("\\", '"', "`", "$"):
        s = s.replace(ch, "\\" + ch)
    return '"' + s.replace("%", "%%") + '"'


def linux_launchers() -> None:
    """Applications-menu entries (and Desktop icons when a Desktop folder exists) that open a terminal."""
    apps = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "applications"
    desktop = None
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=10).stdout.strip()
        desktop = Path(out) if out and Path(out) != Path.home() and Path(out).is_dir() else None
    except (OSError, subprocess.SubprocessError):
        pass
    if desktop is None and (Path.home() / "Desktop").is_dir():
        desktop = Path.home() / "Desktop"
    made = []
    try:
        apps.mkdir(parents=True, exist_ok=True)
        for file, name, extra in (("threadline.desktop", "Threadline", ""),
                                  ("threadline-lan.desktop", "Threadline (phone access)", " --lan")):
            entry = ("[Desktop Entry]\nType=Application\nVersion=1.0\n"
                     f"Name={name}\nComment=Narrative & influence intelligence for Telegram and YouTube\n"
                     f"Exec=bash {_desktop_quote(str(ROOT / 'start.sh'))}{extra}\n"
                     f"Path={ROOT}\nIcon={ROOT / 'scripts' / 'threadline.svg'}\n"
                     "Terminal=true\nCategories=Network;Utility;\n")
            for folder in [apps] + ([desktop] if desktop else []):
                f = folder / file
                f.write_text(entry, encoding="utf-8")
                f.chmod(0o755)
                made.append(f)
                if folder == desktop and shutil.which("gio"):   # GNOME: allow launching without a prompt
                    subprocess.run(["gio", "set", str(f), "metadata::trusted", "true"], capture_output=True)
        say("     Created: " + ", ".join(str(f) for f in made), "ok")
    except OSError as e:
        say(f"     could not create menu entries ({e}). Start Threadline with: {ROOT / 'start.sh'}", "warn")


def main() -> None:
    ap = argparse.ArgumentParser(description="Install everything Threadline needs.")
    ap.add_argument("--yes", "-y", action="store_true", help="non-interactive: accept all defaults")
    ap.add_argument("--skip-ui", action="store_true", help="do not build the dashboard")
    ap.add_argument("--skip-ai", action="store_true", help="do not check Ollama / the embedding model")
    args, _ = ap.parse_known_args()
    if sys.version_info < (3, 9):
        say("This installer needs Python 3.9+ to run (Threadline itself runs on a uv-managed Python 3.12).", "err")
        sys.exit(1)
    say("Threadline installer  -  " + str(ROOT), "step")
    refresh_path()
    uv = ensure_uv()
    python_env(uv)
    if not args.skip_ui:
        dashboard(args.yes)
    configure(args.yes)
    if not args.skip_ai:
        local_ai(args.yes)
    shortcuts(args.yes)
    say("\nDone. Start Threadline:", "ok")
    if IS_WIN:
        say("  double-click 'Start Threadline.cmd' (or the desktop shortcut)  ->  http://localhost:8000")
    elif IS_MAC:
        say("  double-click 'Threadline' on the Desktop (or 'Start Threadline.command' here)  ->  http://localhost:8000")
        say(f"  from a terminal:  {ROOT / 'start.sh'}")
    else:
        say("  open 'Threadline' from the applications menu, or run:  " + str(ROOT / "start.sh"))
        say("  ->  http://localhost:8000")
    say("  Try it without any keys:  uv run socmint demo --no-llm   (builds the synthetic demo investigation)")


if __name__ == "__main__":
    main()
