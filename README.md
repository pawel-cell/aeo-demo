# AEO Demo

Minimal working demo of an **Answer Engine Optimization** platform for local service businesses. Single-file FastAPI + SQLite + htmx-free server-rendered HTML.

## What it does

1. Add a local business (name, website, city, service category, competitors)
2. App auto-generates ~7 prompts covering discovery / comparison / emergency / review / pricing intents
3. Click **Run audit** → each prompt is queried against Perplexity (or mocked)
4. Results show per-prompt: did your business get mentioned? in what position? which competitors got named?
5. Share-of-voice % computed across all queries

## Setup

```bash
cd /root/aeo-demo
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # MOCK_MODE=1 by default
python main.py
```

Open http://localhost:8000

## Going live (optional)

In `.env` set:
```
MOCK_MODE=0
PERPLEXITY_API_KEY=pplx-...
```

Perplexity `sonar-pro` costs ~$0.003 per query. 7 prompts ≈ $0.02 per audit.

## Adding more engines

Only Perplexity is wired. To add ChatGPT / Claude / Gemini / Google AIO, add another async function like `query_perplexity` in `main.py` and call it from `run_audit`. The `engine_queries.engine` column already supports any string.
