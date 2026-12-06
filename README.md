# CrossFit Home WOD Adapter

Lightweight Dockerized app that:
- Fetches the CrossFit.com Workout of the Day (via unofficial API)
- Adapts it to your available equipment and physical limitations using researched substitution principles (CrossFit FAQ, community guides)
- Allows logging results
- Helps track progress across varied WODs

## Features
- Dark theme single-page frontend
- SQLite for persistence (no external DB)
- Equipment-aware + limitation-aware substitutions
- Simple progress view based on logged history

## Equipment Profile (default)
- Barbell & weights
- Squat rack with pull-up bar
- Cable row
- Lat pulldown
- TRX
- Dumbbells 1kg–25kg (2.5kg increments)
- 8kg slam ball
- Ab wheel
- Bench
- Dip attachments
- Floor / pull-up bar / dip ab work
- **Stationary bike** (preferred for all monostructural cardio: air bike, ski erg, rower, running)

**Limitation example:** Cannot perform barbell overhead squat.

## Substitutions
Based on official CrossFit substitution guidance and established community practices (preserve stimulus: same movement pattern, similar load/volume effect). Mapped from known sources rather than invented. Stationary bike is the default substitute for air bike, ski erg, rower, and running (time- or calorie-matched).

## Quick Start (Docker)
```bash
docker build -t crossfit-home-wod .
docker run -p 8000:8000 -v $(pwd)/data:/app/data crossfit-home-wod
```
Then open http://localhost:8000

## Development
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Data persists in `./data/workouts.db`.

## Notes
- WOD source: https://wod-crossfit.fly.dev (unofficial)
- Always consult a coach for personal scaling if needed.
- Progress tracking is practical (history + notes) given varied daily programming; not a perfect mathematical model.
