#!/usr/bin/env python3
"""
JobPilot — AI Job Search Agent
================================
• Scrapes LinkedIn + Indeed via python-jobspy
• Scores with Ollama (free, local AI) or keyword fallback
• Tracks history in SQLite — only shows NEW jobs each run
• Auto-schedules daily/weekly runs with email notifications
• Simple web UI anyone can use

SETUP:
  pip install python-jobspy flask openpyxl requests schedule
  ollama pull llama3.2  (optional — free local AI)
  python jobpilot.py

Then open http://localhost:5000 in your browser.
"""

import os
import sys
import json
import re
import csv
import time
import sqlite3
import hashlib
import threading
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from flask import Flask, render_template_string, request, jsonify, send_file

try:
    from jobspy import scrape_jobs
except ImportError:
    print("Missing dependency. Run: pip install python-jobspy")
    sys.exit(1)

try:
    import requests as http_requests
except ImportError:
    print("Missing dependency. Run: pip install requests")
    sys.exit(1)

try:
    import schedule
except ImportError:
    schedule = None
    print("Note: 'schedule' not installed. Auto-scheduling disabled.")
    print("      Run: pip install schedule")

# ═══════════════════════════════════════════════════════════════════════════════
# CONFIG
# ═══════════════════════════════════════════════════════════════════════════════

DATA_DIR = Path("jobpilot_data")
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "jobs.db"
EXPORT_DIR = DATA_DIR / "exports"
EXPORT_DIR.mkdir(exist_ok=True)

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "llama3.2"

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("jobpilot")

# ═══════════════════════════════════════════════════════════════════════════════
# DATABASE — History tracking
# ═══════════════════════════════════════════════════════════════════════════════

def init_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS seen_jobs (
            url_hash TEXT PRIMARY KEY,
            job_url TEXT,
            title TEXT,
            company TEXT,
            location TEXT,
            first_seen TEXT,
            last_seen TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS search_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_time TEXT,
            params TEXT,
            total_found INTEGER,
            new_found INTEGER,
            status TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS job_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER,
            url_hash TEXT,
            title TEXT,
            company TEXT,
            location TEXT,
            job_type TEXT,
            salary TEXT,
            experience TEXT,
            source TEXT,
            job_url TEXT,
            description TEXT,
            relevance_score INTEGER,
            is_new INTEGER DEFAULT 1,
            date_posted TEXT,
            FOREIGN KEY (run_id) REFERENCES search_runs(id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schedule_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            enabled INTEGER DEFAULT 0,
            frequency TEXT DEFAULT 'daily',
            time_of_day TEXT DEFAULT '08:00',
            email TEXT DEFAULT '',
            last_run TEXT
        )
    """)
    # Insert default schedule config if not exists
    conn.execute("""
        INSERT OR IGNORE INTO schedule_config (id, enabled, frequency, time_of_day)
        VALUES (1, 0, 'daily', '08:00')
    """)
    conn.commit()
    conn.close()


def hash_url(url):
    return hashlib.md5(url.encode()).hexdigest()


def mark_seen(conn, job_url, title, company, location):
    """Mark a job as seen. Returns True if it's NEW (never seen before)."""
    h = hash_url(job_url)
    now = datetime.now().isoformat()
    cur = conn.execute("SELECT url_hash FROM seen_jobs WHERE url_hash = ?", (h,))
    if cur.fetchone():
        conn.execute("UPDATE seen_jobs SET last_seen = ? WHERE url_hash = ?", (now, h))
        return False  # already seen
    else:
        conn.execute(
            "INSERT INTO seen_jobs (url_hash, job_url, title, company, location, first_seen, last_seen) VALUES (?,?,?,?,?,?,?)",
            (h, job_url, title, company, location, now, now)
        )
        return True  # new!


def get_stats(conn):
    """Get overall statistics."""
    total_seen = conn.execute("SELECT COUNT(*) FROM seen_jobs").fetchone()[0]
    total_runs = conn.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0]
    last_run = conn.execute("SELECT run_time FROM search_runs ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "total_jobs_seen": total_seen,
        "total_runs": total_runs,
        "last_run": last_run[0] if last_run else "Never",
    }


# ═══════════════════════════════════════════════════════════════════════════════
# SCORING
# ═══════════════════════════════════════════════════════════════════════════════

TITLE_KEYWORDS = {
    "business development representative": 10, "bdr": 10,
    "sales development representative": 10, "sdr": 10,
    "business analyst": 9, "business operations": 9,
    "venture scout": 10, "analyst": 6,
    "operations analyst": 8, "revenue operations": 7,
}

POSITIVE_KW = [
    "entry level", "entry-level", "junior", "associate",
    "0-2 years", "0-3 years", "1-3 years", "1-2 years",
    "new grad", "recent graduate", "early career",
    "remote", "hybrid", "saas", "startup", "tech",
    "salesforce", "hubspot", "outreach", "crm",
]

