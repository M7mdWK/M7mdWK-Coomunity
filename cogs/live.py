"""Live alerts for Kick and YouTube.
Kick: official public API (needs KICK_CLIENT_ID + KICK_CLIENT_SECRET from kick.com/settings/developer).
YouTube: new videos & Shorts from the channel RSS feed (no key needed; YOUTUBE_API_KEY is optional)."""
import os, re, time, asyncio
import xml.etree.ElementTree as ET
import discord
from discord.ext import commands, tasks
from utils import text_channel, to_int, color

KICK_GREEN = 0x53FC18
YT_RED = 0xFF0033


class Live(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.kick_token = None
        self.kick_token_exp = 0
        self.yt_ids = {}          # handle -> channel id
        self.warned = set()

    async def cog_load(self):
        self.bot.actions["live_test"] = self.send_test
        self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()

    @property
    def http(self):
        return self.bot.http_session

    # ---------------- Kick ----------------
    async def kick_auth(self):
        cid, sec = os.getenv("KICK_CLIENT_ID"), os.getenv("KICK_CLIENT_SECRET")
        if not cid or not sec:
            return None
        if self.kick_token and time.time() < self.kick_token_exp - 60:
            return self.kick_token
        async with self.http.post("https://id.kick.com/oauth/token", data={
                "grant_type": "client_credentials", "client_id": cid, "client_secret": sec}, timeout=20) as r:
            js = await r.json(content_type=None)
        self.kick_token = js.get("access_token")
        self.kick_token_exp = time.time() + int(js.get("expires_in") or 3600)
        if not self.kick_token:
            print("Kick auth failed:", js)
        return self.kick_token

    async def kick_status(self, slug):
        tok = await self.kick_auth()
        if not tok:
            return None
        async with self.http.get("https://api.kick.com/public/v1/channels", params={"slug": slug.lower()},
                                 headers={"Authorization": f"Bearer {tok}", "Accept": "application/json"}, timeout=20) as r:
            if r.status == 401:
                self.kick_token = None
                return None
            js = await r.json(content_type=None)
        data = (js or {}).get("data") or []
        if not data:
            return None
        ch = data[0]
        st = ch.get("stream") or {}
        if not st.get("is_live"):
            return {"live": False}
        cat = ch.get("category") or {}
        thumb = st.get("thumbnail")
        if isinstance(thumb, dict):
            thumb = thumb.get("url") or thumb.get("src")
        return {"live": True, "id": str(st.get("start_time") or st.get("started_at") or "live"),
                "title": ch.get("stream_title") or "Live on Kick", "game": cat.get("name") or "",
                "viewers": st.get("viewer_count"), "thumb": thumb if isinstance(thumb, str) else None,
                "link": f"https://kick.com/{ch.get('slug') or slug}", "streamer": ch.get("slug") or slug}

    # ---------------- YouTube (new videos) ----------------
    async def yt_channel_id(self, handle):
        handle = handle.strip()
        m = re.search(r"(UC[\w-]{22})", handle)
        if m:
            return m.group(1)
        handle = handle.split("youtube.com/")[-1].strip("/").split("/")[0].split("?")[0]
        if not handle.startswith("@"):
            handle = "@" + handle
        if handle in self.yt_ids:
            return self.yt_ids[handle]
        cid = None
        key = os.getenv("YOUTUBE_API_KEY")
        if key:
            async with self.http.get("https://www.googleapis.com/youtube/v3/channels",
                                     params={"part": "id", "forHandle": handle, "key": key}, timeout=20) as r:
                items = (await r.json(content_type=None)).get("items") or []
            cid = items[0]["id"] if items else None
        if not cid:  # no key needed: read the channel page
            async with self.http.get(f"https://www.youtube.com/{handle}", timeout=20,
                                     headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en",
                                              "Cookie": "SOCS=CAI; CONSENT=YES+1"}) as r:
                html = await r.text()
            m = (re.search(r'"externalId":"(UC[\w-]{22})"', html) or re.search(r'"channelId":"(UC[\w-]{22})"', html)
                 or re.search(r'channel/(UC[\w-]{22})', html))
            cid = m.group(1) if m else None
        if cid:
            self.yt_ids[handle] = cid
        return cid

    async def is_short(self, vid):
        try:
            async with self.http.get(f"https://www.youtube.com/shorts/{vid}", allow_redirects=False, timeout=15,
                                     headers={"User-Agent": "Mozilla/5.0", "Cookie": "SOCS=CAI; CONSENT=YES+1"}) as r:
                return r.status == 200
        except Exception:
            return False

    async def yt_videos(self, handle):
        """Newest videos first: [{id, title, link, thumb, streamer}]"""
        cid = await self.yt_channel_id(handle)
        if not cid:
            raise RuntimeError("could not find this YouTube channel (try the channel ID that starts with UC)")
        async with self.http.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": cid}, timeout=20) as r:
            xml = await r.read()
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
              "media": "http://search.yahoo.com/mrss/"}
        root = ET.fromstring(xml)
        author = root.findtext("a:author/a:name", namespaces=ns) or root.findtext("a:title", namespaces=ns) or handle
        out = []
        for e in root.findall("a:entry", ns)[:15]:
            vid = e.findtext("yt:videoId", namespaces=ns)
            if not vid:
                continue
            th = e.find("media:group/media:thumbnail", ns)
            out.append({"id": vid, "title": e.findtext("a:title", namespaces=ns) or "New video",
                        "link": f"https://www.youtube.com/watch?v={vid}", "game": "",
                        "thumb": th.get("url") if th is not None else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                        "streamer": author})
        return out

    # ---------------- sending ----------------
    def fill(self, text, info, platform):
        rep = {"{streamer}": info.get("streamer", ""), "{title}": info.get("title", ""), "{game}": info.get("game") or "",
               "{link}": info.get("link", ""), "{platform}": platform}
        for k, v in rep.items():
            text = (text or "").replace(k, str(v))
        return text

    async def announce(self, guild, cfg, platform, info):
        lv = cfg["live"]
        ch = text_channel(guild, lv.get("channel"))
        if not ch:
            return "Choose the alerts channel first."
        msg = self.fill(lv.get("kick_message" if platform == "Kick" else "youtube_message"), info, platform)
        mention = {"everyone": "@everyone", "here": "@here"}.get(lv.get("mention"), "")
        if lv.get("mention") == "role" and guild.get_role(to_int(lv.get("role"))):
            mention = f"<@&{lv['role']}>"
        content = f"{mention} {msg}".strip() or None
        kw = {"content": content, "allowed_mentions": discord.AllowedMentions(everyone=True, roles=True)}
        if lv.get("embed", True):
            e = discord.Embed(title=info.get("title")[:256], url=info.get("link"),
                              color=KICK_GREEN if platform == "Kick" else YT_RED)
            e.set_author(name=f"{info.get('streamer')} " + ("is live on Kick" if platform == "Kick" else
                         ("posted a new Short" if info.get("short") else "posted a new video")))
            if info.get("game"):
                e.add_field(name="Game", value=info["game"], inline=True)
            if info.get("viewers") not in (None, ""):
                e.add_field(name="Viewers", value=str(info["viewers"]), inline=True)
            if info.get("thumb"):
                e.set_image(url=info["thumb"])
            e.set_footer(text="M7mdWK Community · Alerts")
            kw["embed"] = e
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(label=f"Watch on {platform}", url=info.get("link")[:512]))
        kw["view"] = v
        await ch.send(**kw)
        return f"{platform} alert sent to #{ch.name}"

    async def send_test(self, guild, cfg):
        lv = cfg["live"]
        out = []
        if lv.get("kick_enabled") or not lv.get("youtube_enabled"):
            slug = lv.get("kick_slug") or "m7mdwk"
            out.append(await self.announce(guild, cfg, "Kick", {"streamer": slug, "title": "Test alert 🔴", "game": "Just Chatting",
                                                                "link": f"https://kick.com/{slug}", "viewers": 0}))
        if lv.get("youtube_enabled"):
            h = (lv.get("youtube_handle") or "@M7mdWK").split("/")[-1]
            out.append(await self.announce(guild, cfg, "YouTube", {"streamer": h.lstrip("@"), "title": "Test alert 📺",
                                                                   "link": f"https://www.youtube.com/{h if h.startswith('@') else '@' + h}"}))
        return " · ".join(out)

    # ---------------- loop ----------------
    @tasks.loop(seconds=60)
    async def poll(self):
        self.tick = getattr(self, "tick", 0) + 1
        cache = {}
        for guild in list(self.bot.guilds):
            cfg = self.bot.store.get(guild.id)
            lv = cfg["live"]
            if not lv.get("enabled"):
                continue
            state = cfg.setdefault("live_state", {})
            changed = False

            slug = (lv.get("kick_slug") or "").strip()
            if lv.get("kick_enabled") and slug:
                key = ("kick", slug.lower())
                try:
                    if key not in cache:
                        cache[key] = await self.kick_status(slug)
                    info = cache[key]
                    if info and info["live"] and state.get("kick") != info["id"]:
                        await self.announce(guild, cfg, "Kick", info)
                        state["kick"] = info["id"]
                        changed = True
                    elif info and not info["live"] and state.get("kick"):
                        state["kick"] = ""
                        changed = True
                except Exception as e:
                    self.warn(key, e)

            handle = (lv.get("youtube_handle") or "").strip()
            if lv.get("youtube_enabled") and handle and self.tick % 3 == 1:   # every 3 minutes
                key = ("yt", handle.lower())
                try:
                    if key not in cache:
                        cache[key] = await self.yt_videos(handle)
                    vids = cache[key]
                    seen = state.get("yt_seen")
                    if seen is None or state.get("yt_handle") != handle.lower():
                        # first check: remember what is already there, announce nothing
                        state["yt_seen"] = [v["id"] for v in vids]
                        state["yt_handle"] = handle.lower()
                        changed = True
                    else:
                        new = [v for v in vids if v["id"] not in seen][:3]
                        for v in reversed(new):
                            v["short"] = await self.is_short(v["id"])
                            if v["short"] and not lv.get("youtube_shorts", True):
                                continue
                            if v["short"]:
                                v["link"] = f"https://www.youtube.com/shorts/{v['id']}"
                            await self.announce(guild, cfg, "YouTube", v)
                        if new:
                            state["yt_seen"] = ([v["id"] for v in new] + seen)[:40]
                            changed = True
                except Exception as e:
                    self.warn(key, e)
            if changed:
                await self.bot.store.save(guild.id, cfg)

    def warn(self, key, e):
        if key not in self.warned:
            print(f"Alert check failed for {key}: {e}")
            self.warned.add(key)

    @poll.before_loop
    async def before(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(10)


async def setup(bot):
    await bot.add_cog(Live(bot))
