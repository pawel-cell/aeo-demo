"""
Discord bot for AEO Demo.
Slash commands let you add businesses, list them, run audits, and view results — all from Discord.
Shares the same SQLite DB as main.py so data is live across both interfaces.

Requires DISCORD_BOT_TOKEN in .env. Bot needs the "applications.commands" scope and at least
"Send Messages" + "Embed Links" permissions in the server/DM.
"""

import asyncio
import os
from datetime import datetime

import discord
from discord import app_commands
from discord.ext import commands

from core import (
    MOCK_MODE, init_db,
    create_business, get_business, list_businesses, list_prompts,
    run_audit, get_audit_details, get_latest_audit,
)

DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")

intents = discord.Intents.default()
intents.message_content = False  # slash commands don't need this
bot = commands.Bot(command_prefix="!", intents=intents)


# ───────────────────────── Embed helpers ─────────────────────────

BRAND_COLOR = 0x1a1a1a
OK_COLOR = 0x10b981
MOCK_COLOR = 0xf59e0b


def business_embed(b: dict) -> discord.Embed:
    emb = discord.Embed(
        title=b["name"],
        description=f"{b['service_category']} · {b['city']}, {b['state']}",
        color=BRAND_COLOR,
        url=b["website_url"] if b["website_url"].startswith("http") else None,
    )
    emb.add_field(name="Competitors",
                  value=", ".join(b["competitors"]) if b["competitors"] else "_none_",
                  inline=False)
    emb.add_field(name="ID", value=f"`{b['id'][:8]}`", inline=True)
    if b.get("last_audit"):
        sov = b["last_audit"].get("sov_pct")
        emb.add_field(
            name="Latest SoV",
            value=f"**{sov:.1f}%**" if sov is not None else "—",
            inline=True,
        )
    return emb


def audit_embed(details: dict) -> discord.Embed:
    a = details["audit"]
    b = details["business"]
    sov = a.get("sov_pct") or 0

    color = OK_COLOR if sov >= 50 else BRAND_COLOR
    emb = discord.Embed(
        title=f"Audit results — {b['name']}",
        description=(
            f"**{sov:.1f}%** share of voice · "
            f"{a['total_mentions']}/{a['total_queries']} queries mentioned you"
        ),
        color=color,
        timestamp=datetime.fromisoformat(a["started_at"]),
    )

    # SoV breakdown as a bar chart using unicode blocks
    bar_lines = []
    for s in details["sov_pcts"][:6]:
        is_client = s["name"] == b["name"]
        filled = int(round(s["pct"] / 5))  # 20 chars max = 100%
        bar = "█" * filled + "░" * (20 - filled)
        prefix = "👉 " if is_client else "   "
        bar_lines.append(f"{prefix}`{bar}` {s['pct']:>5.1f}%  {s['name']}")
    emb.add_field(name="Share of voice", value="\n".join(bar_lines), inline=False)

    # Per-prompt summary (keep short — Discord field value limit is 1024)
    lines = []
    for q in details["queries"][:10]:
        mark = "✅" if q["client_mentioned"] else "❌"
        pos = f"#{q['client_position']}" if q["client_position"] else "—"
        prompt_short = q["prompt_text"][:55] + ("…" if len(q["prompt_text"]) > 55 else "")
        lines.append(f"{mark} `{pos:>3}` {prompt_short}")
    emb.add_field(name="Per-prompt results", value="\n".join(lines) or "_no queries_",
                  inline=False)

    mode = "MOCK" if MOCK_MODE else "LIVE · Perplexity"
    emb.set_footer(text=f"Audit {a['id'][:8]} · {mode}")
    return emb


# ───────────────────────── Modal for adding a business ─────────────────────────

