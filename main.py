import os, asyncio, datetime
import aiohttp
import discord
from discord.ext import commands

from db import Store
from utils import text_channel, color


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

EXTENSIONS = ["cogs.moderation", "cogs.guard", "cogs.engage", "cogs.tickets", "cogs.panels", "cogs.live", "cogs.azkar", "cogs.levels"]


class M7Bot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix=commands.when_mentioned, intents=intents, help_command=None)
        self.store = Store()
        self.actions = {}          # dashboard "send" buttons: name -> async fn(guild, cfg) -> str
        self.http_session = None
        self.started_at = datetime.datetime.now(datetime.timezone.utc)

    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession()
        await self.store.connect()
        for ext in EXTENSIONS:
            await self.load_extension(ext)
        synced = await self.tree.sync()
        print(f"Synced {len(synced)} slash commands")
        from web import start_web
        await start_web(self)
        self.loop.create_task(self.keep_alive())

    async def keep_alive(self):
        """Render free instances sleep after 15 minutes without traffic; ping ourselves every 5."""
        url = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
        if not url:
            print("keep-alive: no RENDER_EXTERNAL_URL, skipping (add PUBLIC_URL in Render > Environment)")
            return
        await self.wait_until_ready()
        print(f"keep-alive: pinging {url}/health every 5 minutes")
        first = True
        while not self.is_closed():
            try:
                async with self.http_session.get(url + "/health", timeout=aiohttp.ClientTimeout(total=30)) as r:
                    await r.read()
                    if first or r.status != 200:
                        print(f"keep-alive: {r.status}")
                        first = False
            except Exception as e:
                print("keep-alive failed:", repr(e))
            await asyncio.sleep(300)

    async def on_ready(self):
        print(f"Logged in as {self.user} ({self.user.id}) in {len(self.guilds)} servers")
        await self.change_presence(activity=discord.Activity(type=discord.ActivityType.watching,
                                                             name="M7mdWK Community"))
        if os.getenv("SET_AVATAR") == "1":
            try:
                with open("dashboard/logo.png", "rb") as f:
                    await self.user.edit(avatar=f.read())
                print("Avatar updated")
            except Exception as e:
                print("Avatar update failed:", e)

    async def log(self, guild, kind, embed, file=None):
        cfg = self.store.get(guild.id)["logs"]
        if not cfg.get("enabled") or not cfg.get(kind, True):
            return
        ch = text_channel(guild, cfg.get("channel"))
        if not ch:
            return
        embed.timestamp = discord.utils.utcnow()
        try:
            await ch.send(embed=embed, file=file) if file else await ch.send(embed=embed)
        except discord.HTTPException:
            pass

    def accent(self, guild):
        return color(self.store.get(guild.id)["general"].get("color"))

    async def close(self):
        if self.http_session:
            await self.http_session.close()
        await super().close()


bot = M7Bot()

if __name__ == "__main__":
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("DISCORD_TOKEN is missing")
    bot.run(token)
