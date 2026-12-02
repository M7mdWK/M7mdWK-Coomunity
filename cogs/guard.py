"""Protection (anti-nuke, anti-raid, anti-bot) and server logs."""
import io, time, asyncio
from collections import defaultdict, deque
import discord
from discord.ext import commands


class Guard(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.nuke = defaultdict(deque)     # (guild, user) -> timestamps
        self.joins = defaultdict(deque)    # guild -> timestamps
        self.raid_until = {}

    def prot(self, guild):
        return self.bot.store.get(guild.id)["protection"]

    def trusted(self, guild, user_id, cfg):
        return (user_id in (guild.owner_id, self.bot.user.id)
                or str(user_id) in {str(x) for x in cfg.get("whitelist", [])})

    # ---------------- anti-nuke ----------------
    async def check_nuke(self, guild, action, label):
        cfg = self.prot(guild)
        if not (cfg.get("enabled") and cfg.get("anti_nuke")):
            return
        await asyncio.sleep(1.5)
        try:
            entry = None
            async for e in guild.audit_logs(limit=3, action=action):
                if (discord.utils.utcnow() - e.created_at).total_seconds() < 15:
                    entry = e
                    break
        except discord.Forbidden:
            return
        if not entry or not entry.user or self.trusted(guild, entry.user.id, cfg):
            return
        key = (guild.id, entry.user.id)
        now = time.monotonic()
        q = self.nuke[key]
        q.append(now)
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) < int(cfg.get("nuke_limit") or 3):
            return
        q.clear()
        member = guild.get_member(entry.user.id)
        result = "could not be punished"
        if member:
            try:
                if member.bot:
                    await member.kick(reason="Protection: anti-nuke")
                    result = "bot was kicked"
                else:
                    await member.edit(roles=[r for r in member.roles if r.managed and not r.is_default()],
                                      reason="Protection: anti-nuke")
                    result = "all roles removed"
            except discord.HTTPException:
                pass
        await self.bot.log(guild, "server", discord.Embed(
            title="🚨 Anti-nuke triggered", color=0xED4245,
            description=f"{entry.user.mention} did too many **{label}** actions in one minute.\nResult: {result}"))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        await self.bot.log(channel.guild, "server", discord.Embed(title="🗑️ Channel deleted", color=0xED4245,
                           description=f"#{channel.name}"))
        await self.check_nuke(channel.guild, discord.AuditLogAction.channel_delete, "channel delete")

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        await self.bot.log(channel.guild, "server", discord.Embed(title="➕ Channel created", color=0x57F287,
                           description=channel.mention))
        await self.check_nuke(channel.guild, discord.AuditLogAction.channel_create, "channel create")

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        await self.bot.log(role.guild, "server", discord.Embed(title="🗑️ Role deleted", color=0xED4245,
                           description=f"@{role.name}"))
        await self.check_nuke(role.guild, discord.AuditLogAction.role_delete, "role delete")

    @commands.Cog.listener()
    async def on_guild_role_create(self, role):
        await self.bot.log(role.guild, "server", discord.Embed(title="➕ Role created", color=0x57F287,
                           description=role.mention))

    @commands.Cog.listener()
    async def on_member_ban(self, guild, user):
        await self.check_nuke(guild, discord.AuditLogAction.ban, "ban")

    # ---------------- anti-raid / anti-bot ----------------
    @commands.Cog.listener()
    async def on_member_join(self, member):
        g = member.guild
        cfg = self.prot(g)
        await self.bot.log(g, "members", discord.Embed(
            title="📥 Member joined", color=0x57F287,
            description=f"{member.mention} · {member}\nAccount created {discord.utils.format_dt(member.created_at, 'R')}"))
        if not cfg.get("enabled"):
            return
        if member.bot and cfg.get("anti_bot"):
            await asyncio.sleep(1)
            try:
                async for e in g.audit_logs(limit=3, action=discord.AuditLogAction.bot_add):
                    if e.target and e.target.id == member.id and not self.trusted(g, e.user.id, cfg):
                        await member.kick(reason="Protection: bot added by non-whitelisted user")
                        await self.bot.log(g, "server", discord.Embed(title="🤖 Bot blocked", color=0xED4245,
                                           description=f"{member} was added by {e.user.mention} and kicked."))
                    break
            except discord.HTTPException:
                pass
            return
        days = int(cfg.get("min_account_days") or 0)
        if days and (discord.utils.utcnow() - member.created_at).days < days:
            try:
                await member.send(f"**{g.name}**: your account is too new to join (minimum {days} days).")
            except discord.HTTPException:
                pass
            try:
                await member.kick(reason=f"Protection: account younger than {days} days")
            except discord.HTTPException:
                pass
            return
        if cfg.get("anti_raid"):
            now = time.monotonic()
            q = self.joins[g.id]
            q.append(now)
            window = int(cfg.get("join_seconds") or 10)
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= int(cfg.get("join_limit") or 8):
                if self.raid_until.get(g.id, 0) < now:
                    await self.bot.log(g, "server", discord.Embed(
                        title="🚨 Raid detected", color=0xED4245,
                        description="Too many joins in a short time. New members will be kicked for 2 minutes."))
                self.raid_until[g.id] = now + 120
            if self.raid_until.get(g.id, 0) > now:
                try:
                    await member.kick(reason="Protection: raid mode")
                except discord.HTTPException:
                    pass

    @commands.Cog.listener()
    async def on_member_remove(self, member):
        await self.bot.log(member.guild, "members", discord.Embed(
            title="📤 Member left", color=0xED4245, description=f"{member.mention} · {member}"))

    # ---------------- message logs ----------------
    @commands.Cog.listener()
    async def on_message_delete(self, m):
        if not m.guild or m.author.bot:
            return
        e = discord.Embed(title="🗑️ Message deleted", color=0xED4245,
                          description=f"**Author:** {m.author.mention}\n**Channel:** {m.channel.mention}\n\n{(m.content or '*no text*')[:1500]}")
        await self.bot.log(m.guild, "messages", e)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        if not before.guild or before.author.bot or before.content == after.content:
            return
        e = discord.Embed(title="✏️ Message edited", color=0xF0B232,
                          description=f"**Author:** {before.author.mention} · [Jump]({after.jump_url})")
        e.add_field(name="Before", value=(before.content or "—")[:1000], inline=False)
        e.add_field(name="After", value=(after.content or "—")[:1000], inline=False)
        await self.bot.log(before.guild, "messages", e)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if before.channel == after.channel:
            return
        if after.channel and not before.channel:
            d = f"{member.mention} joined 🔊 {after.channel.mention}"
        elif before.channel and not after.channel:
            d = f"{member.mention} left 🔊 {before.channel.mention}"
        else:
            d = f"{member.mention} moved {before.channel.mention} → {after.channel.mention}"
        await self.bot.log(member.guild, "voice", discord.Embed(title="🎙️ Voice", description=d, color=0x5865F2))


async def setup(bot):
    await bot.add_cog(Guard(bot))
