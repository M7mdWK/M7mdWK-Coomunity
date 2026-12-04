"""Ticket system: panel button -> private channel -> claim / close with transcript."""
import asyncio
import io

import discord
from discord import app_commands
from discord.ext import commands

from utils import fmt, make_embed, to_int, guild_color, panel_embed


class NoteModal(discord.ui.Modal):
    def __init__(self, cog, owner_id, remind=False):
        super().__init__(title="تذكير بالتذكرة" if remind else "ملاحظة لصاحب التذكرة", timeout=600)
        self.cog, self.owner_id, self.remind = cog, owner_id, remind
        self.text = discord.ui.TextInput(
            label="رسالة التذكير (اختياري)" if remind else "الملاحظة",
            style=discord.TextStyle.paragraph, max_length=1500, required=not remind,
            placeholder="مثال: لا تنسى ترد علينا بالتذكرة" if remind else "اكتب الملاحظة اللي بتنرسل له بالخاص")
        self.add_item(self.text)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.dm_owner(interaction, self.owner_id, str(self.text.value or "").strip(), self.remind)


class DiscountModal(discord.ui.Modal):
    def __init__(self, cog, message):
        super().__init__(title="كود الخصم", timeout=600)
        self.cog, self.message = cog, message
        self.code = discord.ui.TextInput(label="اكتب كود الخصم", max_length=60, placeholder="CODE10")
        self.add_item(self.code)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.apply_discount(interaction, str(self.code.value).strip(), self.message)


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # Called by the dashboard
    async def send_panel(self, guild: discord.Guild):
        cfg = await self.bot.db.get(guild.id, "tickets")
        channel = guild.get_channel(to_int(cfg["panel_channel"]) or 0)
        if not channel:
            return "Choose a panel channel first."
        embed = panel_embed(await guild_color(self.bot, guild), cfg["panel_title"], cfg["panel_description"],
                            cfg.get("color"), cfg.get("image_url"))
        view = discord.ui.View(timeout=None)
        options = [o for o in cfg.get("options", []) if o.get("label")][:25]
        if options:
            select = discord.ui.Select(placeholder=(cfg.get("placeholder") or "Select a ticket option")[:150],
                                       custom_id="cf:ticket:select", min_values=1, max_values=1)
            for i, o in enumerate(cfg["options"][:25]):
                if not o.get("label"):
                    continue
                select.add_option(label=o["label"][:100], value=str(i),
                                  description=(o.get("description") or None) and o["description"][:100],
                                  emoji=o.get("emoji") or None)
            view.add_item(select)
        else:
            view.add_item(discord.ui.Button(label=cfg["button_label"] or "Open Ticket", emoji="🎫",
                                            style=discord.ButtonStyle.primary, custom_id="cf:ticket:open"))
        await channel.send(embed=embed, view=view)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        cid = (interaction.data or {}).get("custom_id", "")
        if cid == "cf:ticket:open":
            await self.open_ticket(interaction)
        elif cid == "cf:ticket:select":
            await self.open_ticket(interaction, int(interaction.data["values"][0]))
        elif cid == "cf:ticket:close":
            await self.close_ticket(interaction)
        elif cid == "cf:ticket:claim":
            await self.claim_ticket(interaction)
        elif cid in ("cf:ticket:note", "cf:ticket:remind"):
            await self.staff_dm(interaction, remind=cid.endswith("remind"))
        elif cid == "cf:ticket:discount":
            await self.discount_click(interaction)

    async def _is_staff(self, member, cfg):
        staff = {to_int(r) for r in cfg["support_roles"]}
        for o in cfg.get("options", []):
            staff |= {to_int(r) for r in o.get("support_roles", [])}
        return member.guild_permissions.manage_channels or any(r.id in staff for r in member.roles)

    async def open_ticket(self, interaction: discord.Interaction, option_index=None):
        guild, user = interaction.guild, interaction.user
        cfg = await self.bot.db.get(guild.id, "tickets")
        opts = cfg.get("options", [])
        opt = opts[option_index] if option_index is not None and 0 <= option_index < len(opts) else {}
        support_roles = opt.get("support_roles") or cfg["support_roles"]
        category_id = opt.get("category") or cfg["category"]
        welcome = opt.get("welcome_message") or cfg["welcome_message"]
        prefix = "-".join((opt.get("name") or "ticket").lower().split())[:40] or "ticket"
        if not cfg["enabled"]:
            return await interaction.response.send_message("Tickets are disabled.", ephemeral=True)
        if await self.bot.db.count_open_tickets(guild.id, user.id) >= int(cfg["max_open"] or 1):
            return await interaction.response.send_message("You already have an open ticket.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        number = await self.bot.db.next_ticket_number(guild.id)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
        }
        for rid in support_roles:
            role = guild.get_role(to_int(rid) or 0)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        category = guild.get_channel(to_int(category_id) or 0)
        try:
            channel = await guild.create_text_channel(
                f"{prefix}-{number:04d}", overwrites=overwrites,
                category=category if isinstance(category, discord.CategoryChannel) else None,
                topic=f"Ticket of {user} ({user.id})",
            )
        except discord.HTTPException:
            return await interaction.followup.send("I couldn't create the ticket channel (missing permissions).", ephemeral=True)
        await self.bot.db.open_ticket(channel.id, guild.id, user.id, number)
        title = f"{opt['label']} • #{number:04d}" if opt.get("label") else f"Ticket #{number:04d}"
        embed = panel_embed(await guild_color(self.bot, guild), title, fmt(welcome, user, guild),
                            cfg.get("color"), opt.get("image") or cfg.get("ticket_image"))
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Claim", emoji="🙋", style=discord.ButtonStyle.success, custom_id="cf:ticket:claim"))
        view.add_item(discord.ui.Button(label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="cf:ticket:close"))
        if cfg.get("staff_tools", True):
            view.add_item(discord.ui.Button(label="ملاحظة", emoji="📝", style=discord.ButtonStyle.secondary, custom_id="cf:ticket:note"))
            view.add_item(discord.ui.Button(label="تذكير", emoji="🔔", style=discord.ButtonStyle.secondary, custom_id="cf:ticket:remind"))
        if opt.get("discount_button") or (not opt and cfg.get("discount_button")):
            view.add_item(discord.ui.Button(label=(cfg.get("discount_label") or "كود خصم")[:80], emoji="🏷️",
                                            style=discord.ButtonStyle.primary, custom_id="cf:ticket:discount"))
        mentions = " ".join(f"<@&{to_int(r)}>" for r in support_roles if to_int(r))
        await channel.send(content=f"{user.mention} {mentions}", embed=embed, view=view)
        await interaction.followup.send(f"Your ticket: {channel.mention}", ephemeral=True)

    async def _ticket_or_error(self, interaction):
        ticket = await self.bot.db.get_ticket(interaction.channel.id)
        if not ticket or not ticket[4]:
            await interaction.response.send_message("هذه ليست تذكرة مفتوحة.", ephemeral=True)
            return None
        return ticket

    async def staff_dm(self, interaction, remind=False):
        ticket = await self._ticket_or_error(interaction)
        if not ticket:
            return
        cfg = await self.bot.db.get(interaction.guild.id, "tickets")
        if not await self._is_staff(interaction.user, cfg):
            return await interaction.response.send_message("هذا الزر للإدارة فقط.", ephemeral=True)
        await interaction.response.send_modal(NoteModal(self, ticket[2], remind))

    async def dm_owner(self, interaction, owner_id, text, remind):
        guild, channel = interaction.guild, interaction.channel
        member = guild.get_member(owner_id)
        if member is None:
            try:
                member = await guild.fetch_member(owner_id)
            except discord.HTTPException:
                return await interaction.response.send_message("صاحب التذكرة لم يعد في السيرفر.", ephemeral=True)
        color = await guild_color(self.bot, guild)
        if remind:
            embed = discord.Embed(title="🔔 تذكير بالتذكرة", color=color, description=(
                f"عندك تذكرة مفتوحة في **{guild.name}** بانتظار ردك.\n"
                f"➡️ {channel.mention}" + (f"\n\n{text}" if text else "")))
        else:
            embed = discord.Embed(title="📝 ملاحظة من الإدارة", color=color, description=text)
            embed.add_field(name="التذكرة", value=channel.mention)
        embed.set_footer(text=f"{guild.name} • من {interaction.user.display_name}",
                         icon_url=guild.icon.url if guild.icon else None)
        link = discord.ui.View()
        link.add_item(discord.ui.Button(label="فتح التذكرة", url=channel.jump_url))
        try:
            await member.send(embed=embed, view=link)
        except discord.HTTPException:
            return await interaction.response.send_message(
                f"❌ ما قدرت أرسل لـ {member.mention} بالخاص (الخاص مقفل عنده).", ephemeral=True)
        what = "تذكير" if remind else "ملاحظة"
        await interaction.response.send_message(embed=discord.Embed(
            color=color, description=f"✅ تم إرسال {what} لـ {member.mention} على الخاص بواسطة {interaction.user.mention}"))

    async def discount_click(self, interaction):
        ticket = await self._ticket_or_error(interaction)
        if not ticket:
            return
        cfg = await self.bot.db.get(interaction.guild.id, "tickets")
        if interaction.user.id != ticket[2] and not await self._is_staff(interaction.user, cfg):
            return await interaction.response.send_message("فقط صاحب التذكرة يقدر يضع كود خصم.", ephemeral=True)
        await interaction.response.send_modal(DiscountModal(self, interaction.message))

    async def apply_discount(self, interaction, code, message):
        cfg = await self.bot.db.get(interaction.guild.id, "tickets")
        match = next((c for c in cfg.get("discount_codes", [])
                      if c.get("active", True) and str(c.get("code", "")).strip()
                      and str(c["code"]).strip().lower() == code.lower()), None)
        if not match:
            return await interaction.response.send_message("❌ كود الخصم غير صحيح أو منتهي.", ephemeral=True)
        value = str(match.get("value") or "").strip()
        text = (cfg.get("discount_message") or "✅ تم وضع كود خصم: **{code}**")
        text = text.replace("{code}", str(match["code"]).strip()).replace("{value}", value or "-")
        text = fmt(text, interaction.user, interaction.guild)
        embed = discord.Embed(color=discord.Color.green(), description=text)
        if value and "{value}" not in (cfg.get("discount_message") or ""):
            embed.add_field(name="قيمة الخصم", value=value)
        embed.set_footer(text=f"بواسطة {interaction.user}", icon_url=interaction.user.display_avatar.url)
        await interaction.response.send_message(embed=embed)
        if message is not None:
            try:
                view = discord.ui.View.from_message(message, timeout=None)
                for item in view.children:
                    if getattr(item, "custom_id", None) == "cf:ticket:discount":
                        item.disabled = True
                        item.label = "تم وضع الكود"
                await message.edit(view=view)
            except discord.HTTPException:
                pass

    async def claim_ticket(self, interaction):
        cfg = await self.bot.db.get(interaction.guild.id, "tickets")
        if not await self._is_staff(interaction.user, cfg):
            return await interaction.response.send_message("Only staff can claim tickets.", ephemeral=True)
        await interaction.response.send_message(embed=await make_embed(
            self.bot, interaction.guild, description=f"🙋 Ticket claimed by {interaction.user.mention}"))

    async def close_ticket(self, interaction):
        ticket = await self.bot.db.get_ticket(interaction.channel.id)
        if not ticket or not ticket[4]:
            return await interaction.response.send_message("This is not an open ticket.", ephemeral=True)
        cfg = await self.bot.db.get(interaction.guild.id, "tickets")
        if interaction.user.id != ticket[2] and not await self._is_staff(interaction.user, cfg):
            return await interaction.response.send_message("You can't close this ticket.", ephemeral=True)
        await interaction.response.send_message("🔒 Closing ticket in 5 seconds...")
        await self.bot.db.close_ticket(interaction.channel.id)
        lines = []
        async for m in interaction.channel.history(limit=1000, oldest_first=True):
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author}: {m.content}")
        log_ch = interaction.guild.get_channel(to_int(cfg["log_channel"]) or 0)
        if log_ch:
            embed = await make_embed(self.bot, interaction.guild, f"Ticket #{ticket[3]:04d} closed")
            embed.add_field(name="Opened by", value=f"<@{ticket[2]}>")
            embed.add_field(name="Closed by", value=interaction.user.mention)
            file = discord.File(io.BytesIO("\n".join(lines).encode()), filename=f"ticket-{ticket[3]:04d}.txt")
            try:
                await log_ch.send(embed=embed, file=file)
            except discord.HTTPException:
                pass
        await asyncio.sleep(5)
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}")
        except discord.HTTPException:
            pass

    @app_commands.command(description="Add a member to this ticket")
    @app_commands.default_permissions(manage_channels=True)
    async def ticketadd(self, interaction: discord.Interaction, member: discord.Member):
        if not await self.bot.db.get_ticket(interaction.channel.id):
            return await interaction.response.send_message("This is not a ticket.", ephemeral=True)
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
        await interaction.response.send_message(f"Added {member.mention} to the ticket.")

    @app_commands.command(description="Remove a member from this ticket")
    @app_commands.default_permissions(manage_channels=True)
    async def ticketremove(self, interaction: discord.Interaction, member: discord.Member):
        if not await self.bot.db.get_ticket(interaction.channel.id):
            return await interaction.response.send_message("This is not a ticket.", ephemeral=True)
        await interaction.channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"Removed {member.mention} from the ticket.")


async def setup(bot):
    await bot.add_cog(Tickets(bot))
