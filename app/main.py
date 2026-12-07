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
        now = datetime.now()
        year = date[:4] if date else str(now.year)
        month = date[5:7] if date else f"{now.month:02d}"
        url = f"https://www.crossfit.com/workout/{year}/{month}/"
        r = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        text = r.text

        # Try multiple patterns for the first WOD block
        patterns = [
            r"###\s*\[(.*?)\]\(/(\d+)\)([\s\S]*?)(?=###\s*\[|Loading\.\.\.|$)",
            r"<h3[^>]*>.*?<a[^>]*href=\"/(\d+)\"[^>]*>(.*?)</a>.*?</h3>([\s\S]*?)(?=<h3|$)",
            r"(/26\d{4})([\s\S]{50,2000}?Stimulus and Strategy)"
        ]

        title = "WOD"
        block = ""
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                if len(m.groups()) >= 2:
                    title = m.group(1) if m.group(1) else m.group(2)
                    block = m.group(0)
                else:
                    block = m.group(0)
                break

        if not block:
            # Fallback: grab a chunk after the first date-like number
            m = re.search(r"(26\d{4})([\s\S]{100,4000})", text)
            if m:
                title = m.group(1)
                block = m.group(0)

        if not block:
            return {"title": "No WOD", "raw": "Could not parse page. Check CrossFit.com manually.", "context": "", "url": url, "date": ""}

        block_clean = re.sub(r"<[^>]+>", "", block)
        block_clean = re.sub(r"&nbsp;", " ", block_clean)

        raw_match = re.search(r"(.*?)(?=Stimulus and Strategy|Intermediate option|Beginner option|Resources|Find a gym|$)", block_clean, re.DOTALL | re.IGNORECASE)
        raw = raw_match.group(1).strip() if raw_match else block_clean.strip()
        raw = re.sub(r"\n{3,}", "\n\n", raw)

        context_parts = []
        for heading in ["Stimulus and Strategy", "Intermediate option", "Beginner option", "Resources"]:
            pattern = rf"{re.escape(heading)}[\s\S]*?(?=Stimulus|Intermediate|Beginner|Resources|Find a gym|###|$)
"
            match = re.search(pattern, block_clean, re.IGNORECASE)
            if match:
                context_parts.append(match.group(0).strip())
        context = "\n\n".join(context_parts) if context_parts else "(No additional context found)"

        return {
            "title": title,
            "raw": raw or "Could not extract workout text",
            "context": context,
            "url": url,
            "date": datetime.now().isoformat()
        }
    except Exception as e:
        return {
            "title": "Error",
            "raw": f"Could not scrape CrossFit.com: {str(e)}",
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
    exercise_html = ""
    for i, line in enumerate(lines):
        suggestions = get_suggestions(line)
        options = "<option value=\"\">-- keep / swap --</option>"
        for s in suggestions:
            options += f"<option value=\"{s}\">{s}</option>"
        exercise_html += f"""
        <div style="margin:10px 0; padding:12px; background:#222; border-radius:8px;">
          <div style="font-weight:500; margin-bottom:6px;">{line}</div>
          <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">
            <select id="swap-{i}" style="flex:1; min-width:160px;">{options}</select>
            <input type="text" id="custom-{i}" placeholder="custom swap" style="flex:1; min-width:120px;">
            <input type="number" id="weight-{i}" placeholder="kg" step="0.5" min="0" style="width:100px;">
            <span style="opacity:0.7;">kg</span>
          </div>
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
.context {{ background: #1f1f1f; padding: 15px; border-radius: 8px; font-size: 0.95rem; line-height: 1.5; white-space: pre-wrap; max-height: 400px; overflow-y: auto; }}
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
    <h3>Context / Stimulus & Strategy</h3>
    <div class="context">{context or "(Loading context...)"}</div>
    <h3 style="margin-top:20px;">Today's Workout</h3>
    <div id="exercises">{exercise_html}</div>
    <button type="button" onclick="applyAndPrepare()" style="margin-top:12px;">Update Swaps & Weights</button>
  </div>
  <div class="card">
    <h3>Log Result</h3>
    <form method="post" action="/log">
      <input type="hidden" name="original" value="{wod['raw'].replace('"', '"')}">
      <input type="hidden" name="adapted" id="adapted-input" value="{adapted.replace('"', '"')}">
      <input type="hidden" name="exercise_weights" id="weights-input" value="">
      <label>Total time:</label><br>
      <input type="text" name="total_time" style="width:100%; margin:8px 0;" placeholder="e.g. 12:34"><br>
      <label>Notes:</label><br>
      <textarea name="notes" rows="2" style="width:100%; margin:8px 0;"></textarea><br>
      <button type="submit">Submit Log</button>
    </form>
  </div>
  <div class="card history">
    <h3>Progress / History</h3>
    <div id="history"></div>
  </div>
</div>
<script>
function applyAndPrepare() {{
  const lines = document.querySelectorAll('#exercises > div');
  let final = [];
  let weights = [];
  lines.forEach((div, i) => {{
    const original = div.querySelector('div').textContent;
    const sel = document.getElementById('swap-' + i);
    const custom = document.getElementById('custom-' + i).value.trim();
    const weight = document.getElementById('weight-' + i).value.trim();
    const chosen = custom || (sel && sel.value);
    let display = original;
    if (chosen) display += '  |  ' + chosen;
    if (weight) {{
      display += '  |  ' + weight + 'kg';
      weights.push(original.split('|')[0].trim() + ': ' + weight + 'kg');
    }}
    final.push(display);
  }});
  document.getElementById('adapted-input').value = final.join('\\n');
  document.getElementById('weights-input').value = weights.join('\\n');
  alert('Swaps and weights updated. Enter time and hit Submit Log.');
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
      Notes: ${{l.notes || '-'}}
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
