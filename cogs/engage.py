"""Welcome, auto roles, auto mod, auto reply, custom commands, auto reactions, auto lines."""
import io, re, time, datetime
from collections import defaultdict, deque
import discord
from discord.ext import commands
from utils import fmt, build_embed, text_channel, roles_from, has_any_role, valid_url, color, to_int

INVITE = re.compile(r"(discord\.gg|discord(?:app)?\.com/invite)/\S+", re.I)
LINK = re.compile(r"https?://\S+", re.I)


class Engage(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.spam = defaultdict(deque)
        self.line_cache = {}

    # ---------------- welcome / leave ----------------
    async def cog_load(self):
        self.bot.actions["welcome_test"] = self.welcome_test

    async def send_welcome(self, member, test=False):
        """Returns a short result message (used by the dashboard test button)."""
        g = member.guild
        full = self.bot.store.get(g.id)
        cfg = full["welcome"]
        if not cfg.get("enabled") and not test:
            return "Welcome is off."
        ch = text_channel(g, cfg.get("channel"))
        if not ch:
            return "Choose the welcome channel first."
        perms = ch.permissions_for(g.me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return f"I can't send embeds in #{ch.name}. Give my role View, Send Messages and Embed Links there."
        # mentions don't work inside embed titles, so use the plain name there
        title = (cfg.get("title") or "").replace("{user}", member.display_name)
        desc = cfg.get("message") or ""
        e = discord.Embed(title=fmt(title, member)[:256] or None, description=fmt(desc, member)[:4096] or None,
                          color=color(full["general"].get("color")))
        if valid_url(cfg.get("image")):
            e.set_image(url=cfg["image"].strip())
        if cfg.get("avatar", True):
            e.set_thumbnail(url=member.display_avatar.url)
        if not (e.title or e.description or e.image):
            return "Write a title or a message first."
        await ch.send(content=member.mention, embed=e,
                      allowed_mentions=discord.AllowedMentions(users=not test, roles=False, everyone=False))
        if cfg.get("dm") and cfg.get("dm_message") and not test:
            try:
                await member.send(fmt(cfg["dm_message"], member))
            except discord.HTTPException:
                pass
        return f"Welcome sent to #{ch.name}" + (" (test, using the server owner)" if test else "")

    async def welcome_test(self, guild, cfg):
        member = guild.get_member(guild.owner_id) or guild.me
        return await self.send_welcome(member, test=True)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        cfg = self.bot.store.get(member.guild.id)["welcome"]
        roles = roles_from(member.guild, cfg.get("bot_roles") if member.bot else cfg.get("autoroles"))
        if roles:
            try:
                await member.add_roles(*roles, reason="Auto role")
            except discord.HTTPException as e:
                print(f"Auto role failed in {member.guild}: {e} (move the bot role above these roles)")
        if member.bot:
            return
        try:
            await self.send_welcome(member)
        except discord.HTTPException as e:
            print(f"Welcome failed in {member.guild}: {e}")

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        cfg = self.bot.store.get(member.guild.id)["welcome"]
        if not cfg.get("leave_enabled"):
            return
        ch = text_channel(member.guild, cfg.get("leave_channel") or cfg.get("channel"))
        if ch:
            try:
                await ch.send(embed=discord.Embed(description=fmt(cfg.get("leave_message"), member).replace(member.mention, f"**{member.name}**"),
                                                  color=0xED4245))
            except discord.HTTPException as e:
                print(f"Goodbye failed in {member.guild}: {e}")

    # ---------------- auto mod ----------------
    async def automod(self, m, cfg):
        if not cfg.get("enabled") or m.author.guild_permissions.manage_messages:
            return False
        if str(m.channel.id) in {str(x) for x in cfg.get("ignore_channels", [])}:
            return False
        if has_any_role(m.author, cfg.get("ignore_roles")):
            return False
        text = m.content or ""
        low = text.lower()
        reason = None
        if cfg.get("invites") and INVITE.search(text):
            reason = "Invite links are not allowed"
        elif cfg.get("links") and LINK.search(text):
            reason = "Links are not allowed"
        elif any(w.strip() and w.strip().lower() in low for w in cfg.get("badwords", [])):
            reason = "Watch your language"
        elif cfg.get("caps") and len(text) >= 12 and sum(c.isupper() for c in text) / max(1, sum(c.isalpha() for c in text)) > 0.7:
            reason = "Too many capital letters"
        elif int(cfg.get("mentions") or 0) and len(m.mentions) + len(m.role_mentions) >= int(cfg["mentions"]):
            reason = "Too many mentions"
        else:
            lim = int(cfg.get("spam") or 0)
            if lim:
                key = (m.guild.id, m.author.id)
                now = time.monotonic()
                q = self.spam[key]
                q.append(now)
                while q and now - q[0] > 5:
                    q.popleft()
                if len(q) >= lim:
                    q.clear()
                    reason = "Slow down, you are sending messages too fast"
        if not reason:
            return False
        try:
            await m.delete()
        except discord.HTTPException:
            pass
        action = cfg.get("action", "delete")
        if action in ("warn", "timeout"):
            try:
                await m.channel.send(f"{m.author.mention} ⚠️ {reason}", delete_after=6)
            except discord.HTTPException:
                pass
        if action == "timeout":
            try:
                await m.author.timeout(datetime.timedelta(minutes=int(cfg.get("timeout_minutes") or 5)), reason=f"AutoMod: {reason}")
            except discord.HTTPException:
                pass
        await self.bot.log(m.guild, "mod", discord.Embed(
            title="🤖 AutoMod", color=0xF0B232,
            description=f"**User:** {m.author.mention}\n**Channel:** {m.channel.mention}\n**Rule:** {reason}\n**Action:** {action}\n\n{text[:800]}"))
        return True

    # ---------------- auto line ----------------
    async def send_line(self, ch, url):
        data = self.line_cache.get(url)
        if data is None:
            try:
                async with self.bot.http_session.get(url, timeout=15) as r:
                    if r.status == 200:
                        data = await r.read()
                        self.line_cache[url] = data
            except Exception:
                data = None
        if data:
            name = "line." + ("gif" if url.lower().split("?")[0].endswith(".gif") else "png")
            await ch.send(file=discord.File(io.BytesIO(data), filename=name))
        else:
            await ch.send(url)

    # ---------------- main message handler ----------------
    @commands.Cog.listener()
    async def on_message(self, m):
        if m.author.bot or not m.guild or m.webhook_id:
            return
        cfg = self.bot.store.get(m.guild.id)
        if await self.automod(m, cfg["automod"]):
            return
        text = (m.content or "").strip()
        low = text.lower()

        ar = cfg["autoreply"]
        if ar.get("enabled") and text:
            for it in ar.get("items", []):
                trig = (it.get("trigger") or "").strip().lower()
                if not trig or not it.get("reply"):
                    continue
                mode = it.get("match", "contains")
                hit = low == trig if mode == "exact" else low.startswith(trig) if mode == "starts" else trig in low
                if hit:
                    reply = fmt(it["reply"], m.author)
                    try:
                        await (m.reply(reply, mention_author=False) if it.get("as_reply", True) else m.channel.send(reply))
                    except discord.HTTPException:
                        pass
                    break

        cc = cfg["commands"]
        prefix = cfg["general"].get("prefix") or "!"
        if cc.get("enabled") and text.startswith(prefix):
            name = text[len(prefix):].split(" ")[0].lower()
            for it in cc.get("items", []):
                if (it.get("name") or "").lower().lstrip(prefix) == name and it.get("response"):
                    resp = fmt(it["response"], m.author)
                    try:
                        if it.get("embed"):
                            await m.channel.send(embed=discord.Embed(description=resp, color=color(cfg["general"]["color"])))
                        else:
                            await m.channel.send(resp)
                        if it.get("delete_trigger"):
                            await m.delete()
                    except discord.HTTPException:
                        pass
                    break

        rx = cfg["autoreactions"]
        if rx.get("enabled"):
            for it in rx.get("items", []):
                if str(it.get("channel")) == str(m.channel.id):
                    for em in (it.get("emojis") or "").split():
                        try:
                            await m.add_reaction(em)
                        except discord.HTTPException:
                            pass

        al = cfg["autolines"]
        if al.get("enabled") and valid_url(al.get("image")) and str(m.channel.id) in {str(c) for c in al.get("channels", [])}:
            try:
                await self.send_line(m.channel, al["image"])
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(Engage(bot))
