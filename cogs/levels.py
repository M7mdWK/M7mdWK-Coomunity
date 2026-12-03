"""Levels: members earn XP from messages and time in voice. Each level can give a role."""
import os, json, time, random, asyncio
import discord
from discord import app_commands
from discord.ext import commands, tasks
from db import DEFAULTS
from utils import text_channel, color, to_int, fmt

DEFAULTS.setdefault("levels", {
    "enabled": False,
    "text_min": 15, "text_max": 25, "cooldown": 60,
    "voice_xp": 10, "voice_min_people": 2,
    "announce": "same", "channel": "",
    "message": "🎉 مبروك {user}! وصلت لفل **{level}** 🔥",
    "stack": True, "roles": [],
    "ignore_channels": [], "ignore_roles": [],
})


def xp_for(level):
    """XP needed to go from `level` to `level + 1`."""
    return 5 * level * level + 50 * level + 100


def level_of(xp):
    lvl = 0
    while xp >= xp_for(lvl):
        xp -= xp_for(lvl)
        lvl += 1
    return lvl, xp, xp_for(lvl)     # level, xp inside this level, xp needed for next


def bar(cur, need, n=12):
    k = min(n, int(n * cur / max(1, need)))
    return "🟦" * k + "⬛" * (n - k)


class Levels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.data = {}          # (guild, user) -> {"xp", "msgs", "voice"}
        self.dirty = set()
        self.last_msg = {}      # (guild, user) -> time
        self.path = "xp.json"

    # ---------- storage ----------
    async def cog_load(self):
        pool = self.bot.store.pool
        if pool:
            await pool.execute("""CREATE TABLE IF NOT EXISTS m7_xp (
                guild_id BIGINT, user_id BIGINT, xp BIGINT DEFAULT 0, msgs INT DEFAULT 0, voice INT DEFAULT 0,
                PRIMARY KEY (guild_id, user_id))""")
            for r in await pool.fetch("SELECT guild_id, user_id, xp, msgs, voice FROM m7_xp"):
                self.data[(r["guild_id"], r["user_id"])] = {"xp": r["xp"], "msgs": r["msgs"], "voice": r["voice"]}
        elif os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                for k, v in json.load(f).items():
                    g, u = k.split(":")
                    self.data[(int(g), int(u))] = v
        self.bot.guild_extras = getattr(self.bot, "guild_extras", []) + [self.extras]
        self.flush.start()
        self.voice_loop.start()

    async def cog_unload(self):
        self.flush.cancel()
        self.voice_loop.cancel()
        await self.save()

    async def save(self):
        if not self.dirty:
            return
        keys, self.dirty = list(self.dirty), set()
        pool = self.bot.store.pool
        if pool:
            await pool.executemany(
                "INSERT INTO m7_xp (guild_id, user_id, xp, msgs, voice) VALUES ($1,$2,$3,$4,$5) "
                "ON CONFLICT (guild_id, user_id) DO UPDATE SET xp=EXCLUDED.xp, msgs=EXCLUDED.msgs, voice=EXCLUDED.voice",
                [(g, u, self.data[(g, u)]["xp"], self.data[(g, u)]["msgs"], self.data[(g, u)]["voice"]) for g, u in keys])
        else:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({f"{g}:{u}": v for (g, u), v in self.data.items()}, f)

    @tasks.loop(seconds=30)
    async def flush(self):
        try:
            await self.save()
        except Exception as e:
            print("XP save failed:", e)

    def get(self, gid, uid):
        return self.data.setdefault((gid, uid), {"xp": 0, "msgs": 0, "voice": 0})

    def ranked(self, gid):
        rows = [(u, v) for (g, u), v in self.data.items() if g == gid and v["xp"] > 0]
        rows.sort(key=lambda r: r[1]["xp"], reverse=True)
        return rows

    # ---------- giving XP ----------
    def blocked(self, member, channel_id, cfg):
        if str(channel_id) in {str(c) for c in cfg.get("ignore_channels", [])}:
            return True
        ids = {str(r) for r in cfg.get("ignore_roles", [])}
        return any(str(r.id) in ids for r in getattr(member, "roles", []))

    async def add_xp(self, member, amount, channel=None, kind="msg"):
        cfg = self.bot.store.get(member.guild.id)["levels"]
        rec = self.get(member.guild.id, member.id)
        before = level_of(rec["xp"])[0]
        rec["xp"] += amount
        if kind == "msg":
            rec["msgs"] += 1
        else:
            rec["voice"] += 1
        self.dirty.add((member.guild.id, member.id))
        after = level_of(rec["xp"])[0]
        if after > before:
            await self.level_up(member, after, cfg, channel)

    async def sync_roles(self, member, level, cfg):
        pairs = []
        for it in cfg.get("roles", []):
            lv, role = to_int(it.get("level")), member.guild.get_role(to_int(it.get("role")) or 0)
            if lv is not None and role and not role.managed:
                pairs.append((lv, role))
        if not pairs:
            return None
        earned = [r for lv, r in pairs if lv <= level]
        if not earned:
            return None
        top = max(((lv, r) for lv, r in pairs if lv <= level), key=lambda x: x[0])[1]
        give = earned if cfg.get("stack", True) else [top]
        remove = [] if cfg.get("stack", True) else [r for lv, r in pairs if r != top and r in member.roles]
        try:
            add = [r for r in give if r not in member.roles]
            if add:
                await member.add_roles(*add, reason=f"Level {level}")
            if remove:
                await member.remove_roles(*remove, reason=f"Level {level}")
        except discord.HTTPException as e:
            print(f"Level role failed in {member.guild}: {e} (move the bot role above the level roles)")
        new = [r for lv, r in pairs if lv == level]
        return new[0] if new else None

    async def level_up(self, member, level, cfg, channel):
        role = await self.sync_roles(member, level, cfg)
        mode = cfg.get("announce", "same")
        if mode == "off":
            return
        text = fmt(cfg.get("message") or "🎉 {user} → **{level}**", member).replace("{level}", str(level))
        if role:
            text += f"\n🏅 {role.mention}"
        e = discord.Embed(description=text, color=color(self.bot.store.get(member.guild.id)["general"].get("color")))
        e.set_thumbnail(url=member.display_avatar.url)
        try:
            if mode == "dm":
                await member.send(embed=e)
                return
            ch = text_channel(member.guild, cfg.get("channel")) if mode == "channel" else channel
            if ch:
                await ch.send(content=member.mention, embed=e,
                              allowed_mentions=discord.AllowedMentions(users=True, roles=False))
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_message(self, m):
        if m.author.bot or not m.guild:
            return
        cfg = self.bot.store.get(m.guild.id)["levels"]
        if not cfg.get("enabled") or self.blocked(m.author, m.channel.id, cfg):
            return
        key = (m.guild.id, m.author.id)
        now = time.monotonic()
        if now - self.last_msg.get(key, 0) < max(0, to_int(cfg.get("cooldown")) or 0):
            return
        self.last_msg[key] = now
        lo, hi = sorted((max(0, to_int(cfg.get("text_min")) or 0), max(0, to_int(cfg.get("text_max")) or 0)))
        if hi:
            await self.add_xp(m.author, random.randint(lo, hi), m.channel, "msg")

    @tasks.loop(seconds=60)
    async def voice_loop(self):
        for g in list(self.bot.guilds):
            cfg = self.bot.store.get(g.id)["levels"]
            per_min = max(0, to_int(cfg.get("voice_xp")) or 0)
            if not cfg.get("enabled") or not per_min:
                continue
            need = max(1, to_int(cfg.get("voice_min_people")) or 1)
            for vc in g.voice_channels + g.stage_channels:
                if g.afk_channel and vc.id == g.afk_channel.id:
                    continue
                people = [mm for mm in vc.members if not mm.bot]
                if len(people) < need:
                    continue
                for mm in people:
                    vs = mm.voice
                    if not vs or vs.self_deaf or vs.deaf or self.blocked(mm, vc.id, cfg):
                        continue
                    try:
                        await self.add_xp(mm, per_min, None, "voice")
                    except Exception as e:
                        print("Voice XP error:", e)

    @voice_loop.before_loop
    @flush.before_loop
    async def wait_ready(self):
        await self.bot.wait_until_ready()

    # ---------- dashboard ----------
    async def extras(self, guild):
        rows = self.ranked(guild.id)[:25]
        out = []
        for uid, v in rows:
            m = guild.get_member(uid)
            lvl, cur, need = level_of(v["xp"])
            out.append({"id": str(uid), "name": m.display_name if m else f"User {uid}",
                        "avatar": m.display_avatar.url if m else None, "level": lvl, "xp": v["xp"],
                        "cur": cur, "need": need, "msgs": v["msgs"], "voice": v["voice"]})
        return {"leaderboard": out}

    # ---------- commands ----------
    @app_commands.command(name="rank", description="Show your level, or someone else's")
    @app_commands.guild_only()
    async def rank(self, i: discord.Interaction, member: discord.Member = None):
        member = member or i.user
        v = self.get(i.guild.id, member.id)
        lvl, cur, need = level_of(v["xp"])
        ranked = self.ranked(i.guild.id)
        pos = next((n for n, (u, _) in enumerate(ranked, 1) if u == member.id), None)
        e = discord.Embed(title=f"⭐ {member.display_name}", color=color(self.bot.store.get(i.guild.id)["general"].get("color")))
        e.set_thumbnail(url=member.display_avatar.url)
        e.add_field(name="Level", value=f"**{lvl}**", inline=True)
        e.add_field(name="Rank", value=f"**#{pos}**" if pos else "—", inline=True)
        e.add_field(name="XP", value=f"**{v['xp']:,}**", inline=True)
        e.add_field(name=f"Next level · {cur:,} / {need:,}", value=bar(cur, need), inline=False)
        e.add_field(name="💬 Messages", value=f"{v['msgs']:,}", inline=True)
        e.add_field(name="🎙️ Voice", value=f"{v['voice'] // 60}h {v['voice'] % 60}m", inline=True)
        await i.response.send_message(embed=e)

    @app_commands.command(name="top", description="Server leaderboard")
    @app_commands.guild_only()
    async def top(self, i: discord.Interaction):
        rows = self.ranked(i.guild.id)[:10]
        if not rows:
            return await i.response.send_message("No one has XP yet.", ephemeral=True)
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for n, (uid, v) in enumerate(rows, 1):
            lvl = level_of(v["xp"])[0]
            lines.append(f"{medals.get(n, f'`#{n}`')} <@{uid}> · Level **{lvl}** · {v['xp']:,} XP")
        e = discord.Embed(title=f"🏆 {i.guild.name} · Top 10", description="\n".join(lines),
                          color=color(self.bot.store.get(i.guild.id)["general"].get("color")))
        await i.response.send_message(embed=e, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="setlevel", description="Set a member's level")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def setlevel(self, i: discord.Interaction, member: discord.Member, level: app_commands.Range[int, 0, 500]):
        v = self.get(i.guild.id, member.id)
        v["xp"] = sum(xp_for(n) for n in range(level))
        self.dirty.add((i.guild.id, member.id))
        await self.sync_roles(member, level, self.bot.store.get(i.guild.id)["levels"])
        await i.response.send_message(f"{member.mention} is now level **{level}**.", allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="resetxp", description="Reset a member's XP")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def resetxp(self, i: discord.Interaction, member: discord.Member):
        self.data[(i.guild.id, member.id)] = {"xp": 0, "msgs": 0, "voice": 0}
        self.dirty.add((i.guild.id, member.id))
        await i.response.send_message(f"XP reset for {member.mention}.", allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(Levels(bot))
