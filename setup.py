#!/usr/bin/env python3
"""Threadline one-step installer (Windows, macOS, Linux).

    python setup.py            # interactive: asks for API keys and before large downloads
    python setup.py --yes      # non-interactive: accept defaults, skip key prompts, download the embedding model

On Windows you can simply double-click "Install Threadline.cmd" (it also works on a machine without Python).

What it does:
  1. installs uv (Python package manager) if missing; uv installs Python 3.12 + all Python dependencies (uv.lock)
  2. installs the dashboard's Node.js packages and builds the web UI (installs Node.js LTS via winget/brew if missing)
  3. creates .env from .env.example and asks for your API keys (all optional - demo mode needs none)
  4. checks Ollama and offers to download the bge-m3 embedding model (~1.2 GB; optional, TF-IDF is used without it)
  5. on Windows, creates desktop shortcuts "Threadline" and "Threadline (phone access)"

This file is an installer script, not a packaging script: the package itself is defined in pyproject.toml.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"
IS_MAC = platform.system() == "Darwin"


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
    extra = [Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin"]
    if IS_WIN:
        try:
            import winreg
            parts = []
            for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                              (winreg.HKEY_CURRENT_USER, "Environment")):
                try:
                    with winreg.OpenKey(hive, key) as k:
                        parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
                except OSError:
                    pass
            os.environ["PATH"] = os.pathsep.join(parts + [os.environ.get("PATH", "")])
        except ImportError:
            pass
        extra += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"]
    os.environ["PATH"] = os.pathsep.join([str(p) for p in extra if p.exists()] + [os.environ.get("PATH", "")])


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
    say("uv not found - installing it with pip ...", "warn")
    if run([sys.executable, "-m", "pip", "install", "--user", "--upgrade", "uv"], check=False) == 0:
        return [sys.executable, "-m", "uv"]
    say("pip could not install uv. Install it from https://docs.astral.sh/uv/ and run this script again.", "err")
    sys.exit(1)


def python_env(uv: list[str]) -> None:
    say("\n1/5  Python 3.12 + dependencies (uv) ...", "step")
    run(uv + ["python", "install", "3.12"])
    run(uv + ["sync"])
    say("     Python environment ready (.venv)", "ok")


def ensure_node(assume_yes: bool) -> str:
    npm = shutil.which("npm")
    if npm:
        return npm
    say("Node.js (npm) not found - it is needed once, to build the dashboard.", "warn")
    if ask("Install Node.js LTS now?", True, assume_yes):
        if IS_WIN and shutil.which("winget"):
            run(["winget", "install", "--id", "OpenJS.NodeJS.LTS", "-e", "--silent",
                 "--accept-package-agreements", "--accept-source-agreements"], check=False)
        elif IS_MAC and shutil.which("brew"):
            run(["brew", "install", "node"], check=False)
        refresh_path()
        npm = shutil.which("npm")
    if not npm:
        say("Please install Node.js 20+ from https://nodejs.org and run this script again.", "err")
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
    if not ollama:
        say("     Ollama not found. Threadline will use TF-IDF similarity instead of embeddings.\n"
            "     For better cross-language narratives install Ollama (https://ollama.com) and run: ollama pull bge-m3",
            "warn")
        return
    listed = subprocess.run([ollama, "list"], capture_output=True, text=True)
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
    if not IS_WIN:
        say("     Start Threadline with:  uv run socmint serve   then open http://localhost:8000", "ok")
        return
    if ask("     Create desktop shortcuts 'Threadline' and 'Threadline (phone access)'?", True, assume_yes):
        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             str(ROOT / "scripts" / "start.ps1"), "-CreateShortcut", "-NoBrowser", "-SkipAI"], check=False)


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
    else:
        say("  uv run socmint serve    ->  http://localhost:8000")
    say("  Try it without any keys:  uv run socmint demo --no-llm   (builds the synthetic demo investigation)")


if __name__ == "__main__":
    main()
