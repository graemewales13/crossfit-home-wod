import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional
import re

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="CrossFit Home WOD")

DATA_DIR = Path("/app/data") if Path("/app/data").exists() else Path("./data")
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "workouts.db"

SUBS_PATH = Path(__file__).parent / "substitutions.json"
with open(SUBS_PATH) as f:
    SUBS = json.load(f)

DEFAULT_MILE_PACE_MIN = 8.0

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT,
                original_wod TEXT,
                adapted_wod TEXT,
                total_time TEXT,
                exercise_weights TEXT,
                notes TEXT,
                created_at TEXT
            )
        """)
        conn.commit()

init_db()

def scrape_crossfit_wod(date: Optional[str] = None) -> dict:
    try:
        if date:
            url = f"https://www.crossfit.com/workout/{date[:4]}/{date[5:7]}/"
        else:
            url = "https://www.crossfit.com/"
        r = httpx.get(url, timeout=15, follow_redirects=True)
        r.raise_for_status()
        text = r.text

        title_match = re.search(r"###\s*\[(.*?)\]", text)
        title = title_match.group(1) if title_match else "WOD"

        wod_match = re.search(r"###\s*\[.*?\]\(/\d+\)\s*\n\s*\n(.*?)(?=\*\*Stimulus|\*\*Find a gym|Loading\.\.\.|$)", text, re.DOTALL)
        raw = wod_match.group(1).strip() if wod_match else "Could not parse WOD"

        context_parts = []
        for heading in ["Stimulus and Strategy", "Intermediate option", "Beginner option"]:
            pattern = rf"\*\*{heading}\*\*[\s\S]*?(?=\*\*|###|Find a gym|Loading|$)"
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                cleaned = re.sub(r"<[^>]+>", "", match.group(0))
                cleaned = re.sub(r"\s+", " ", cleaned).strip()
                context_parts.append(cleaned)
        context = "\n\n".join(context_parts) if context_parts else "(No additional context found)"

        return {
            "title": title,
            "raw": raw,
            "context": context,
            "url": str(r.url),
            "date": datetime.now().isoformat()
        }
    except Exception as e:
        return {
            "title": "Error",
            "raw": f"Could not scrape CrossFit.com: {e}",
            "context": "",
            "url": "",
            "date": ""
        }

def meters_to_bike_time(meters: float) -> str:
    miles = meters / 1609.34
    minutes = miles * DEFAULT_MILE_PACE_MIN
    mins = int(minutes)
    secs = int((minutes - mins) * 60)
    return f"{mins}:{secs:02d} on stationary bike (hard effort)"

def get_suggestions(line: str) -> list:
    low = line.lower()
    suggestions = []
    for key, info in SUBS["movements"].items():
        if key.replace("_", " ") in low or key in low:
            for sub in info.get("substitutes", []):
                name = sub.get("name", "")
                if name and name not in suggestions:
                    suggestions.append(name)
    if "pull" in low:
        suggestions.extend(["TRX row", "Lat pulldown", "Inverted row", "Dumbbell row"])
    if "squat" in low:
        suggestions.extend(["Goblet squat", "Air squat", "DB squat"])
    if "clean" in low or "snatch" in low:
        suggestions.extend(["Dumbbell clean", "Dumbbell snatch", "Hang power clean"])
    return list(dict.fromkeys(suggestions))[:6]

def adapt_wod(raw: str) -> str:
    adapted = []
    adapted.append("=== ADAPTED FOR YOUR SETUP ===")
    adapted.append("(Only missing equipment or stated limitations. Stationary bike for all cardio.)")
    adapted.append(f"(Bike time for runs uses a default {DEFAULT_MILE_PACE_MIN} min/mile pace.)")
    adapted.append("")
    for line in raw.splitlines():
        low = line.lower()
        matched = False
        run_match = re.search(r"(\d[\d,]*)\s*(m|meter|metre|mile)", low)
        if "run" in low and run_match:
            num = float(run_match.group(1).replace(",", ""))
            unit = run_match.group(2)
            meters = num * 1609.34 if "mile" in unit else num
            bike_time = meters_to_bike_time(meters)
            adapted.append(f"  → {line.strip()}  |  Use: {bike_time}")
            matched = True
        else:
            for key, info in SUBS["movements"].items():
                if key.replace("_", " ") in low or key in low or key.replace("_", "") in low:
                    for sub in info["substitutes"]:
                        if info.get("always_substitute"):
                            name = sub['name']
                            if "stationary bike" in name.lower() and "run" in low:
                                continue
                            adapted.append(f"  → {line.strip()}  |  Use: {name}")
                            if "notes" in sub:
                                adapted.append(f"     ({sub['notes']})")
                            matched = True
                            break
                        else:
                            adapted.append(line)
                            matched = True
                            break
                    if matched:
                        break
        if not matched:
            adapted.append(line)
    adapted.append("")
    adapted.append("Principle: Only adapt for missing equipment or stated limitations. Preserve stimulus.")
    return "\n".join(adapted)

@app.get("/", response_class=HTMLResponse)
async def home():
    wod = scrape_crossfit_wod()
    adapted = adapt_wod(wod["raw"])
    context = wod.get("context", "")
    lines = [l for l in adapted.splitlines() if l.strip() and not l.startswith("===") and not l.startswith("(") and not l.startswith("Principle")]
    swap_html = ""
    for i, line in enumerate(lines):
        suggestions = get_suggestions(line)
        options = "<option value=\"\">-- keep or choose easier --</option>"
        for s in suggestions:
            options += f"<option value=\"{s}\">{s}</option>"
        swap_html += f"""
        <div style="margin:8px 0; display:flex; gap:8px; align-items:center;">
          <span style="flex:1;">{line}</span>
          <select id="swap-{i}" style="width:220px;">{options}</select>
          <input type="text" id="custom-{i}" placeholder="or type custom" style="width:140px;">
        </div>
        """
    html = f"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Home WOD</title>
<style>
body {{ background: #0f0f0f; color: #e0e0e0; font-family: system-ui, sans-serif; margin: 0; padding: 20px; }}
.container {{ max-width: 900px; margin: 0 auto; }}
h1 {{ color: #ff6b35; }}
.card {{ background: #1a1a1a; border-radius: 12px; padding: 20px; margin: 15px 0; border: 1px solid #333; }}
pre {{ white-space: pre-wrap; background: #111; padding: 15px; border-radius: 8px; overflow-x: auto; }}
.context {{ background: #1f1f1f; padding: 15px; border-radius: 8px; font-size: 0.95rem; line-height: 1.5; }}
button, input, textarea, select {{ background: #2a2a2a; color: #fff; border: 1px solid #444; padding: 10px; border-radius: 6px; font-size: 1rem; }}
button {{ background: #ff6b35; border: none; cursor: pointer; font-weight: bold; }}
button:hover {{ background: #e55a2b; }}
.history {{ margin-top: 30px; }}
a {{ color: #ff6b35; }}
</style>
</head>
<body>
<div class="container">
  <h1>💪 Home WOD Adapter</h1>
  <div class="card">
    <h2>{wod['title']}</h2>
    {f'<p><a href="{wod["url"]}" target="_blank">View on CrossFit.com</a></p>' if wod.get('url') else ''}
    <h3>Original</h3>
    <pre>{wod['raw']}</pre>
    <h3>Context / Stimulus & Strategy</h3>
    <div class="context"><pre>{context}</pre></div>
    <h3>Adapted — choose easier option or type custom</h3>
    <div id="adapted-lines">{swap_html}</div>
    <button onclick="applySwaps()" style="margin-top:10px;">Apply Swaps</button>
    <pre id="final-adapted" style="margin-top:15px;">{adapted}</pre>
  </div>
  <div class="card">
    <h3>Log Result</h3>
    <form method="post" action="/log">
      <input type="hidden" name="original" value="{wod['raw'].replace('"', '"')}">
      <input type="hidden" name="adapted" id="adapted-input" value="{adapted.replace('"', '"')}">
      <label>Total time:</label><br>
      <input type="text" name="total_time" style="width:100%; margin:8px 0;" placeholder="e.g. 12:34"><br>
      <label>Weights used (exercise: weight, one per line):</label><br>
      <textarea name="exercise_weights" rows="5" style="width:100%; margin:8px 0;" placeholder="hang squat clean: 60kg\npull-ups: bodyweight\ndips: bodyweight"></textarea><br>
      <label>Notes:</label><br>
      <textarea name="notes" rows="2" style="width:100%; margin:8px 0;"></textarea><br>
      <button type="submit">Save Log</button>
    </form>
  </div>
  <div class="card history">
    <h3>Progress / History</h3>
    <div id="history"></div>
  </div>
</div>
<script>
function applySwaps() {{
  const lines = document.querySelectorAll('#adapted-lines > div');
  let final = [];
  lines.forEach((div, i) => {{
    const original = div.querySelector('span').textContent;
    const sel = document.getElementById('swap-' + i);
    const custom = document.getElementById('custom-' + i).value.trim();
    const chosen = custom || (sel && sel.value);
    if (chosen) {{
      final.push(original + '  |  Swapped to: ' + chosen);
    }} else {{
      final.push(original);
    }}
  }});
  const text = final.join('\\n');
  document.getElementById('final-adapted').textContent = text;
  document.getElementById('adapted-input').value = text;
}}
async function loadHistory() {{
  const res = await fetch('/history');
  const data = await res.json();
  const el = document.getElementById('history');
  if (!data.length) {{ el.innerHTML = '<p>No logs yet.</p>'; return; }}
  el.innerHTML = data.map(l => `
    <div style="margin:10px 0; padding:10px; background:#222; border-radius:8px;">
      <strong>${{l.date || l.created_at}}</strong><br>
      Time: ${{l.total_time || '-'}}<br>
      Weights:<br><pre style="margin:4px 0; white-space:pre-wrap;">${{l.exercise_weights || '-'}}</pre>
      Notes: ${{l.notes || '-'}}<br>
      <small>Adapted from: ${{l.original_wod?.slice(0,80)}}...</small>
    </div>
  `).join('');
}}
loadHistory();
</script>
</body>
</html>
"""
    return HTMLResponse(html)

@app.post("/log")
async def log_result(original: str = Form(...), adapted: str = Form(...), total_time: str = Form(""), exercise_weights: str = Form(""), notes: str = Form("")):
    with get_db() as conn:
        conn.execute(
            "INSERT INTO logs (date, original_wod, adapted_wod, total_time, exercise_weights, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (datetime.now().strftime("%Y-%m-%d"), original, adapted, total_time, exercise_weights, notes, datetime.now().isoformat())
        )
        conn.commit()
    return HTMLResponse('<script>window.location="/";</script>')

@app.get("/history")
async def history():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM logs ORDER BY created_at DESC LIMIT 50").fetchall()
        return JSONResponse([dict(r) for r in rows])

@app.get("/api/wod")
async def api_wod():
    return scrape_crossfit_wod()
