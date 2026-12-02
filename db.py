"""Per-server settings storage.
Uses Postgres (Neon) when DATABASE_URL is set, otherwise a local data.json file."""
import os, json, copy, asyncio
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

DEFAULTS = {
    "general": {"nickname": "", "color": "#2f8cff", "prefix": "!"},
    "mod": {"enabled": True, "disabled": [], "dm_on_action": True},
    "automod": {"enabled": False, "invites": True, "links": False, "badwords": [],
                "caps": False, "mentions": 5, "spam": 6, "action": "delete",
                "timeout_minutes": 5, "ignore_roles": [], "ignore_channels": []},
    "protection": {"enabled": False, "anti_nuke": True, "nuke_limit": 3,
                   "anti_raid": False, "join_limit": 8, "join_seconds": 10,
                   "min_account_days": 0, "anti_bot": True, "whitelist": []},
    "logs": {"enabled": False, "channel": "", "messages": True, "members": True,
             "mod": True, "server": True, "voice": False},
    "tickets": {"enabled": True, "panel_channel": "", "category": "", "roles": [],
                "log_channel": "", "title": "M7mdWK Community Support",
                "description": "Choose the type of ticket you need from the menu below.",
                "button_label": "Open ticket", "image": "", "color": "#2f8cff",
                "welcome": "Welcome {user}! The team will be with you shortly.",
                "name": "ticket", "one_per_user": True, "options": [], "counter": 0},
    "welcome": {"enabled": False, "channel": "", "title": "Welcome to {server}!",
                "message": "Hey {user}, you are member number {count} 🎉",
                "image": "", "avatar": True, "autoroles": [], "bot_roles": [],
                "dm": False, "dm_message": "Welcome to {server}!",
                "leave_enabled": False, "leave_channel": "",
                "leave_message": "{user.name} left the server."},
    "commands": {"enabled": True, "items": []},
    "autoreply": {"enabled": False, "items": []},
    "autolines": {"enabled": False, "channels": [], "image": ""},
    "autoreactions": {"enabled": False, "items": []},
    "embed": {"channel": "", "content": "", "title": "", "description": "",
              "color": "#2f8cff", "image": "", "thumbnail": "", "author": "",
              "footer": "", "buttons": []},
    "rules": {"channel": "", "title": "📜 Server Rules", "intro": "Please read and follow the rules.",
              "items": [], "color": "#2f8cff", "image": "", "footer": "M7mdWK Community"},
    "selfroles": {"channel": "", "title": "Pick your roles", "description": "Click a button to get or remove a role.",
                  "color": "#2f8cff", "image": "", "style": "buttons", "roles": []},
    "colors": {"channel": "", "title": "🎨 Name colors", "description": "Choose your name color from the menu.",
               "color": "#2f8cff", "image": "", "roles": []},
    "apply": {"enabled": True, "panel_channel": "", "review_channel": "", "title": "📝 Staff applications",
              "description": "Press the button below to apply.", "button_label": "Apply",
              "color": "#2f8cff", "image": "", "questions": [], "accept_role": "", "reviewer_roles": []},
    "live": {"enabled": False, "channel": "", "mention": "everyone", "role": "", "embed": True,
             "kick_enabled": True, "kick_slug": "",
             "kick_message": "🔴 {streamer} is live on Kick!\n**{title}**\n{link}",
             "youtube_enabled": False, "youtube_handle": "", "youtube_shorts": True,
             "youtube_message": "📺 {streamer} posted a new video!\n**{title}**\n{link}"},
    "warns": {},
    "live_state": {},
}

PROTECTED_KEYS = {"warns", "live_state"}  # never overwritten from the dashboard


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in ("warns", "live_state"):
            out[k] = merge(out[k], v)
        else:
            out[k] = v
    return out


def _clean_url(url):
    # asyncpg does not understand some Neon params (channel_binding, etc.)
    p = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(p.query) if k == "sslmode"]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


class Store:
    def __init__(self):
        self.url = os.getenv("DATABASE_URL", "").strip()
        self.pool = None
        self.cache = {}
        self.path = "data.json"
        self.lock = asyncio.Lock()

    async def connect(self):
        if self.url:
            import asyncpg
            self.pool = await asyncpg.create_pool(_clean_url(self.url), min_size=1, max_size=4,
                                                  ssl="require" if "localhost" not in self.url else None)
            await self.pool.execute(
                "CREATE TABLE IF NOT EXISTS m7_guild_config (guild_id BIGINT PRIMARY KEY, data JSONB NOT NULL)")
            for r in await self.pool.fetch("SELECT guild_id, data FROM m7_guild_config"):
                d = r["data"]
                self.cache[int(r["guild_id"])] = json.loads(d) if isinstance(d, str) else d
            print("Connected to Postgres")
        elif os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.cache = {int(k): v for k, v in json.load(f).items()}
            print("Using local data.json")

    def get(self, gid):
        return merge(DEFAULTS, self.cache.get(int(gid), {}))

    async def save(self, gid, data):
        gid = int(gid)
        async with self.lock:
            self.cache[gid] = data
            if self.pool:
                await self.pool.execute(
                    "INSERT INTO m7_guild_config (guild_id, data) VALUES ($1, $2::jsonb) "
                    "ON CONFLICT (guild_id) DO UPDATE SET data = EXCLUDED.data",
                    gid, json.dumps(data))
            else:
                with open(self.path, "w", encoding="utf-8") as f:
                    json.dump({str(k): v for k, v in self.cache.items()}, f, ensure_ascii=False, indent=1)

    async def update(self, gid, section, values):
        cfg = self.get(gid)
        cfg[section].update(values)
        await self.save(gid, cfg)
        return cfg
