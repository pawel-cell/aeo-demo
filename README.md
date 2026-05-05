# AEO Demo

Minimal working demo of an **Answer Engine Optimization** platform for local service businesses. Track how a business (HVAC, plumbing, lawn care, etc.) shows up in AI answer engines like Perplexity when local prospects ask for recommendations.

**Two interfaces, one database:**
- **Web UI** — FastAPI + server-rendered HTML at `http://localhost:8000`
- **Discord bot** — slash commands (`/add`, `/list`, `/audit`, `/results`, `/prompts`)

Both share the same SQLite file, so adding a business in Discord shows up in the web UI and vice versa.

## What it does

1. Add a local business (name, website, city, service category, competitors)
2. App auto-generates ~7 prompts covering discovery / comparison / emergency / review / pricing intents
3. Run an audit → each prompt is queried against Perplexity (or mocked)
4. Results show per-prompt: was the business mentioned? in what position? which competitors got named?
5. Share-of-voice % computed across all queries

## Quickstart

```bash
git clone https://github.com/pawel-cell/aeo-demo.git
cd aeo-demo
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # MOCK_MODE=1 by default — no keys needed
```

### Web UI

```bash
python main.py
# open http://localhost:8000
```

### Discord bot

1. Create an application at https://discord.com/developers/applications
2. Bot tab → create bot → copy the **token** into `.env` as `DISCORD_BOT_TOKEN=...`
3. OAuth2 → URL Generator → scopes: `bot` + `applications.commands`, permissions: `Send Messages`, `Embed Links`, `Use Slash Commands` → open the generated URL to invite the bot to your server (or enable DMs).
4. Run:
   ```bash
   python bot.py
   ```
5. In Discord: type `/help` to see commands.

The web UI and the bot can run side-by-side — they talk to the same `aeo.db`.

## Going live (optional)

Edit `.env`:
```
MOCK_MODE=0
PERPLEXITY_API_KEY=pplx-...
```

Perplexity `sonar-pro` costs ~$0.003 per query. 7 prompts ≈ $0.02 per audit.

## File layout

```
core.py          # Shared business logic: db, prompt generation, Perplexity adapter, audit runner
main.py          # FastAPI web UI (imports core)
bot.py           # Discord bot (imports core)
templates/       # Jinja2 templates for the web UI
```

## Adding more engines

Only Perplexity is wired. To add ChatGPT / Claude / Gemini / Google AIO, add another async function alongside `query_perplexity` in `core.py` and call it from `run_audit`. The `engine_queries.engine` column already supports any string.
