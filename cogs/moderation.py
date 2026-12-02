import datetime
import discord
from discord import app_commands
from discord.ext import commands


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---------- helpers ----------
    def allowed(self, i, name):
        cfg = self.bot.store.get(i.guild.id)["mod"]
        return cfg.get("enabled", True) and name not in cfg.get("disabled", [])

    async def guard(self, i, name, member=None):
        if not self.allowed(i, name):
            await i.response.send_message("This command is disabled from the dashboard.", ephemeral=True)
            return False
        if member is not None and isinstance(member, discord.Member):
            me = i.guild.me
            if member.id == i.guild.owner_id or member.id == i.user.id:
                await i.response.send_message("You can't do that to this member.", ephemeral=True)
                return False
            if i.user.id != i.guild.owner_id and member.top_role >= i.user.top_role:
                await i.response.send_message("This member's role is equal or higher than yours.", ephemeral=True)
                return False
            if member.top_role >= me.top_role:
                await i.response.send_message("My role is lower than this member's role. Move my role higher.", ephemeral=True)
                return False
        return True

    async def done(self, i, action, target, reason=None, extra=None):
        e = discord.Embed(color=self.bot.accent(i.guild),
                          description=f"**{action}** · {target}" + (f"\nReason: {reason}" if reason else "") + (f"\n{extra}" if extra else ""))
        if i.response.is_done():
            await i.followup.send(embed=e)
        else:
            await i.response.send_message(embed=e)
        log = discord.Embed(title=f"🛡️ {action}", color=0xF0B232,
                            description=f"**Target:** {target}\n**By:** {i.user.mention}\n**Reason:** {reason or '—'}" + (f"\n{extra}" if extra else ""))
        await self.bot.log(i.guild, "mod", log)

    async def dm(self, member, guild, text):
        if self.bot.store.get(guild.id)["mod"].get("dm_on_action", True):
            try:
                await member.send(f"**{guild.name}**: {text}")
            except discord.HTTPException:
                pass

    # ---------- commands ----------
    @app_commands.command(name="ban", description="Ban a member")
    @app_commands.default_permissions(ban_members=True)
    @app_commands.guild_only()
    async def ban(self, i: discord.Interaction, member: discord.Member, reason: str = None,
                  delete_days: app_commands.Range[int, 0, 7] = 0):
        if not await self.guard(i, "ban", member):
            return
        await self.dm(member, i.guild, f"You were banned. Reason: {reason or '—'}")
        await member.ban(reason=f"{i.user}: {reason or '-'}", delete_message_seconds=delete_days * 86400)
        await self.done(i, "Banned", member.mention, reason)

    @app_commands.command(name="unban", description="Unban a user by ID")
    @app_commands.default_permissions(ban_members=True)
    @app_commands.guild_only()
    async def unban(self, i: discord.Interaction, user_id: str, reason: str = None):
        if not await self.guard(i, "ban"):
            return
        try:
            await i.guild.unban(discord.Object(int(user_id)), reason=f"{i.user}: {reason or '-'}")
        except (ValueError, discord.NotFound):
            return await i.response.send_message("This user is not banned.", ephemeral=True)
        await self.done(i, "Unbanned", f"<@{user_id}>", reason)

    @app_commands.command(name="kick", description="Kick a member")
    @app_commands.default_permissions(kick_members=True)
    @app_commands.guild_only()
    async def kick(self, i: discord.Interaction, member: discord.Member, reason: str = None):
        if not await self.guard(i, "kick", member):
            return
        await self.dm(member, i.guild, f"You were kicked. Reason: {reason or '—'}")
        await member.kick(reason=f"{i.user}: {reason or '-'}")
        await self.done(i, "Kicked", member.mention, reason)

    @app_commands.command(name="timeout", description="Timeout (mute) a member")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.guild_only()
    async def timeout(self, i: discord.Interaction, member: discord.Member,
                      minutes: app_commands.Range[int, 1, 40320], reason: str = None):
        if not await self.guard(i, "timeout", member):
            return
        await member.timeout(datetime.timedelta(minutes=minutes), reason=f"{i.user}: {reason or '-'}")
        await self.dm(member, i.guild, f"You were timed out for {minutes} minutes. Reason: {reason or '—'}")
        await self.done(i, "Timed out", member.mention, reason, f"Duration: {minutes} min")

    @app_commands.command(name="untimeout", description="Remove a member's timeout")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.guild_only()
    async def untimeout(self, i: discord.Interaction, member: discord.Member):
        if not await self.guard(i, "timeout", member):
            return
        await member.timeout(None)
        await self.done(i, "Timeout removed", member.mention)

    @app_commands.command(name="clear", description="Delete messages in this channel")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.guild_only()
    async def clear(self, i: discord.Interaction, amount: app_commands.Range[int, 1, 100], member: discord.Member = None):
        if not await self.guard(i, "clear"):
            return
        await i.response.defer(ephemeral=True)
        deleted = await i.channel.purge(limit=amount, check=(lambda m: m.author == member) if member else None)
        await i.followup.send(f"Deleted {len(deleted)} messages.", ephemeral=True)
        await self.bot.log(i.guild, "mod", discord.Embed(title="🧹 Messages cleared", color=0xF0B232,
                           description=f"**{len(deleted)}** messages in {i.channel.mention} by {i.user.mention}"))

    @app_commands.command(name="warn", description="Warn a member")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.guild_only()
    async def warn(self, i: discord.Interaction, member: discord.Member, reason: str):
        if not await self.guard(i, "warn", member):
            return
        cfg = self.bot.store.get(i.guild.id)
        lst = cfg["warns"].setdefault(str(member.id), [])
        lst.append({"reason": reason, "by": str(i.user.id), "at": discord.utils.utcnow().isoformat()})
        await self.bot.store.save(i.guild.id, cfg)
        await self.dm(member, i.guild, f"You received a warning: {reason}")
        await self.done(i, "Warned", member.mention, reason, f"Total warnings: {len(lst)}")

    @app_commands.command(name="warnings", description="Show a member's warnings")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.guild_only()
    async def warnings(self, i: discord.Interaction, member: discord.Member):
        lst = self.bot.store.get(i.guild.id)["warns"].get(str(member.id), [])
        if not lst:
            return await i.response.send_message(f"{member.mention} has no warnings.", ephemeral=True)
        desc = "\n".join(f"**{n}.** {w['reason']} — <@{w['by']}>" for n, w in enumerate(lst[-15:], 1))
        await i.response.send_message(embed=discord.Embed(title=f"Warnings · {member.display_name}",
                                      description=desc, color=self.bot.accent(i.guild)), ephemeral=True)

    @app_commands.command(name="clearwarns", description="Clear a member's warnings")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.guild_only()
    async def clearwarns(self, i: discord.Interaction, member: discord.Member):
        cfg = self.bot.store.get(i.guild.id)
        cfg["warns"].pop(str(member.id), None)
        await self.bot.store.save(i.guild.id, cfg)
        await self.done(i, "Warnings cleared", member.mention)

    @app_commands.command(name="lock", description="Lock this channel")
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.guild_only()
    async def lock(self, i: discord.Interaction):
        if not await self.guard(i, "lock"):
            return
        ow = i.channel.overwrites_for(i.guild.default_role)
        ow.send_messages = False
        await i.channel.set_permissions(i.guild.default_role, overwrite=ow)
        await self.done(i, "🔒 Channel locked", i.channel.mention)

    @app_commands.command(name="unlock", description="Unlock this channel")
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.guild_only()
    async def unlock(self, i: discord.Interaction):
        if not await self.guard(i, "lock"):
            return
        ow = i.channel.overwrites_for(i.guild.default_role)
        ow.send_messages = None
        await i.channel.set_permissions(i.guild.default_role, overwrite=ow)
        await self.done(i, "🔓 Channel unlocked", i.channel.mention)

    @app_commands.command(name="slowmode", description="Set slowmode for this channel (0 = off)")
    @app_commands.default_permissions(manage_channels=True)
    @app_commands.guild_only()
    async def slowmode(self, i: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
        if not await self.guard(i, "slowmode"):
            return
        await i.channel.edit(slowmode_delay=seconds)
        await self.done(i, "Slowmode", i.channel.mention, extra=f"{seconds}s")

    @app_commands.command(name="say", description="Make the bot say something")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.guild_only()
    async def say(self, i: discord.Interaction, message: str, channel: discord.TextChannel = None):
        if not await self.guard(i, "say"):
            return
        await (channel or i.channel).send(message, allowed_mentions=discord.AllowedMentions(everyone=False, roles=False))
        await i.response.send_message("Sent ✅", ephemeral=True)

    async def cog_app_command_error(self, i: discord.Interaction, error):
        msg = "I don't have permission to do that." if isinstance(getattr(error, "original", error), discord.Forbidden) else f"Error: {error}"
        try:
            if i.response.is_done():
                await i.followup.send(msg, ephemeral=True)
            else:
                await i.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass


async def setup(bot):
    await bot.add_cog(Moderation(bot))