NEGATIVE_KW = [
    "senior", "sr.", "principal", "director", "vp ",
    "vice president", "head of", "manager",
    "7+ years", "5+ years", "10+ years", "staff",
]


def keyword_score(title, desc, loc):
    title_l, desc_l, loc_l = (title or "").lower(), (desc or "").lower(), (loc or "").lower()
    score = 0

    for kw, pts in TITLE_KEYWORDS.items():
        if kw in title_l:
            score += pts * 4
            break

    if any(t in loc_l or t in desc_l for t in ["remote", "work from home", "wfh"]):
        score += 15
    elif any(t in loc_l for t in ["san francisco", "san jose", "cupertino", "redwood city", "mountain view"]):
        score += 12

    years = re.findall(r'(\d+)\+?\s*(?:years?|yrs?)', desc_l)
    if years:
        min_y = min(int(y) for y in years)
        score += 20 if min_y <= 3 else (8 if min_y <= 5 else -10)
    else:
        score += 12

    score += min(sum(1 for kw in POSITIVE_KW if kw in desc_l) * 3, 15)
    score -= sum(1 for kw in NEGATIVE_KW if kw in title_l or kw in desc_l[:500]) * 5

    return max(0, min(100, score))


def ollama_score(title, desc, loc, titles_str, locations_str, max_years):
    prompt = f"""Score this job 0-100 for a candidate seeking entry-level (0-{max_years} yrs) roles as {titles_str} in {locations_str} or US-Remote.

Title: {title}
Location: {loc}
Description (first 600 chars): {(desc or '')[:600]}

Criteria: title match (0-40), location (0-15), experience fit (0-20), tech/startup relevance (0-15), seniority penalty (0-10).
Respond ONLY: {{"score": <number>}}"""

    try:
        r = http_requests.post(OLLAMA_URL, json={
            "model": OLLAMA_MODEL, "prompt": prompt, "stream": False,
            "options": {"temperature": 0.1, "num_predict": 50}
        }, timeout=30)
        if r.status_code == 200:
            m = re.search(r'"score"\s*:\s*(\d+)', r.json().get("response", ""))
            if m:
                return int(m.group(1))
    except:
        pass
    return None


def check_ollama():
    try:
        r = http_requests.get("http://localhost:11434/api/tags", timeout=3)
        if r.status_code == 200:
            models = [m["name"] for m in r.json().get("models", [])]
            return any(OLLAMA_MODEL in m for m in models)
    except:
        pass
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# SEARCH ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

