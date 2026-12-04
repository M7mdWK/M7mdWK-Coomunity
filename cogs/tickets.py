import io, re, asyncio
import discord
from discord.ext import commands
from utils import fmt, build_embed, text_channel, roles_from, has_any_role, to_int, emoji_or_none, color


def slug(s):
    s = re.sub(r"[^\w\-]+", "-", (s or "ticket").strip().lower(), flags=re.UNICODE).strip("-")
    return s or "ticket"


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.busy = set()

    async def cog_load(self):
        self.bot.actions["tickets"] = self.send_panel

    # -------- panel --------
    async def send_panel(self, guild, cfg):
        t = cfg["tickets"]
        ch = text_channel(guild, t.get("panel_channel"))
        if not ch:
            return "Choose the panel channel first."
        e = build_embed(t, guild=guild)
        view = discord.ui.View(timeout=None)
        opts = [o for o in t.get("options", []) if o.get("label")][:25]
        if opts:
            sel = discord.ui.Select(custom_id="tk:sel", placeholder=t.get("button_label") or "Open ticket")
            for n, o in enumerate(opts):
                sel.add_option(label=o["label"][:100], value=str(n),
                               description=(o.get("description") or None) and o["description"][:100],
                               emoji=emoji_or_none(o.get("emoji")))
            view.add_item(sel)
        else:
            view.add_item(discord.ui.Button(custom_id="tk:open:-1", label=t.get("button_label") or "Open ticket",
                                            emoji="🎫", style=discord.ButtonStyle.primary))
        await ch.send(embed=e, view=view)
        return f"Ticket panel sent to #{ch.name}"

    # -------- open --------
    async def open_ticket(self, i, idx):
        cfg = self.bot.store.get(i.guild.id)
        t = cfg["tickets"]
        if not t.get("enabled", True):
            return await i.response.send_message("Tickets are closed right now.", ephemeral=True)
        opt = {}
        opts = [o for o in t.get("options", []) if o.get("label")]
        if 0 <= idx < len(opts):
            opt = opts[idx]
        key = (i.guild.id, i.user.id)
        if key in self.busy:
            return await i.response.send_message("Your ticket is being created…", ephemeral=True)
        if t.get("one_per_user", True):
            for c in i.guild.text_channels:
                if c.topic and c.topic.startswith(f"ticket:{i.user.id}:"):
                    return await i.response.send_message(f"You already have an open ticket: {c.mention}", ephemeral=True)
        self.busy.add(key)
        try:
            await i.response.defer(ephemeral=True, thinking=True)
            category = i.guild.get_channel(to_int(opt.get("category") or t.get("category")))
            if not isinstance(category, discord.CategoryChannel):
                category = None
            staff = roles_from(i.guild, opt.get("roles") or t.get("roles"))
            ow = {
                i.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                i.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True),
                i.guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
            }
            for r in staff:
                ow[r] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
            t["counter"] = int(t.get("counter") or 0) + 1
            await self.bot.store.save(i.guild.id, cfg)
            name = f"{slug(opt.get('name') or t.get('name'))}-{t['counter']:04d}"
            ch = await i.guild.create_text_channel(name, category=category, overwrites=ow,
                                                   topic=f"ticket:{i.user.id}:{opt.get('label', '')}",
                                                   reason=f"Ticket by {i.user}")
            e = discord.Embed(title=f"🎫 {opt.get('label') or 'Ticket'}",
                              description=fmt(opt.get("message") or t.get("welcome"), i.user),
                              color=color(t.get("color")))
            e.set_footer(text=f"Ticket #{t['counter']:04d} · {i.user}")
            v = discord.ui.View(timeout=None)
            v.add_item(discord.ui.Button(custom_id="tk:claim", label="Claim", emoji="🙋", style=discord.ButtonStyle.success))
            v.add_item(discord.ui.Button(custom_id="tk:close", label="Close", emoji="🔒", style=discord.ButtonStyle.danger))
            mentions = " ".join(r.mention for r in staff)
            await ch.send(content=f"{i.user.mention} {mentions}".strip(), embed=e, view=v,
                          allowed_mentions=discord.AllowedMentions(users=True, roles=True))
            await i.followup.send(f"Your ticket is ready: {ch.mention}", ephemeral=True)
            await self.bot.log(i.guild, "mod", discord.Embed(title="🎫 Ticket opened", color=0x57F287,
                               description=f"{ch.mention} by {i.user.mention}" + (f" · {opt.get('label')}" if opt else "")))
        except discord.Forbidden:
            await i.followup.send("I need the **Manage Channels** permission to open tickets.", ephemeral=True)
        finally:
            self.busy.discard(key)

    def is_staff(self, member, t):
        return member.guild_permissions.manage_channels or has_any_role(member, t.get("roles")) or any(
            has_any_role(member, o.get("roles")) for o in t.get("options", []))

    async def close_ticket(self, i):
        t = self.bot.store.get(i.guild.id)["tickets"]
        ch = i.channel
        if not (ch.topic or "").startswith("ticket:"):
            return await i.response.send_message("This is not a ticket.", ephemeral=True)
        owner_id = to_int(ch.topic.split(":")[1])
        if i.user.id != owner_id and not self.is_staff(i.user, t):
            return await i.response.send_message("Only staff or the ticket owner can close it.", ephemeral=True)
        await i.response.send_message("🔒 Closing ticket in 5 seconds…")
        lines = []
        async for m in ch.history(limit=1000, oldest_first=True):
            stamp = m.created_at.strftime("%Y-%m-%d %H:%M")
            body = m.content or ""
            if m.embeds:
                body += " " + " ".join(f"[embed: {e.title or e.description or ''}]" for e in m.embeds)
            if m.attachments:
                body += " " + " ".join(a.url for a in m.attachments)
            lines.append(f"[{stamp}] {m.author}: {body}")
        log = text_channel(i.guild, t.get("log_channel"))
        if log:
            f = discord.File(io.BytesIO("\n".join(lines).encode("utf-8")), filename=f"{ch.name}.txt")
            try:
                await log.send(embed=discord.Embed(title="📁 Ticket closed", color=0xED4245,
                               description=f"**{ch.name}**\nOwner: <@{owner_id}>\nClosed by: {i.user.mention}"), file=f)
            except discord.HTTPException:
                pass
        await asyncio.sleep(5)
        try:
            await ch.delete(reason=f"Ticket closed by {i.user}")
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_interaction(self, i: discord.Interaction):
        if i.type != discord.InteractionType.component or not i.guild:
            return
        cid = (i.data or {}).get("custom_id", "")
        if cid == "tk:sel":
            vals = i.data.get("values") or ["-1"]
            await self.open_ticket(i, int(vals[0]))
            try:
                await i.message.edit(view=discord.ui.View.from_message(i.message, timeout=None))
            except Exception:
                pass
        elif cid.startswith("tk:open"):
            await self.open_ticket(i, -1)
        elif cid == "tk:close":
            await self.close_ticket(i)
        elif cid == "tk:claim":
            t = self.bot.store.get(i.guild.id)["tickets"]
            if not self.is_staff(i.user, t):
                return await i.response.send_message("Only staff can claim tickets.", ephemeral=True)
            await i.response.send_message(embed=discord.Embed(description=f"🙋 {i.user.mention} claimed this ticket.",
                                                              color=0x57F287))


async def setup(bot):
    await bot.add_cog(Tickets(bot))
