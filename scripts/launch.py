"""Threadline launcher for macOS and Linux (start.sh runs it with the project's own Python, standard library only).

Same steps as scripts/start.ps1 on Windows:
  1. re-syncs the Python packages when uv.lock / pyproject.toml changed, rebuilds the dashboard when its sources are newer
     than the build;
  2. starts Ollama (embedding model) if it is installed and offers to download bge-m3 when it is missing;
  3. checks free memory and which API keys are set;
  4. serves http://localhost:<port> and opens the browser. If Threadline is already running it only opens the browser.

    ./start.sh [--port 8000] [--no-browser] [--skip-ai] [--lan]
    --lan  also reachable from phones / tablets on the same Wi-Fi (binds 0.0.0.0; the app has no login).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IS_MAC = platform.system() == "Darwin"
KEYS = ("YOUTUBE_API_KEY", "TELEGRAM_API_ID", "FACTCHECK_API_KEY", "NVIDIA_API_KEY")
COLOUR = sys.stdout.isatty()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOUR else text


def step(n: int, msg: str) -> None:
    print(_c("96", f"[{n}] {msg}"), flush=True)


def ok(msg: str) -> None:
    print(_c("92", f"    ok    {msg}"), flush=True)


def warn(msg: str) -> None:
    print(_c("93", f"    warn  {msg}"), flush=True)


def fail(msg: str) -> None:
    print(_c("91", f"    error {msg}"), flush=True)
    sys.exit(1)


def read_env() -> dict[str, str]:
    vals: dict[str, str] = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                vals[key.strip()] = value.strip().strip('"').strip("'")
    return vals


def http_get(url: str, timeout: float = 3) -> str | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def extend_path() -> None:
    """Tools the installer may have put outside the login PATH (portable Node, uv, Homebrew)."""
    extra = [ROOT / ".tools" / "node" / "bin", Path.home() / ".local" / "bin", Path.home() / ".cargo" / "bin",
             Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    os.environ["PATH"] = os.pathsep.join([str(p) for p in extra if p.is_dir()] + [os.environ.get("PATH", "")])


def ask(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        return input(f"    {question} [y/N] ").strip().lower().startswith("y")
    except EOFError:
        return False


# ---------------------------------------------------------------------------------------------------- 1. application
def application() -> None:
    step(1, "Application")
    marker = ROOT / ".venv" / ".threadline-synced"
    lock_time = max((ROOT / f).stat().st_mtime for f in ("uv.lock", "pyproject.toml"))
    if not marker.exists() or marker.stat().st_mtime < lock_time:
        uv = shutil.which("uv")
        if uv:
            print("    syncing Python packages...", flush=True)
            if subprocess.call([uv, "sync", "--quiet"], cwd=ROOT):
                fail("uv sync failed")
            marker.touch()
        else:
            warn("uv not found - Python packages not re-synced (run ./install.sh)")
    ok("Python environment")

    web = ROOT / "web"
    built = web / "dist" / "index.html"
    sources = [web / "index.html", web / "package.json", *web.glob("vite.config.*")]
    sources += [p for p in (web / "src").rglob("*") if p.is_file()]
    newest = max((p for p in sources if p.exists()), key=lambda p: p.stat().st_mtime, default=None)
    if built.exists() and newest is not None and newest.stat().st_mtime <= built.stat().st_mtime:
        ok("dashboard build up to date")
        return
    npm = shutil.which("npm")
    if not npm:
        if built.exists():
            warn("Node.js not found - dashboard not rebuilt (run ./install.sh)")
            return
        fail("the dashboard has not been built and Node.js is missing - run ./install.sh")
    print(f"    dashboard sources changed ({newest.name if newest else 'no build'}) - rebuilding...", flush=True)
    if not (web / "node_modules").exists():
        subprocess.call([npm, "ci", "--no-audit", "--no-fund", "--silent"], cwd=web)
    if subprocess.call([npm, "run", "build", "--silent"], cwd=web, stdout=subprocess.DEVNULL):
        if built.exists():
            warn("dashboard build failed - starting with the previous build")
        else:
            fail("dashboard build failed (see above)")
    else:
        ok("dashboard rebuilt")


# ---------------------------------------------------------------------------------------------------- 2. local AI
def local_ai(env: dict[str, str], skip: bool) -> None:
    step(2, "Embedding model (Ollama)")
    if skip:
        warn("skipped (--skip-ai): TF-IDF similarity instead of embeddings")
        return
    base = (env.get("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
    for name in ("://localhost", "://host.docker.internal"):     # same rewrite as config.ollama_base
        base = base.replace(name, "://127.0.0.1")

    def up() -> bool:
        return http_get(base + "/api/version") is not None

    hostport = base.split("://", 1)[-1].split("/", 1)[0]
    o_host, _, o_port = hostport.partition(":")

    def listening() -> bool:
        with socket.socket() as s:
            s.settimeout(1)
            return s.connect_ex((o_host or "127.0.0.1", int(o_port or 11434))) == 0

    if not up() and listening():
        # already running but slow to answer (e.g. busy or low on memory): wait instead of starting a second copy
        print("    Ollama is running but busy - waiting...", end="", flush=True)
        t0 = time.time()
        while not up() and time.time() - t0 < 45:
            time.sleep(1.5)
            print(".", end="", flush=True)
        print(f" {time.time() - t0:.0f} s")
    elif not up():
        ollama = shutil.which("ollama")
        mac_app = next((p for p in (Path("/Applications/Ollama.app"), Path.home() / "Applications" / "Ollama.app")
                        if p.exists()), None)
        if IS_MAC and mac_app:
            subprocess.call(["open", "-g", str(mac_app)])
        elif ollama:
            # own session: Ollama keeps running when this window is closed
            log = ROOT / "data" / "ollama.log"
            log.parent.mkdir(exist_ok=True)
            with open(log, "ab") as fh:
                subprocess.Popen([ollama, "serve"], stdout=fh, stderr=fh, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
        else:
            warn("Ollama is not installed (https://ollama.com) - TF-IDF similarity is used instead of embeddings")
            return
        print("    starting Ollama...", end="", flush=True)
        t0 = time.time()
        while not up() and time.time() - t0 < 45:
            time.sleep(0.75)
            print(".", end="", flush=True)
        print(f" {time.time() - t0:.0f} s")
    if not up():
        warn("Ollama did not start - TF-IDF similarity is used instead of embeddings")
        return
    ok("Ollama running")
    try:
        have = {m.get("name", "") for m in json.loads(http_get(base + "/api/tags", 10) or "{}").get("models", [])}
    except ValueError:
        have = set()
    model = env.get("LOCAL_EMBEDDING_MODEL") or "bge-m3"
    if model in have or f"{model}:latest" in have:
        ok(f"model {model}")
    else:
        warn(f"model {model} is missing")
        if shutil.which("ollama") and ask(f"Download {model} now? (~1.2 GB)"):
            subprocess.call(["ollama", "pull", model])
        else:
            warn(f"continuing without {model} (later: ollama pull {model})")


# ---------------------------------------------------------------------------------------------------- 3. machine
def machine(env: dict[str, str]) -> None:
    step(3, "Machine")
    try:
        meminfo = Path("/proc/meminfo").read_text()
        kb = next(int(line.split()[1]) for line in meminfo.splitlines() if line.startswith("MemAvailable:"))
        gb = kb / 1024 / 1024
        (ok if gb >= 3 else warn)(f"{gb:.1f} GB memory available" + ("" if gb >= 3 else
                                  " (large analyses need ~3 GB - close other apps before analysing)"))
    except (OSError, StopIteration, ValueError):
        pass                    # macOS: no /proc; memory pressure is handled by the OS
    if not (ROOT / ".env").exists():
        warn(".env missing - live collection unavailable (demo mode works)")
        return
    for key in KEYS:
        if env.get(key):
            ok(f"{key} set")
        else:
            warn(f"{key} not set in .env (that feature is unavailable)")


# ---------------------------------------------------------------------------------------------------- 4. server
def lan_addresses() -> list[str]:
    """This machine's address on the local network (a UDP 'connect' sends nothing; it only picks the route)."""
    found = []
    for target in ("10.255.255.255", "192.168.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 1))
                ip = s.getsockname()[0]
            if not ip.startswith(("127.", "169.254.")) and ip not in found:
                found.append(ip)
        except OSError:
            pass
    return found


def open_when_ready(url: str, probe: str) -> None:
    for _ in range(60):
        if http_get(probe + "/") is not None:
            webbrowser.open(url)
            return
        time.sleep(1)


def main() -> int:
    ap = argparse.ArgumentParser(description="Start Threadline (macOS / Linux).")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--skip-ai", action="store_true", help="do not start Ollama (TF-IDF similarity instead)")
    ap.add_argument("--lan", action="store_true", help="reachable from phones on the same Wi-Fi (no login!)")
    args = ap.parse_args()
    os.chdir(ROOT)
    extend_path()
    env = read_env()
    try:
        port = args.port or int(env.get("API_PORT") or 8000)
    except ValueError:
        port = 8000
    url, probe = f"http://localhost:{port}", f"http://127.0.0.1:{port}"

    page = http_get(probe + "/", 5)
    if page is not None and "Threadline" in page:
        print(_c("92", f"Threadline is already running at {url} - opening it."))
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if port_busy(port):
        fail(f"Port {port} is used by another program. Close it or start with --port 8010.")

    application()
    local_ai(env, args.skip_ai)
    machine(env)

    step(4, "Threadline")
    host = "127.0.0.1"
    if args.lan:
        host = "0.0.0.0"
        for ip in lan_addresses():
            print(_c("92", f"    phone / tablet on the same Wi-Fi: http://{ip}:{port}"))
        if IS_MAC:
            warn("macOS may ask whether Python may accept incoming connections - click Allow")
        else:
            warn(f"if a firewall is on, allow TCP port {port} from your local network (e.g. sudo ufw allow {port}/tcp)")
        warn("no login on Threadline: anyone on this network can open it while this window is open")
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url, probe), daemon=True).start()
    print(_c("92", f"    running at {url} - keep this window open; close it or press Ctrl+C to stop."), flush=True)
    proc = subprocess.Popen([sys.executable, "-m", "socmint.cli", "serve", "--host", host, "--port", str(port)],
                            cwd=ROOT)
    try:
        return proc.wait()
    except KeyboardInterrupt:
        try:
            return proc.wait(timeout=15)        # the server received Ctrl+C too and shuts down cleanly
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            proc.terminate()
            return 0


if __name__ == "__main__":
    sys.exit(main())