class AddBusinessModal(discord.ui.Modal, title="Add a business"):
    name = discord.ui.TextInput(label="Business name",
                                placeholder="Tulsa Comfort HVAC", max_length=100)
    website_url = discord.ui.TextInput(label="Website URL",
                                       placeholder="https://tulsacomfort.com", max_length=200)
    location = discord.ui.TextInput(label="City, State",
                                    placeholder="Tulsa, OK", max_length=100)
    service_category = discord.ui.TextInput(label="Service category",
                                            placeholder="HVAC", max_length=50)
    competitors = discord.ui.TextInput(label="Competitors (comma-separated)",
                                       placeholder="Airco Service, Air Assurance",
                                       required=False, max_length=400,
                                       style=discord.TextStyle.paragraph)

    async def on_submit(self, interaction: discord.Interaction):
        # Parse "City, State"
        loc = str(self.location).split(",", 1)
        if len(loc) != 2:
            await interaction.response.send_message(
                "❌ Location must be `City, State` (e.g. `Tulsa, OK`)", ephemeral=True)
            return
        city, state = loc[0].strip(), loc[1].strip()
        competitor_list = [c.strip() for c in str(self.competitors).split(",") if c.strip()]

        bid = create_business(
            name=str(self.name), website_url=str(self.website_url),
            city=city, state=state,
            service_category=str(self.service_category),
            competitors=competitor_list,
        )
        b = get_business(bid)
        b["last_audit"] = None
        emb = business_embed(b)
        emb.description = (emb.description or "") + "\n_✨ Created with 7 prompts generated._"
        await interaction.response.send_message(embed=emb, view=BusinessActions(bid))


# ───────────────────────── Per-business action view ─────────────────────────

class BusinessActions(discord.ui.View):
    def __init__(self, business_id: str):
        super().__init__(timeout=600)
        self.business_id = business_id

    @discord.ui.button(label="Run audit", style=discord.ButtonStyle.primary, emoji="🔎")
    async def run_audit_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(thinking=True)
        try:
            audit_id = await run_audit(self.business_id)
            details = get_audit_details(audit_id)
            await interaction.followup.send(embed=audit_embed(details))
        except Exception as e:
            await interaction.followup.send(f"❌ Audit failed: `{e}`", ephemeral=True)

    @discord.ui.button(label="View prompts", style=discord.ButtonStyle.secondary, emoji="📝")
    async def prompts_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        prompts = list_prompts(self.business_id)
        lines = [f"**{p['intent']}** — {p['text']}" for p in prompts]
        await interaction.response.send_message(
            "**Prompts:**\n" + "\n".join(lines), ephemeral=True)

    @discord.ui.button(label="Last audit", style=discord.ButtonStyle.secondary, emoji="📊")
    async def last_audit_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        last = get_latest_audit(self.business_id)
        if not last:
            await interaction.response.send_message(
                "No audits yet. Click **Run audit** first.", ephemeral=True)
            return
        details = get_audit_details(last["id"])
        await interaction.response.send_message(embed=audit_embed(details), ephemeral=True)


# ───────────────────────── Slash commands ─────────────────────────

@bot.tree.command(name="add", description="Add a local business to track")
async def cmd_add(interaction: discord.Interaction):
    await interaction.response.send_modal(AddBusinessModal())


@bot.tree.command(name="list", description="List tracked businesses")
async def cmd_list(interaction: discord.Interaction):
    businesses = list_businesses()
    if not businesses:
        await interaction.response.send_message(
            "No businesses tracked yet. Use `/add` to add one.", ephemeral=True)
        return

    # Show first business as an interactive embed, plus a quick summary of all
    first = businesses[0]
    summary_lines = []
    for b in businesses:
        sov = b["last_audit"]["sov_pct"] if b.get("last_audit") and b["last_audit"].get("sov_pct") is not None else None
        sov_str = f"{sov:.1f}%" if sov is not None else "—"
        summary_lines.append(
            f"• **{b['name']}** — {b['city']}, {b['state']} · SoV: {sov_str} · `{b['id'][:8]}`"
        )
    msg = "**Tracked businesses:**\n" + "\n".join(summary_lines)
    msg += "\n\n_Use `/audit <id>` to run an audit, or `/results <id>` for the latest report._"
    msg += "\n\nMost recent:"
    await interaction.response.send_message(
        content=msg, embed=business_embed(first), view=BusinessActions(first["id"]))


