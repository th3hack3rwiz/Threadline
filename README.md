# Threadline

**Narrative & influence intelligence for Telegram and YouTube.**
*Follow every narrative to its first thread.*

[![Install & start on macOS, Linux and Windows](https://github.com/th3hack3rwiz/Threadline/actions/workflows/install.yml/badge.svg)](https://github.com/th3hack3rwiz/Threadline/actions/workflows/install.yml)

![Threadline investigation overview](docs/screenshots/01_overview.png)
*Investigation overview for a month of real Telegram and YouTube content about one news story: 16,000 items
collected, 1,300 spam/hashtag-hijacking items filtered out, 111 narratives found, 87 claims fact-checked
(4 false or misleading), 18 coordinated account clusters. Below: items collected per day by platform, the claim
verdicts, and **Narrative activity** — daily volume of the largest narratives, showing when each storyline peaked.
Every number opens the evidence behind it.*

---

## What Threadline does

You type a topic — keywords, #hashtags, people, organisations — and a date range. Threadline then:

| Step | What happens |
|---|---|
| **Collect** | Searches YouTube (videos, comments, replies) and Telegram (hashtag search, channel discovery, forwards and links, in-channel search) and stores every item with its platform metadata in a searchable evidence repository. |
| **Clean** | Removes spam and hashtag hijacking — e.g. crypto bot farms that tag thousands of posts with a trending hashtag — so they never distort the results. |
| **Narratives** | Groups posts that say the same thing (multilingual `bge-m3` embeddings + clustering) into narratives, each with an AI-written one-sentence title grounded in real posts. |
| **Claims & evidence** | Extracts the checkable factual claims of the most-discussed narratives and checks them against **retrieved documents only**: published fact-checks (Google Fact Check Tools), news reporting (Google News + Bing News), trusted outlets in the collected data. |
| **Verdicts** | Fixed, explainable rules decide *Supported*, *Contradicted*, *Potentially Misleading* or *Insufficient Information* — e.g. "Supported" needs at least two independent outlets; an AI opinion is never evidence. |
| **Coordination** | Flags groups of accounts that act together (near-identical content, synchronised posting, forwarding chains, reused profile images, close creation dates) — only when ≥ 2 independent indicators agree. |
| **Origin & propagation** | Finds where each narrative was first observed, how it crossed between platforms, and when it spiked. |
| **Reports** | Exports everything as an HTML intelligence report, JSON or CSV tables. |

Every label in the dashboard has an ⓘ explaining what it means and exactly how it was computed, and a built-in
**Technical Walkthrough** documents the whole method in pictures.

---

## Requirements

| Component | Needed for | Notes |
|---|---|---|
| Windows 10/11, macOS or Linux | everything | one-click install and launch on all three; developed on Windows 11 |
| curl or wget (macOS / Linux) | installation | nothing else: the installer brings its own Python 3.12 via [uv](https://docs.astral.sh/uv/) |
| Node.js 20.19+ | building the dashboard | installed automatically if missing (winget / Homebrew / private copy) |
| **NVIDIA API key** (free) | AI titles, claim extraction, evidence judging | [build.nvidia.com](https://build.nvidia.com) — default model `nvidia/nemotron-3-ultra-550b-a55b`. Without a key, deterministic methods are used and labelled as such |
| YouTube Data API v3 key (free) | YouTube collection | Google Cloud console |
| Telegram API id + hash and a phone number | Telegram collection | [my.telegram.org](https://my.telegram.org); use a dedicated collector account |
| Google Fact Check Tools API key (free, optional) | published fact-checks | can be the same Google key |
| [Ollama](https://ollama.com) + `bge-m3` (optional, ~1.2 GB) | best multilingual narrative grouping | without it TF-IDF similarity is used |

No paid services are required. News evidence uses the free Google News and Bing News RSS search.

![System status card](docs/screenshots/02_requirements_status.png)

*The **System status** card on the Home page shows which requirements are met: the AI model (with a one-call
test), the local embedding model, Telegram credentials and login session, the YouTube key and the Fact Check key.*

---

## Installation and getting started

One click (or one command) on Windows, macOS and Linux. Python and Node.js do **not** need to be installed first.
Every change to the installer is tested automatically on GitHub's macOS, Ubuntu and Windows machines and on a bare
Ubuntu container (install → start → build the demo).

### Step 1 — Install

| System | Install |
|---|---|
| **macOS / Linux** (one line in Terminal; downloads Threadline to `~/Threadline`) | `curl -fsSL https://raw.githubusercontent.com/th3hack3rwiz/Threadline/main/install.sh \| bash` |
| **macOS** (downloaded copy) | double-click **Install Threadline.command** |
| **Linux** (downloaded copy) | `./install.sh` |
| **Windows** (downloaded copy) | double-click **Install Threadline.cmd** |
| Any system with Python 3.9+ | `python setup.py` |

To get a copy: `git clone https://github.com/th3hack3rwiz/Threadline.git` or **Code → Download ZIP**. On Linux
without curl, use `wget -qO- <same URL> | bash`.

The installer does everything in one go:

1. installs **uv**, Python 3.12 and all Python packages (pinned in `uv.lock`). Your system Python is not touched;
2. builds the dashboard with Node.js. If Node.js 20.19+ is missing, it uses winget (Windows) or Homebrew (macOS),
   otherwise a private copy of the official Node.js LTS in `.tools/node` (checksum-verified, no admin rights, nothing
   installed system-wide; on minimal Linux systems it also installs the small `libatomic` library Node.js needs);
3. creates `.env` and asks for your API keys (press Enter to skip any — the demo works without keys);
4. checks Ollama and offers the `bge-m3` embedding model (on Linux it also offers to install Ollama);
5. adds launchers **Threadline** and **Threadline (phone access)**: Windows desktop shortcuts, macOS Desktop
   launchers, or Linux applications-menu entries.

![Installer on macOS](docs/screenshots/00a_install_macos_linux.png)

*The one-line install on macOS (real output from GitHub's macOS test machine; Linux looks the same, with
applications-menu entries in step 5). This run used `--yes --skip-ai` (no questions, no embedding model), so step 4
is skipped and `.env` is created without keys; without those options the installer asks for each key and offers the
embedding model. Package lists and build output are trimmed in this picture.*

![Installer on Windows](docs/screenshots/00b_install_windows.png)

*The same installer on Windows, here as `python setup.py --yes` (double-clicking `Install Threadline.cmd` runs
the same script): Python packages, dashboard build, existing `.env` kept, embedding model found, desktop shortcuts
created.*

> macOS: if a double-clicked `.command` file is blocked as "from an unidentified developer", right-click it →
> **Open** once, or use the Terminal one-liner.

### Step 2 — Add your keys (optional)

The installer asks for them; you can also add or change them later in `.env` (see `.env.example`). Without any key
the synthetic demo and every deterministic method still work.

| Key | Unlocks |
|---|---|
| `NVIDIA_API_KEY` ([build.nvidia.com](https://build.nvidia.com), free) | AI narrative titles, claim extraction and evidence judging |
| `YOUTUBE_API_KEY` (Google Cloud console, free) | YouTube collection |
| `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` / `TELEGRAM_PHONE` ([my.telegram.org](https://my.telegram.org)) | Telegram collection |
| `FACTCHECK_API_KEY` (Google, free, optional) | published fact-checks as evidence |

To collect from Telegram, log the collector account in once (in a new terminal, inside the Threadline folder):

```bash
uv run socmint telegram-login            # enter the code Telegram sends
uv run socmint telegram-secure-session   # optional: encrypt the session file at rest
```

### Step 3 — Start Threadline

| | |
|---|---|
| Windows | double-click **Threadline** (desktop) or `Start Threadline.cmd` |
| macOS | double-click **Threadline** on the Desktop or `Start Threadline.command` |
| Linux | **Threadline** in the applications menu, or `./start.sh` |
| Phone on the same Wi-Fi | **Threadline (phone access)** launcher (or `./start.sh --lan`) — prints the address to open on the phone |

![Starting Threadline](docs/screenshots/00c_start.png)

*What the launcher prints (real output from the macOS test machine, fresh install without keys): [1] packages and
dashboard are up to date (it re-syncs and rebuilds by itself after an update), [2] the embedding model (skipped here
with `--skip-ai`; normally it starts Ollama), [3] which keys are missing, [4] the server address. Normally it also
opens the browser. If Threadline is already running it just opens the browser. Close the window or press Ctrl+C to
stop it.*

The server listens on `127.0.0.1` only (single user, no login); `--lan` opens it to your local network.

### Step 4 — The dashboard opens

![Home page](docs/screenshots/00d_home.png)

*http://localhost:8000 — **New investigation** (what to search for, date range, platforms), **System status** (AI
model, Ollama and embeddings, Telegram credentials and login, YouTube and Fact Check keys; the AI model, YouTube key
and Telegram login have one-click tests) and the list of investigations. Here the synthetic demo from step 5 is listed.*

### Step 5 — Try the demo (no keys needed)

```bash
uv run socmint demo --no-llm      # in a new terminal, inside the Threadline folder
```

It builds a fictional investigation (223 posts, videos and comments; 14 narratives; 32 claims; 2 coordinated
clusters) in a few seconds.
Refresh the Home page and open it:

![Demo investigation](docs/screenshots/00e_demo.png)

*The synthetic demo investigation ("Saltmere plant shutdown"): clearly marked as fictional, analysed without AI
(deterministic methods and TF-IDF similarity). The pages described under [Usage](#usage) and
[Understanding the output](#understanding-the-output) can all be explored on it.*

### Step 6 — Your first live investigation

With your keys in place, fill in **New investigation** on the Home page and press **Start investigation** — see
[Usage](#usage) below.

---

## Usage

### 1. Start an investigation

![New investigation form](docs/screenshots/03_new_investigation.png)

*Home → **New investigation**: one search box takes any mix of keywords, phrases, #hashtags, people and
organisations, in any language. Each term is shown as a chip and searched on every selected platform. Pick a date
range and the platforms, then **Start investigation**.*

Collection and analysis run in the background. The Overview shows a live clock (time spent, time left, expected
finish, current step) learned from earlier runs on your machine.

![Collection and analysis log](docs/screenshots/05_run_log.png)

*The **Collection & analysis log** records every step of a run — searches, AI calls, rate-limit waits, timings —
so you can see exactly what happened and how long each step took.*

### 2. Explore the evidence

![Content explorer](docs/screenshots/04_content_explorer.png)

*The **Content Explorer** is a full-text search (any language) over everything collected, with filters for
platform, item type, narrative, account, date and spam. Spam is excluded by default. Every card links to the original
post; clicking it opens the full evidence record. (Account names are blurred in these screenshots.)*

### 3. Re-run parts of the analysis

The header of every investigation offers:

| Button | What it does |
|---|---|
| **Re-analyse** | redo the whole analysis on the collected data |
| **Re-check claims** | keep the narratives, search the evidence and judge the claims again |
| **Re-decide verdicts** | re-apply the verdict rules to the stored evidence (no searches, no AI — under a second) |
| **Re-collect / Change dates** | collect again, or narrow / widen the date range |
| **Resume** | continue a run that failed part-way, from the step that failed |

### 4. Export

![Export menu](docs/screenshots/06_export.png)

*Export the whole investigation as an **HTML intelligence report**, a complete **JSON** file or **CSV tables**
(items, accounts, narratives, claims, coordination pairs and clusters, propagation). Narratives, claims and clusters
can also be exported one at a time.*

### Command line

```bash
uv run socmint serve [--port 8000]       # start the web app
uv run socmint demo --no-llm             # build the synthetic demo investigation (no keys, no internet)
uv run socmint telegram-status           # check the Telegram login
uv run pytest                            # 147 tests (no network, no AI calls)
uv run python scripts/eval_demo.py       # score the analysis against the demo's ground truth
```

The **demo** is a clearly labelled synthetic dataset (a fictional water-utility rumour campaign in English and
Arabic, with a planted bot network and a legitimate-republishing trap) — useful for trying Threadline without
any keys.

---

## Understanding the output

### Narratives — what is being talked about

![Top narratives](docs/screenshots/07_top_narratives.png)

*Overview → **Top narratives**: the largest storylines with their verdict, number of items, and the engagement the
platforms report (views, likes/reactions, forwards, comments). "–" means the platform does not report that metric;
Threadline never estimates engagement.*

![Narrative intelligence](docs/screenshots/08_narratives.png)

*Narrative Intelligence: the **landscape** places each narrative by when it was first observed (x) and its size
(y); bubble size is engagement, magenta marks narratives that emerged on the last day. On the right, one narrative's
summary, items, accounts, views and interactions.*

### Narrative verdicts — can you trust it?

![Narrative verdicts](docs/screenshots/10_narrative_verdicts.png)

*Misinformation Analysis → **Narrative verdicts**, worst first. A narrative's verdict follows from its claims:*

| Verdict | Meaning |
|---|---|
| **Contains false or misleading claims** | its posts assert a claim rated Contradicted or Potentially Misleading |
| **Pushes back on a misleading claim** | its posts question, deny or demand evidence for such a claim |
| **Supported by credible reporting** | every checkable claim is confirmed by a fact-check or ≥ 2 independent outlets |
| **Partly supported** | some claims confirmed, not enough information on the others |
| **Not enough information** | the documents found could not confirm or refute the claims (not a finding that they are false) |
| **Opinion and reaction** / **Not assessed** | nothing checkable, or not in the fact-check selection |

![Why this assessment](docs/screenshots/09_why_assessment.png)

*Every narrative explains **why** it got its verdict, naming the claim and the outlets that decided it. Here
"Jensen Huang is a Chinese spy" is **Potentially Misleading**: four outlets apply the "spy" label to a different
person, so the claim misattributes the reporting.*

### Claims and evidence — how each verdict was reached

![Claim card](docs/screenshots/11_claim_card.png)

*A claim card: verdict, confidence, the narrative it came from, a plain-language explanation, and every evidence
document with its **stance** (supports / reports allegation or denial / about a different person / officials found
no evidence / mentions), how the stance was judged (AI with a machine-verified quote, or a named rule), and which
documents were **decisive**.*

![Evidence document](docs/screenshots/12_evidence_document.png)

*Clicking any evidence opens its record — outlet, date, stance, the exact quote the judgement rests on — and
**"Why this document is here"**: the narrative, the extracted claim, the search that found it, the similarity
shortlist and the judge's decision, step by step.*

Verdict rules (fixed, not AI): no verdict without a retrieved document; *Supported* needs a fact-check or ≥ 2
independent outlets; news-only verdicts are never *High* confidence; allegations reported as allegations do not
confirm a claim; an unproven accusation stated as fact is *Potentially Misleading*, not *Contradicted*.

### Coordination — who acts together

![Coordination analysis](docs/screenshots/13_coordination.png)

*Coordination Analysis: clusters of accounts ranked by score, the indicators each one shows (behavioural ones in
bold), an account network (thickness = pair score), and for the selected cluster its accounts, flagged pairs and the
share of pairs showing each indicator. A pair is only flagged when ≥ 2 independent indicators agree, at least one of
them behavioural; republished reference-source content is excluded. Coordination is an inference, not proof.*

### Origin and propagation — where it started, how it spread

![Origin and propagation](docs/screenshots/15_propagation.png)

*Origin & Propagation: for every narrative, the earliest observed item, the first appearance on each platform and
the cross-platform lag. **Confirmed** links come from platform evidence (Telegram forward headers, links); **inferred**
links rest on text similarity and timing only, and are labelled as such. "Began before the date range?" warns that
the true origin may be earlier than the collection window.*

### Technical Walkthrough — the method, in the app

![Technical walkthrough](docs/screenshots/16_walkthrough.png)

*The built-in **Technical Walkthrough**: 21 illustrated chapters from collection to exports, with this
investigation's own figures, every threshold under "Technical details", known limitations, and a searchable
reference of every label.*

---

## Architecture

```
Telegram MTProto ─┐                    ┌─ NVIDIA Nemotron 3 Ultra (text) · Ollama bge-m3 (embeddings)
YouTube API v3 ───┼─ collectors ─ SQLite (WAL, FTS5) ─ analysis pipeline ─┤
Fact Check + News ┤   (cache, retry,                  vectors → spam filter → narratives → claims + evidence →
Synthetic demo ───┘    quota budget)                  coordination → propagation → spikes
                                       FastAPI: REST + JSON/CSV/HTML exports + React/ECharts dashboard
```

| Path | Contents |
|---|---|
| `socmint/collectors/` | Telegram (Telethon), YouTube, cached/retrying HTTP, encrypted Telegram session |
| `socmint/analysis/` | vectors, spam filter, narratives, claims, news, outlets, assessment, coordination, propagation |
| `socmint/llm.py`, `socmint/nvidia.py` | AI gateway (schema-validated JSON, prompt cache, call log) and NVIDIA client (pacing, retries) |
| `socmint/demo/` | synthetic demo dataset with ground truth |
| `socmint/api.py`, `queries.py`, `reports.py` | REST API, read models, exports and HTML report |
| `web/` | React + TypeScript + ECharts dashboard |
| `setup.py`, `Install Threadline.cmd`, `Start Threadline.cmd`, `scripts/` | installer, launcher, evaluation and maintenance scripts |
| `tests/` | pytest suite (no network) |

The Python package keeps its internal name `socmint`.

## Known limitations

- Telegram global keyword search needs Telegram Premium; without it Threadline uses hashtag search, channel discovery,
  forwards/links and in-channel search. List the public channels you expect for dependable coverage.
- Video/audio content and transcripts are not analysed — YouTube metadata and comments only; Telegram media are
  metadata only.
- The AI can misjudge a headline. Its answers are schema-validated, quote-verified and overruled by rules where
  they conflict, but should be reviewed. Text it reads is sent to NVIDIA's hosted endpoint; the free NVIDIA trial is
  for prototyping and evaluation.
- Single user, no login: run it on your own machine, not on a public network.
- YouTube API data must be refreshed or deleted within 30 days (YouTube API policy).