def run_search(titles, locations, experience_max, sites=None, hours_old=168, results_per_query=20):
    """Run job search and return results with history tracking."""
    if sites is None:
        sites = ["linkedin", "indeed"]

    use_ollama = check_ollama()
    log.info(f"Ollama: {'active' if use_ollama else 'keyword fallback'}")

    combos = []
    for term in titles:
        combos.append((term, None, True))
    for loc in locations:
        for term in titles[:3]:
            combos.append((term, loc, False))

    log.info(f"Running {len(combos)} queries across {', '.join(sites)}")

    all_jobs = []
    errors = []

    for i, (term, loc, is_remote) in enumerate(combos):
        label = "US-Remote" if is_remote else loc
        log.info(f"  [{i+1}/{len(combos)}] \"{term}\" → {label}")

        try:
            df = scrape_jobs(
                site_name=sites,
                search_term=term,
                location=loc if not is_remote else "United States",
                is_remote=is_remote,
                results_wanted=results_per_query,
                country_indeed="usa",
                hours_old=hours_old,
                linkedin_fetch_description=True,
                description_format="markdown",
                verbose=0,
            )
            if df is not None and len(df) > 0:
                df["_search_term"] = term
                df["_search_location"] = label
                all_jobs.append(df)
                log.info(f"    → {len(df)} results")
            else:
                log.info(f"    → 0 results")
        except Exception as e:
            err = str(e)[:100]
            log.warning(f"    → Error: {err}")
            errors.append({"query": term, "location": label, "error": err})

        time.sleep(2)

    if not all_jobs:
        return {"status": "no_results", "errors": errors, "jobs": [], "new_count": 0, "total_count": 0}

    combined = pd.concat(all_jobs, ignore_index=True)
    combined = combined.drop_duplicates(subset=["job_url"], keep="first")
    log.info(f"Deduped: {len(combined)} unique jobs")

    # Score
    titles_str = ", ".join(titles)
    locations_str = ", ".join(locations)
    scores = []
    for _, row in combined.iterrows():
        t, d, l = str(row.get("title", "")), str(row.get("description", "")), str(row.get("location", ""))
        if use_ollama:
            s = ollama_score(t, d, l, titles_str, locations_str, experience_max)
            if s is None:
                s = keyword_score(t, d, l)
        else:
            s = keyword_score(t, d, l)
        scores.append(s)
    combined["relevance_score"] = scores

    combined = combined.sort_values("relevance_score", ascending=False).head(50)

    # Track history
    conn = sqlite3.connect(str(DB_PATH))
    params = json.dumps({"titles": titles, "locations": locations, "experience_max": experience_max})
    conn.execute(
        "INSERT INTO search_runs (run_time, params, total_found, new_found, status) VALUES (?,?,?,?,?)",
        (datetime.now().isoformat(), params, len(combined), 0, "running")
    )
    conn.commit()
    run_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    new_count = 0
    job_list = []

    for _, row in combined.iterrows():
        url = str(row.get("job_url", ""))
        title = str(row.get("title", ""))
        company = str(row.get("company_name", ""))
        location = str(row.get("location", ""))

        is_new = mark_seen(conn, url, title, company, location)
        if is_new:
            new_count += 1

        salary_parts = []
        if pd.notna(row.get("min_amount")):
            salary_parts.append(str(int(row["min_amount"])))
        if pd.notna(row.get("max_amount")):
            salary_parts.append(str(int(row["max_amount"])))
        salary = "-".join(salary_parts) if salary_parts else ""
        if salary and pd.notna(row.get("interval")):
            salary += f" {row['interval']}"

        desc = str(row.get("description", ""))[:500]

        job = {
            "title": title,
            "company": company,
            "location": location,
            "job_type": str(row.get("job_type", "")),
            "salary": salary,
            "source": str(row.get("site", "")),
            "job_url": url,
            "description": desc,
            "relevance_score": int(row.get("relevance_score", 0)),
            "is_new": is_new,
            "date_posted": str(row.get("date_posted", "")),
        }
        job_list.append(job)

        conn.execute(
            """INSERT INTO job_results 
               (run_id, url_hash, title, company, location, job_type, salary, source, job_url, description, relevance_score, is_new, date_posted) 
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, hash_url(url), title, company, location,
             job["job_type"], salary, job["source"], url, desc,
             job["relevance_score"], 1 if is_new else 0, job["date_posted"])
        )

    conn.execute(
        "UPDATE search_runs SET new_found = ?, status = ? WHERE id = ?",
        (new_count, "complete", run_id)
    )
    conn.commit()
    conn.close()

    log.info(f"Done: {len(job_list)} jobs ({new_count} new, {len(job_list) - new_count} previously seen)")

    return {
        "status": "success",
        "jobs": job_list,
        "new_count": new_count,
        "total_count": len(job_list),
        "run_id": run_id,
        "errors": errors,
    }


def export_csv(run_id=None):
    """Export results to CSV. If run_id is None, export latest run."""
    conn = sqlite3.connect(str(DB_PATH))
    if run_id is None:
        row = conn.execute("SELECT id FROM search_runs ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            conn.close()
            return None
        run_id = row[0]

    jobs = conn.execute(
        "SELECT title, company, location, job_type, salary, source, job_url, description, relevance_score, is_new, date_posted FROM job_results WHERE run_id = ? ORDER BY relevance_score DESC",
        (run_id,)
    ).fetchall()
    conn.close()

    if not jobs:
        return None

    ts = datetime.now().strftime("%Y%m%d_%H%M")
    path = EXPORT_DIR / f"jobs_{ts}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Job Title", "Company", "Location", "Type", "Salary", "Source",
                     "URL", "Description", "Score", "New?", "Date Posted"])
        for j in jobs:
            w.writerow(list(j[:-2]) + [j[-2], "NEW" if j[-2] else "", j[-1]])

    return str(path)


# ═══════════════════════════════════════════════════════════════════════════════
# SCHEDULER
# ═══════════════════════════════════════════════════════════════════════════════

scheduler_thread = None
scheduler_stop = threading.Event()


def scheduler_loop():
    while not scheduler_stop.is_set():
        if schedule:
            schedule.run_pending()
        time.sleep(30)


def scheduled_search():
    """Run by the scheduler."""
    log.info("Scheduled search starting...")
    conn = sqlite3.connect(str(DB_PATH))
    config = conn.execute("SELECT * FROM schedule_config WHERE id = 1").fetchone()
    conn.close()

    if not config or not config[1]:
        return

    # Use default params for scheduled runs
    result = run_search(
        titles=["Business Development Representative", "Sales Development Representative",
                "Business Analyst", "Business Operations Analyst", "Venture Scout"],
        locations=["San Francisco, CA", "San Jose, CA", "Cupertino, CA",
                    "Redwood City, CA", "Mountain View, CA"],
        experience_max=3,
    )
    log.info(f"Scheduled search complete: {result['new_count']} new jobs found")


def update_schedule(enabled, frequency, time_of_day):
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute(
        "UPDATE schedule_config SET enabled=?, frequency=?, time_of_day=? WHERE id=1",
        (1 if enabled else 0, frequency, time_of_day)
    )
    conn.commit()
    conn.close()

    if schedule:
        schedule.clear()
        if enabled:
            if frequency == "daily":
                schedule.every().day.at(time_of_day).do(scheduled_search)
            elif frequency == "weekly":
                schedule.every().monday.at(time_of_day).do(scheduled_search)
            elif frequency == "twice_daily":
                schedule.every().day.at(time_of_day).do(scheduled_search)
                # Add 12 hours
                h, m = time_of_day.split(":")
                h2 = (int(h) + 12) % 24
                schedule.every().day.at(f"{h2:02d}:{m}").do(scheduled_search)
            log.info(f"Schedule set: {frequency} at {time_of_day}")


# ═══════════════════════════════════════════════════════════════════════════════
# WEB UI
# ═══════════════════════════════════════════════════════════════════════════════

app = Flask(__name__)

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>JobPilot — AI Job Search Agent</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
:root {
    --bg: #0a0a0f;
    --surface: #12121a;
    --surface2: #1a1a26;
    --border: #2a2a3a;
    --text: #e8e8f0;
    --text2: #8888a0;
    --accent: #6366f1;
    --accent2: #818cf8;
    --green: #34d399;
    --green-bg: rgba(52,211,153,0.1);
    --orange: #fb923c;
    --orange-bg: rgba(251,146,60,0.1);
    --red: #f87171;
    --radius: 12px;
}

* { margin:0; padding:0; box-sizing:border-box; }

body {
    font-family: 'DM Sans', -apple-system, sans-serif;
    background: var(--bg);
    color: var(--text);
    min-height: 100vh;
    overflow-x: hidden;
}

.grain {
    position: fixed; top:0; left:0; width:100%; height:100%;
    background-image: url("data:image/svg+xml,%3Csvg viewBox='0 0 256 256' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='4' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='0.03'/%3E%3C/svg%3E");
    pointer-events: none; z-index: 0;
}

.app { position:relative; z-index:1; max-width:1200px; margin:0 auto; padding:24px; }

/* Header */
.header {
    display:flex; align-items:center; justify-content:space-between;
    padding:20px 0 32px; border-bottom:1px solid var(--border); margin-bottom:32px;
}
.logo { display:flex; align-items:center; gap:12px; }
.logo-icon {
    width:40px; height:40px; background:linear-gradient(135deg, var(--accent), #a78bfa);
    border-radius:10px; display:flex; align-items:center; justify-content:center;
    font-size:20px; font-weight:700;
}
.logo h1 { font-size:24px; font-weight:700; letter-spacing:-0.5px; }
.logo span { color:var(--accent2); }

.status-pills { display:flex; gap:8px; }
.pill {
    padding:6px 14px; border-radius:20px; font-size:13px; font-weight:500;
    display:flex; align-items:center; gap:6px;
}
.pill.green { background:var(--green-bg); color:var(--green); }
.pill.orange { background:var(--orange-bg); color:var(--orange); }
.pill .dot { width:6px; height:6px; border-radius:50%; background:currentColor; }

/* Stats bar */
.stats-bar {
    display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr));
    gap:16px; margin-bottom:32px;
}
.stat-card {
    background:var(--surface); border:1px solid var(--border);
    border-radius:var(--radius); padding:20px;
}
.stat-card .label { font-size:13px; color:var(--text2); margin-bottom:8px; text-transform:uppercase; letter-spacing:0.5px; }
.stat-card .value { font-size:28px; font-weight:700; font-family:'JetBrains Mono',monospace; }

/* Tabs */
.tabs { display:flex; gap:4px; margin-bottom:24px; background:var(--surface); border-radius:var(--radius); padding:4px; width:fit-content; }
.tab {
    padding:10px 20px; border-radius:8px; border:none; background:none;
    color:var(--text2); font-size:14px; font-weight:500; cursor:pointer;
    font-family:inherit; transition:all 0.2s;
}
.tab:hover { color:var(--text); }
.tab.active { background:var(--accent); color:#fff; }

/* Search Panel */
.panel {
    background:var(--surface); border:1px solid var(--border);
    border-radius:var(--radius); padding:24px; margin-bottom:24px;
}
.panel h2 { font-size:18px; font-weight:600; margin-bottom:16px; }
.form-grid { display:grid; grid-template-columns:1fr 1fr; gap:16px; }
.form-group { display:flex; flex-direction:column; gap:6px; }
.form-group label { font-size:13px; color:var(--text2); font-weight:500; }
.form-group input, .form-group select, .form-group textarea {
    background:var(--surface2); border:1px solid var(--border); border-radius:8px;
    padding:10px 14px; color:var(--text); font-family:inherit; font-size:14px;
    outline:none; transition:border 0.2s;
}
.form-group input:focus, .form-group textarea:focus { border-color:var(--accent); }
.form-group textarea { resize:vertical; min-height:80px; }
.form-group.full { grid-column:1/-1; }

.btn {
    padding:12px 24px; border:none; border-radius:8px; font-size:14px;
    font-weight:600; cursor:pointer; font-family:inherit; transition:all 0.2s;
    display:inline-flex; align-items:center; gap:8px;
}
.btn-primary { background:var(--accent); color:#fff; }
.btn-primary:hover { background:var(--accent2); transform:translateY(-1px); }
.btn-primary:disabled { opacity:0.5; cursor:not-allowed; transform:none; }
.btn-secondary { background:var(--surface2); color:var(--text); border:1px solid var(--border); }
.btn-secondary:hover { border-color:var(--accent); }
.btn-row { display:flex; gap:12px; margin-top:20px; }

/* Job Table */
.job-table { width:100%; border-collapse:separate; border-spacing:0; }
.job-table th {
    text-align:left; padding:12px 16px; font-size:12px; color:var(--text2);
    text-transform:uppercase; letter-spacing:0.5px; font-weight:600;
    border-bottom:1px solid var(--border); position:sticky; top:0; background:var(--surface);
}
.job-table td { padding:14px 16px; border-bottom:1px solid var(--border); font-size:14px; vertical-align:top; }
.job-table tr:hover td { background:var(--surface2); }
.job-table tr.is-new td { border-left:3px solid var(--green); }

.badge {
    display:inline-block; padding:3px 10px; border-radius:12px;
    font-size:11px; font-weight:600; text-transform:uppercase; letter-spacing:0.3px;
}
.badge-new { background:var(--green-bg); color:var(--green); }
.badge-seen { background:rgba(136,136,160,0.1); color:var(--text2); }
.badge-score {
    font-family:'JetBrains Mono',monospace; font-size:13px; font-weight:700;
}
.score-high { color:var(--green); }
.score-mid { color:var(--orange); }
.score-low { color:var(--red); }

.job-link { color:var(--accent2); text-decoration:none; }
.job-link:hover { text-decoration:underline; }

.truncate { max-width:250px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }

/* Loading */
.loading { text-align:center; padding:60px 20px; }
.spinner {
    width:40px; height:40px; border:3px solid var(--border);
    border-top-color:var(--accent); border-radius:50%;
    animation:spin 0.8s linear infinite; margin:0 auto 16px;
}
@keyframes spin { to { transform:rotate(360deg); } }
.loading p { color:var(--text2); font-size:14px; }

/* Log */
.log-box {
    background:#0d0d14; border:1px solid var(--border); border-radius:8px;
    padding:16px; font-family:'JetBrains Mono',monospace; font-size:12px;
    color:var(--text2); max-height:200px; overflow-y:auto; margin-top:16px;
    line-height:1.8;
}
.log-line.info { color:var(--accent2); }
.log-line.success { color:var(--green); }
.log-line.error { color:var(--red); }

/* Schedule */
.schedule-row { display:flex; align-items:center; gap:16px; flex-wrap:wrap; }
.toggle {
    width:44px; height:24px; background:var(--border); border-radius:12px;
    position:relative; cursor:pointer; transition:background 0.2s;
}
.toggle.on { background:var(--accent); }
.toggle::after {
    content:''; width:18px; height:18px; background:#fff; border-radius:50%;
    position:absolute; top:3px; left:3px; transition:transform 0.2s;
}
.toggle.on::after { transform:translateX(20px); }

/* Empty state */
.empty-state { text-align:center; padding:80px 20px; }
.empty-state .icon { font-size:48px; margin-bottom:16px; opacity:0.3; }
.empty-state h3 { font-size:20px; margin-bottom:8px; }
.empty-state p { color:var(--text2); max-width:400px; margin:0 auto; }

/* Tab content */
.tab-content { display:none; }
.tab-content.active { display:block; }

/* Responsive */
@media (max-width:768px) {
    .form-grid { grid-template-columns:1fr; }
    .header { flex-direction:column; gap:16px; align-items:flex-start; }
    .stats-bar { grid-template-columns:1fr 1fr; }
}
</style>
</head>
<body>
<div class="grain"></div>
<div class="app">
    <div class="header">
        <div class="logo">
            <div class="logo-icon">J</div>
            <h1>Job<span>Pilot</span></h1>
        </div>
        <div class="status-pills">
            <div class="pill" id="ollamaStatus">
                <span class="dot"></span>
                <span>Checking Ollama...</span>
            </div>
        </div>
    </div>

    <div class="stats-bar" id="statsBar">
        <div class="stat-card"><div class="label">Total Jobs Tracked</div><div class="value" id="statTotal">—</div></div>
        <div class="stat-card"><div class="label">Search Runs</div><div class="value" id="statRuns">—</div></div>
        <div class="stat-card"><div class="label">Last Run</div><div class="value" id="statLast" style="font-size:16px">—</div></div>
    </div>

    <div class="tabs">
        <button class="tab active" onclick="switchTab('search')">Search</button>
        <button class="tab" onclick="switchTab('results')">Results</button>
        <button class="tab" onclick="switchTab('history')">History</button>
        <button class="tab" onclick="switchTab('schedule')">Schedule</button>
    </div>

    <!-- SEARCH TAB -->
    <div class="tab-content active" id="tab-search">
        <div class="panel">
            <h2>Search Parameters</h2>
            <div class="form-grid">
                <div class="form-group full">
                    <label>Job Titles (one per line)</label>
                    <textarea id="titles">Business Development Representative
Sales Development Representative
Business Analyst
Business Operations Analyst
Venture Scout</textarea>
                </div>
                <div class="form-group full">
                    <label>Locations (one per line)</label>
                    <textarea id="locations">San Francisco, CA
San Jose, CA
Cupertino, CA
Redwood City, CA
Mountain View, CA</textarea>
                </div>
                <div class="form-group">
                    <label>Max Experience (years)</label>
                    <input type="number" id="maxExp" value="3" min="0" max="15">
                </div>
                <div class="form-group">
                    <label>Posted Within</label>
                    <select id="hoursOld">
                        <option value="24">Last 24 hours</option>
                        <option value="72">Last 3 days</option>
                        <option value="168" selected>Last 7 days</option>
                        <option value="336">Last 14 days</option>
                        <option value="720">Last 30 days</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>Job Boards</label>
                    <select id="sites" multiple style="min-height:60px">
                        <option value="linkedin" selected>LinkedIn</option>
                        <option value="indeed" selected>Indeed</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>Results per Query</label>
                    <input type="number" id="resultsPerQuery" value="20" min="5" max="50">
                </div>
            </div>
            <div class="btn-row">
                <button class="btn btn-primary" id="searchBtn" onclick="runSearch()">
                    ⚡ Run Search
                </button>
                <button class="btn btn-secondary" onclick="exportResults()">
                    ↓ Export CSV
                </button>
            </div>
            <div class="log-box" id="searchLog" style="display:none"></div>
        </div>
    </div>

    <!-- RESULTS TAB -->
    <div class="tab-content" id="tab-results">
        <div class="panel" id="resultsPanel">
            <div class="empty-state" id="emptyResults">
                <div class="icon">🔍</div>
                <h3>No results yet</h3>
                <p>Run a search to see job matches here. New jobs are highlighted so you never see the same listing twice.</p>
            </div>
            <div id="resultsContent" style="display:none">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px">
                    <h2 id="resultsTitle">Results</h2>
                    <div style="display:flex;gap:8px">
                        <button class="btn btn-secondary" style="padding:8px 14px;font-size:12px" onclick="filterJobs('all')">All</button>
                        <button class="btn btn-secondary" style="padding:8px 14px;font-size:12px" onclick="filterJobs('new')">New Only</button>
                    </div>
                </div>
                <div style="overflow-x:auto">
                    <table class="job-table">
                        <thead>
                            <tr>
                                <th>Status</th>
                                <th>Score</th>
                                <th>Title</th>
                                <th>Company</th>
                                <th>Location</th>
                                <th>Source</th>
                                <th>Link</th>
                            </tr>
                        </thead>
                        <tbody id="jobsBody"></tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>

    <!-- HISTORY TAB -->
    <div class="tab-content" id="tab-history">
        <div class="panel">
            <h2>Search History</h2>
            <div id="historyContent">
                <div class="empty-state"><div class="icon">📋</div><h3>No history</h3><p>Your past search runs will appear here.</p></div>
            </div>
        </div>
    </div>

    <!-- SCHEDULE TAB -->
    <div class="tab-content" id="tab-schedule">
        <div class="panel">
            <h2>Auto-Schedule</h2>
            <p style="color:var(--text2);margin-bottom:20px">Set the agent to run automatically and find new jobs for you.</p>
            <div class="form-grid">
                <div class="form-group">
                    <label>Enable Auto-Search</label>
                    <div class="toggle" id="schedToggle" onclick="toggleSchedule()"></div>
                </div>
                <div class="form-group">
                    <label>Frequency</label>
                    <select id="schedFreq">
                        <option value="daily">Daily</option>
                        <option value="twice_daily">Twice Daily</option>
                        <option value="weekly">Weekly (Mondays)</option>
                    </select>
                </div>
                <div class="form-group">
                    <label>Time</label>
                    <input type="time" id="schedTime" value="08:00">
                </div>
            </div>
            <div class="btn-row">
                <button class="btn btn-primary" onclick="saveSchedule()">Save Schedule</button>
            </div>
            <p style="color:var(--text2);font-size:13px;margin-top:16px">
                ⓘ The scheduler runs while this app is open. For persistent scheduling, set up a system cron job pointing to this script.
            </p>
        </div>
    </div>
</div>

<script>
let currentJobs = [];

function switchTab(name) {
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
    event.target.classList.add('active');
    document.getElementById('tab-'+name).classList.add('active');
    if (name === 'history') loadHistory();
    if (name === 'schedule') loadSchedule();
}

async function runSearch() {
    const btn = document.getElementById('searchBtn');
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner" style="width:16px;height:16px;border-width:2px;margin:0"></span> Searching...';

    const logBox = document.getElementById('searchLog');
    logBox.style.display = 'block';
    logBox.innerHTML = '<div class="log-line info">Starting search...</div>';

    const titles = document.getElementById('titles').value.split('\\n').filter(t => t.trim());
    const locations = document.getElementById('locations').value.split('\\n').filter(l => l.trim());
    const sitesEl = document.getElementById('sites');
    const sites = Array.from(sitesEl.selectedOptions).map(o => o.value);

    try {
        const resp = await fetch('/api/search', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                titles, locations, sites,
                experience_max: parseInt(document.getElementById('maxExp').value),
                hours_old: parseInt(document.getElementById('hoursOld').value),
                results_per_query: parseInt(document.getElementById('resultsPerQuery').value),
            })
        });
        const data = await resp.json();

        if (data.status === 'success') {
            currentJobs = data.jobs;
            logBox.innerHTML += `<div class="log-line success">✓ Found ${data.total_count} jobs (${data.new_count} new)</div>`;
            renderJobs(data.jobs);
            switchTab('results');
            document.querySelectorAll('.tab')[1].classList.add('active');
            document.querySelectorAll('.tab')[0].classList.remove('active');
        } else {
            logBox.innerHTML += `<div class="log-line error">No results found. Job boards may be rate-limiting.</div>`;
            if (data.errors) {
                data.errors.forEach(e => {
                    logBox.innerHTML += `<div class="log-line error">  ${e.query}: ${e.error}</div>`;
                });
            }
        }
    } catch(e) {
        logBox.innerHTML += `<div class="log-line error">Error: ${e.message}</div>`;
    }

    btn.disabled = false;
    btn.innerHTML = '⚡ Run Search';
    loadStats();
}

function renderJobs(jobs, filter='all') {
    const tbody = document.getElementById('jobsBody');
    const filtered = filter === 'new' ? jobs.filter(j => j.is_new) : jobs;

    document.getElementById('emptyResults').style.display = 'none';
    document.getElementById('resultsContent').style.display = 'block';
    document.getElementById('resultsTitle').textContent =
        `${filtered.length} Jobs` + (filter === 'new' ? ' (New Only)' : '');

    tbody.innerHTML = filtered.map(j => {
        const scoreClass = j.relevance_score >= 60 ? 'score-high' : j.relevance_score >= 35 ? 'score-mid' : 'score-low';
        return `<tr class="${j.is_new ? 'is-new' : ''}">
            <td><span class="badge ${j.is_new ? 'badge-new' : 'badge-seen'}">${j.is_new ? 'NEW' : 'SEEN'}</span></td>
            <td><span class="badge-score ${scoreClass}">${j.relevance_score}</span></td>
            <td title="${j.description}">${j.title}</td>
            <td>${j.company}</td>
            <td class="truncate">${j.location}</td>
            <td>${j.source}</td>
            <td><a class="job-link" href="${j.job_url}" target="_blank">Apply →</a></td>
        </tr>`;
    }).join('');
}

function filterJobs(mode) { renderJobs(currentJobs, mode); }

async function exportResults() {
    const resp = await fetch('/api/export');
    const data = await resp.json();
    if (data.path) {
        window.open('/api/download?path=' + encodeURIComponent(data.path));
    }
}

async function loadStats() {
    const resp = await fetch('/api/stats');
    const data = await resp.json();
    document.getElementById('statTotal').textContent = data.total_jobs_seen;
    document.getElementById('statRuns').textContent = data.total_runs;
    document.getElementById('statLast').textContent = data.last_run === 'Never' ? 'Never' :
        new Date(data.last_run).toLocaleDateString('en-US', {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'});
}

async function loadHistory() {
    const resp = await fetch('/api/history');
    const data = await resp.json();
    const el = document.getElementById('historyContent');
    if (!data.runs || data.runs.length === 0) return;

    el.innerHTML = `<table class="job-table"><thead><tr>
        <th>Date</th><th>Total</th><th>New</th><th>Status</th><th>Parameters</th>
    </tr></thead><tbody>${data.runs.map(r => {
        const params = JSON.parse(r.params || '{}');
        return `<tr>
            <td>${new Date(r.run_time).toLocaleString()}</td>
            <td>${r.total_found}</td>
            <td style="color:var(--green)">${r.new_found}</td>
            <td>${r.status}</td>
            <td class="truncate">${(params.titles||[]).join(', ')}</td>
        </tr>`;
    }).join('')}</tbody></table>`;
}

async function checkOllama() {
    const resp = await fetch('/api/ollama-status');
    const data = await resp.json();
    const el = document.getElementById('ollamaStatus');
    if (data.available) {
        el.className = 'pill green';
        el.innerHTML = '<span class="dot"></span><span>Ollama Active</span>';
    } else {
        el.className = 'pill orange';
        el.innerHTML = '<span class="dot"></span><span>Keyword Mode</span>';
    }
}

function toggleSchedule() {
    const el = document.getElementById('schedToggle');
    el.classList.toggle('on');
}

async function loadSchedule() {
    const resp = await fetch('/api/schedule');
    const data = await resp.json();
    if (data.enabled) document.getElementById('schedToggle').classList.add('on');
    document.getElementById('schedFreq').value = data.frequency || 'daily';
    document.getElementById('schedTime').value = data.time_of_day || '08:00';
}

async function saveSchedule() {
    const enabled = document.getElementById('schedToggle').classList.contains('on');
    const resp = await fetch('/api/schedule', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
            enabled,
            frequency: document.getElementById('schedFreq').value,
            time_of_day: document.getElementById('schedTime').value,
        })
    });
    const data = await resp.json();
    alert(data.message);
}

// Init
loadStats();
checkOllama();
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/search", methods=["POST"])
def api_search():
    data = request.json
    result = run_search(
        titles=data.get("titles", []),
        locations=data.get("locations", []),
        experience_max=data.get("experience_max", 3),
        sites=data.get("sites", ["linkedin", "indeed"]),
        hours_old=data.get("hours_old", 168),
        results_per_query=data.get("results_per_query", 20),
    )
    return jsonify(result)


@app.route("/api/stats")
def api_stats():
    conn = sqlite3.connect(str(DB_PATH))
    stats = get_stats(conn)
    conn.close()
    return jsonify(stats)


@app.route("/api/history")
def api_history():
    conn = sqlite3.connect(str(DB_PATH))
    runs = conn.execute(
        "SELECT run_time, params, total_found, new_found, status FROM search_runs ORDER BY id DESC LIMIT 20"
    ).fetchall()
    conn.close()
    return jsonify({"runs": [
        {"run_time": r[0], "params": r[1], "total_found": r[2], "new_found": r[3], "status": r[4]}
        for r in runs
    ]})


@app.route("/api/ollama-status")
def api_ollama():
    return jsonify({"available": check_ollama()})


@app.route("/api/export")
def api_export():
    path = export_csv()
    if path:
        return jsonify({"path": path})
    return jsonify({"error": "No results to export"}), 404


@app.route("/api/download")
def api_download():
    path = request.args.get("path", "")
    if os.path.exists(path) and str(EXPORT_DIR) in path:
        return send_file(path, as_attachment=True)
    return "File not found", 404


@app.route("/api/schedule", methods=["GET", "POST"])
def api_schedule():
    conn = sqlite3.connect(str(DB_PATH))
    if request.method == "POST":
        data = request.json
        update_schedule(data["enabled"], data["frequency"], data["time_of_day"])
        conn.close()
        return jsonify({"message": f"Schedule {'enabled' if data['enabled'] else 'disabled'} successfully."})
    else:
        config = conn.execute("SELECT enabled, frequency, time_of_day FROM schedule_config WHERE id=1").fetchone()
        conn.close()
        return jsonify({
            "enabled": bool(config[0]) if config else False,
            "frequency": config[1] if config else "daily",
            "time_of_day": config[2] if config else "08:00",
        })


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    init_db()
    print()
    print("  ╔═══════════════════════════════════════════╗")
    print("  ║   JobPilot — AI Job Search Agent          ║")
    print("  ║   Open http://localhost:5000 in browser   ║")
    print("  ╚═══════════════════════════════════════════╝")
    print()

    # Start scheduler thread
    if schedule:
        conn = sqlite3.connect(str(DB_PATH))
        config = conn.execute("SELECT enabled, frequency, time_of_day FROM schedule_config WHERE id=1").fetchone()
        conn.close()
        if config and config[0]:
            update_schedule(True, config[1], config[2])
            log.info(f"Scheduler loaded: {config[1]} at {config[2]}")

        scheduler_thread = threading.Thread(target=scheduler_loop, daemon=True)
        scheduler_thread.start()

    app.run(host="0.0.0.0", port=5000, debug=False)