def _resolve_business_id(partial: str) -> dict | None:
    """Resolve a short ID prefix (e.g. 'dc1cf63f') to a full business."""
    for b in list_businesses():
        if b["id"].startswith(partial):
            return b
    return None


@bot.tree.command(name="audit", description="Run an audit for a business")
@app_commands.describe(business_id="First 8 chars of the business ID (from /list)")
async def cmd_audit(interaction: discord.Interaction, business_id: str):
    b = _resolve_business_id(business_id)
    if not b:
        await interaction.response.send_message(
            f"❌ No business found matching `{business_id}`. Use `/list` to see IDs.",
            ephemeral=True)
        return
    await interaction.response.defer(thinking=True)
    try:
        audit_id = await run_audit(b["id"])
        details = get_audit_details(audit_id)
        await interaction.followup.send(embed=audit_embed(details))
    except Exception as e:
        await interaction.followup.send(f"❌ Audit failed: `{e}`", ephemeral=True)


@bot.tree.command(name="results", description="Show latest audit results for a business")
@app_commands.describe(business_id="First 8 chars of the business ID (from /list)")
async def cmd_results(interaction: discord.Interaction, business_id: str):
    b = _resolve_business_id(business_id)
    if not b:
        await interaction.response.send_message(
            f"❌ No business found matching `{business_id}`.", ephemeral=True)
        return
    last = get_latest_audit(b["id"])
    if not last:
        await interaction.response.send_message(
            f"No audits yet for **{b['name']}**. Run `/audit {business_id}` first.",
            ephemeral=True)
        return
    details = get_audit_details(last["id"])
    await interaction.response.send_message(embed=audit_embed(details))


@bot.tree.command(name="prompts", description="List prompts for a business")
@app_commands.describe(business_id="First 8 chars of the business ID (from /list)")
async def cmd_prompts(interaction: discord.Interaction, business_id: str):
    b = _resolve_business_id(business_id)
    if not b:
        await interaction.response.send_message(
            f"❌ No business found matching `{business_id}`.", ephemeral=True)
        return
    prompts = list_prompts(b["id"])
    lines = [f"**{p['intent']}** — {p['text']}" for p in prompts]
    await interaction.response.send_message(
        f"**Prompts for {b['name']}:**\n" + "\n".join(lines), ephemeral=True)


@bot.tree.command(name="help", description="What can this bot do?")
async def cmd_help(interaction: discord.Interaction):
    mode = "🟡 MOCK MODE — responses are simulated" if MOCK_MODE else "🟢 LIVE — calling Perplexity"
    emb = discord.Embed(
        title="AEO Demo — bot commands",
        description=f"Track how local businesses show up in AI answer engines.\n\n{mode}",
        color=MOCK_COLOR if MOCK_MODE else OK_COLOR,
    )
    emb.add_field(
        name="Commands",
        value=(
            "`/add` — add a business (opens a form)\n"
            "`/list` — show tracked businesses\n"
            "`/audit <id>` — run a new audit\n"
            "`/results <id>` — latest audit report\n"
            "`/prompts <id>` — prompts for a business"
        ),
        inline=False,
    )
    await interaction.response.send_message(embed=emb, ephemeral=True)


# ───────────────────────── Lifecycle ─────────────────────────

@bot.event
async def on_ready():
    init_db()
    synced = await bot.tree.sync()
    print(f"Logged in as {bot.user} · synced {len(synced)} slash command(s) · "
          f"mode={'MOCK' if MOCK_MODE else 'LIVE'}")


def main():
    if not DISCORD_BOT_TOKEN:
        raise SystemExit(
            "DISCORD_BOT_TOKEN not set. Create a bot at https://discord.com/developers/applications, "
            "copy the token, and add to .env as DISCORD_BOT_TOKEN=..."
        )
    bot.run(DISCORD_BOT_TOKEN)


if __name__ == "__main__":
    main()
