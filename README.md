# <img src="https://em-content.zobj.net/source/apple/391/rocket_1f680.png" width="28"> JobPilot

**AI-powered job search agent. Free. Local. No API keys.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen?style=flat-square)](CONTRIBUTING.md)

JobPilot scrapes LinkedIn and Indeed, scores every listing against your profile with local AI (Ollama), tracks what you've already seen so you only review **new** jobs, and runs on a schedule all from a clean web UI that anyone can use.

```
pip install python-jobspy flask openpyxl requests schedule
python jobpilot.py
# → open http://localhost:5000
```
### Demo

---

## Why JobPilot?

| Problem | JobPilot's answer |
|---|---|
| Manually checking job boards every day | Auto-scrapes LinkedIn + Indeed on a schedule |
| Seeing the same listings over and over | SQLite history — only **NEW** jobs are highlighted |
| No way to rank relevance | Ollama scores each job 0-100 against your exact criteria |
| AI tools cost money | 100% free — Ollama is local, python-jobspy is open source, no API keys |
| Need a CS degree to use it | Browser-based UI at localhost:5000 — configure, search, export |

---

## Features

### Multi-board scraping
Pulls from LinkedIn and Indeed simultaneously using [python-jobspy](https://github.com/Bunsly/JobSpy). Deduplicates by URL so you never see the same listing from two boards.

### AI-powered scoring
Each job gets a relevance score (0-100) based on title match, location fit, experience level, and industry alignment. Uses Ollama with any local model (llama3.2, mistral, phi3, gemma2). Falls back to keyword scoring automatically if Ollama isn't running.

### History tracking
Every job URL is hashed and stored in a local SQLite database. Run the agent Monday, then again Wednesday — you'll only see what's actually new. Your complete search history is viewable in the History tab.

### Auto-scheduling
Set it to run daily, twice daily, or weekly at a specific time. The scheduler runs in a background thread while the app is open.

### Web UI
Four tabs: **Search** (configure parameters), **Results** (sortable table with NEW/SEEN badges), **History** (past runs), **Schedule** (auto-run settings). One-click CSV export.

### Zero cost
No API keys. No subscriptions. No cloud. Everything runs on your machine.

---

## Quick Start

### 1. Install dependencies

```bash
pip install python-jobspy flask openpyxl requests schedule
```

### 2. Install Ollama (optional but recommended)

```bash
# macOS / Linux
curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3.2

# Windows — download from https://ollama.com
```

Without Ollama, JobPilot uses keyword-based scoring, still effective, just less nuanced.

### 3. Run

```bash
python jobpilot.py
```

Open **http://localhost:5000** in your browser. That's it.

---
### 4. Using the app

1. Open terminal (im using a mac)
2. run commands below
    1. cd ~/Desktop
python3.13 jobpilot.py
    2. open new tab, and input " http://localhost:5000 "

## Usage

### Search Tab
Configure your job search:
- **Job Titles** — one per line (e.g., "Business Development Representative")
- **Locations** — one per line (e.g., "San Francisco, CA")
- **Max Experience** — filters out senior roles
- **Job Boards** — LinkedIn, Indeed, or both
- **Posted Within** — 24 hours to 30 days
- **Results per Query** — how many to pull per search combo

Click **Run Search** and wait. The agent runs multiple queries across your title × location × board combinations.

### Results Tab
Jobs appear sorted by relevance score. Each row shows:
- **NEW** or **SEEN** badge
- Relevance score (color-coded: green = strong match, orange = moderate, red = weak)
- Title, company, location, source
- Direct **Apply →** link

Use the "New Only" filter to hide previously seen listings.

### History Tab
See all past search runs with timestamps, total jobs found, and how many were new.

### Schedule Tab
Toggle auto-search on/off. Pick frequency (daily, twice daily, weekly) and time. The scheduler runs while `jobpilot.py` is active.

---

## Persistent Scheduling (cron)

The built-in scheduler only runs while the app is open. For truly hands-free operation, set up a system cron job:

```bash
# Open crontab
crontab -e

# Run daily at 8am
0 8 * * * cd /path/to/jobpilot && python jobpilot.py --run-once >> jobpilot.log 2>&1

# Run every Monday and Thursday at 9am
0 9 * * 1,4 cd /path/to/jobpilot && python jobpilot.py --run-once >> jobpilot.log 2>&1
```

---

## Configuration

All configuration happens in the web UI. No config files to edit.

Default search parameters are pre-loaded but fully customizable:

| Parameter | Default | Notes |
|---|---|---|
| Titles | BDR, SDR, Business Analyst, Ops Analyst, Venture Scout | Edit in Search tab |
| Locations | SF, San Jose, Cupertino, Redwood City, Mountain View | Edit in Search tab |
| Max experience | 3 years | Adjustable |
| Job boards | LinkedIn + Indeed | Selectable |
| Recency | 7 days | Adjustable (24h–30d) |
| AI model | llama3.2 | Change `OLLAMA_MODEL` in jobpilot.py |

---

## How Scoring Works

### With Ollama (recommended)
Each job's title, location, and description are sent to your local Ollama model with a structured prompt. The model returns a 0-100 score based on:
- Title match to your target roles (0-40 pts)
- Location match: remote or target cities (0-15 pts)
- Experience level fit (0-20 pts)
- Industry/tech relevance (0-15 pts)
- Seniority penalties for senior/director roles (0-10 pts)

### Without Ollama (keyword fallback)
Uses weighted keyword matching on the same criteria. Checks for title keywords, location terms, experience year ranges, positive signals (entry-level, junior, SaaS), and negative signals (senior, director, 7+ years).

Both methods produce comparable results for well-defined searches. Ollama shines when job titles are creative or non-standard.

---

## File Structure

```
jobpilot/
├── jobpilot.py              # Main application (run this)
├── requirements.txt         # Python dependencies
├── LICENSE                  # MIT License
├── README.md                # This file
├── CONTRIBUTING.md          # Contribution guidelines
├── .gitignore               # Git ignore rules
└── jobpilot_data/           # Created on first run
    ├── jobs.db              # SQLite database (history)
    └── exports/             # CSV exports
```

---

## Tech Stack

| Component | Purpose | Cost |
|---|---|---|
| [python-jobspy](https://github.com/Bunsly/JobSpy) | Multi-board job scraping | Free |
| [Flask](https://flask.palletsprojects.com/) | Web UI server | Free |
| [Ollama](https://ollama.com) | Local AI scoring | Free |
| [SQLite](https://sqlite.org) | History tracking | Free (built into Python) |
| [schedule](https://schedule.readthedocs.io/) | Auto-scheduling | Free |

---

## Troubleshooting

### LinkedIn/Indeed returning 0 results
Job boards rate-limit scrapers. Solutions:
- Wait 15-30 minutes between runs
- Use a VPN or proxy
- Reduce "Results per Query" to 10-15
- Try one board at a time

### Ollama not detected
- Install from [ollama.com](https://ollama.com)
- Run `ollama pull llama3.2` (or your preferred model)
- Make sure Ollama is running: `ollama serve`
- JobPilot works without it — keyword scoring kicks in automatically

### Port 5000 already in use
Edit the last line of `jobpilot.py`:
```python
app.run(host="0.0.0.0", port=5001, debug=False)
```

### Database issues
Delete `jobpilot_data/jobs.db` to start fresh. A new database is created automatically on next run.

---

## Roadmap

- [ ] Email notifications when new jobs are found
- [ ] Additional job boards (Glassdoor, ZipRecruiter, Google Jobs)
- [ ] Resume upload + auto-tailoring per job
- [ ] Browser extension for one-click apply
- [ ] Docker container for easy deployment

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

---

## License

[MIT](LICENSE) — use it however you want.

---

## Acknowledgments

- [python-jobspy](https://github.com/Bunsly/JobSpy) for the scraping engine
- [Ollama](https://ollama.com) for making local AI accessible
- [ApplyPilot](https://github.com/Pickle-Pixel/ApplyPilot) for pipeline inspiration

---

<p align="center">
  Built by <a href="https://github.com/robtabamo9292">@robtabamo9292</a>
</p>
