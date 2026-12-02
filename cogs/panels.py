"""Messages & embeds, rules, self roles, color roles, applications."""
import discord
from discord.ext import commands
from utils import (build_embed, embed_is_empty, link_view, text_channel, roles_from, has_any_role,
                   to_int, emoji_or_none, color)


class ApplyModal(discord.ui.Modal):
    def __init__(self, cog, questions):
        super().__init__(title="Application", timeout=900)
        self.cog = cog
        self.inputs = []
        for q in questions[:5]:
            ti = discord.ui.TextInput(label=q[:45], style=discord.TextStyle.paragraph, max_length=1000, required=True)
            self.add_item(ti)
            self.inputs.append((q, ti))

    async def on_submit(self, i: discord.Interaction):
        a = self.cog.bot.store.get(i.guild.id)["apply"]
        ch = text_channel(i.guild, a.get("review_channel"))
        if not ch:
            return await i.response.send_message("Applications are not set up yet.", ephemeral=True)
        e = discord.Embed(title="📝 New application", color=color(a.get("color")),
                          description=f"**Applicant:** {i.user.mention} · {i.user}\nAccount created {discord.utils.format_dt(i.user.created_at, 'R')}")
        for q, ti in self.inputs:
            e.add_field(name=q[:256], value=(ti.value or "—")[:1024], inline=False)
        e.set_thumbnail(url=i.user.display_avatar.url)
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(custom_id=f"ap:acc:{i.user.id}", label="Accept", emoji="✅", style=discord.ButtonStyle.success))
        v.add_item(discord.ui.Button(custom_id=f"ap:rej:{i.user.id}", label="Reject", emoji="✖️", style=discord.ButtonStyle.danger))
        await ch.send(embed=e, view=v)
        await i.response.send_message("Your application was sent ✅ Good luck!", ephemeral=True)


class Panels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.bot.actions.update({"embed": self.send_embed, "rules": self.send_rules,
                                 "selfroles": self.send_selfroles, "colors": self.send_colors,
                                 "apply": self.send_apply})

    # ---------- senders (called from the dashboard) ----------
    async def send_embed(self, guild, cfg):
        d = cfg["embed"]
        ch = text_channel(guild, d.get("channel"))
        if not ch:
            return "Choose a channel first."
        e = build_embed(d, guild=guild)
        content = d.get("content") or None
        if embed_is_empty(e) and not content:
            return "The message is empty."
        kw = {"content": content, "allowed_mentions": discord.AllowedMentions(everyone=True, roles=True, users=True)}
        if not embed_is_empty(e):
            kw["embed"] = e
        v = link_view(d.get("buttons"))
        if v:
            kw["view"] = v
        await ch.send(**kw)
        return f"Message sent to #{ch.name}"

    async def send_rules(self, guild, cfg):
        r = cfg["rules"]
        ch = text_channel(guild, r.get("channel"))
        if not ch:
            return "Choose a channel first."
        items = [x.get("text") for x in r.get("items", []) if x.get("text")]
        if not items:
            return "Add at least one rule."
        desc = (r.get("intro") + "\n\n" if r.get("intro") else "") + "\n\n".join(
            f"**{n}.** {t}" for n, t in enumerate(items, 1))
        await ch.send(embed=build_embed(r, guild=guild, description=desc[:4096]))
        return f"Rules sent to #{ch.name}"

    async def send_selfroles(self, guild, cfg):
        s = cfg["selfroles"]
        ch = text_channel(guild, s.get("channel"))
        if not ch:
            return "Choose a channel first."
        items = [x for x in s.get("roles", []) if guild.get_role(to_int(x.get("role")))][:25]
        if not items:
            return "Add at least one role."
        v = discord.ui.View(timeout=None)
        if s.get("style") == "select":
            sel = discord.ui.Select(custom_id="sr:sel", placeholder="Choose roles", min_values=0, max_values=len(items))
            for x in items:
                role = guild.get_role(to_int(x["role"]))
                sel.add_option(label=(x.get("label") or role.name)[:100], value=str(role.id), emoji=emoji_or_none(x.get("emoji")))
            v.add_item(sel)
        else:
            for x in items:
                role = guild.get_role(to_int(x["role"]))
                v.add_item(discord.ui.Button(custom_id=f"sr:{role.id}", label=(x.get("label") or role.name)[:80],
                                             emoji=emoji_or_none(x.get("emoji")), style=discord.ButtonStyle.secondary))
        await ch.send(embed=build_embed(s, guild=guild), view=v)
        return f"Self roles sent to #{ch.name}"

    async def send_colors(self, guild, cfg):
        c = cfg["colors"]
        ch = text_channel(guild, c.get("channel"))
        if not ch:
            return "Choose a channel first."
        roles = roles_from(guild, c.get("roles"))[:24]
        if not roles:
            return "Add at least one color role."
        sel = discord.ui.Select(custom_id="clr", placeholder="🎨 Pick a color")
        for r in roles:
            sel.add_option(label=r.name[:100], value=str(r.id))
        sel.add_option(label="Remove my color", value="0", emoji="✖️")
        v = discord.ui.View(timeout=None)
        v.add_item(sel)
        await ch.send(embed=build_embed(c, guild=guild), view=v)
        return f"Color panel sent to #{ch.name}"

    async def send_apply(self, guild, cfg):
        a = cfg["apply"]
        ch = text_channel(guild, a.get("panel_channel"))
        if not ch:
            return "Choose the panel channel first."
        if not [q for q in a.get("questions", []) if q.get("q")]:
            return "Add at least one question."
        if not text_channel(guild, a.get("review_channel")):
            return "Choose the review channel first."
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(custom_id="ap:open", label=a.get("button_label") or "Apply", emoji="📝",
                                     style=discord.ButtonStyle.primary))
        await ch.send(embed=build_embed(a, guild=guild), view=v)
        return f"Application panel sent to #{ch.name}"

    # ---------- button / menu handling ----------
    @commands.Cog.listener()
    async def on_interaction(self, i: discord.Interaction):
        if i.type != discord.InteractionType.component or not i.guild:
            return
        cid = (i.data or {}).get("custom_id", "")
        try:
            if cid == "sr:sel":
                await self.selfrole_select(i)
            elif cid.startswith("sr:"):
                await self.selfrole_toggle(i, to_int(cid[3:]))
            elif cid == "clr":
                await self.color_pick(i)
            elif cid == "ap:open":
                await self.apply_open(i)
            elif cid.startswith("ap:"):
                await self.apply_review(i, cid)
        except discord.Forbidden:
            if not i.response.is_done():
                await i.response.send_message("My role must be higher than these roles.", ephemeral=True)

    async def selfrole_toggle(self, i, rid):
        role = i.guild.get_role(rid or 0)
        allowed = {str(x.get("role")) for x in self.bot.store.get(i.guild.id)["selfroles"].get("roles", [])}
        if not role or str(rid) not in allowed:
            return await i.response.send_message("This role is no longer available.", ephemeral=True)
        if role in i.user.roles:
            await i.user.remove_roles(role, reason="Self role")
            await i.response.send_message(f"Removed {role.mention}", ephemeral=True)
        else:
            await i.user.add_roles(role, reason="Self role")
            await i.response.send_message(f"Added {role.mention}", ephemeral=True)

    async def selfrole_select(self, i):
        allowed = {str(x.get("role")) for x in self.bot.store.get(i.guild.id)["selfroles"].get("roles", [])}
        added, removed = [], []
        for v in i.data.get("values", []):
            role = i.guild.get_role(to_int(v))
            if not role or v not in allowed:
                continue
            if role in i.user.roles:
                await i.user.remove_roles(role, reason="Self role")
                removed.append(role.mention)
            else:
                await i.user.add_roles(role, reason="Self role")
                added.append(role.mention)
        msg = (f"Added: {' '.join(added)}\n" if added else "") + (f"Removed: {' '.join(removed)}" if removed else "")
        await i.response.send_message(msg or "Nothing changed.", ephemeral=True)

    async def color_pick(self, i):
        c = self.bot.store.get(i.guild.id)["colors"]
        roles = roles_from(i.guild, c.get("roles"))
        val = (i.data.get("values") or ["0"])[0]
        old = [r for r in i.user.roles if r in roles]
        if old:
            await i.user.remove_roles(*old, reason="Color role")
        new = i.guild.get_role(to_int(val))
        if new and new in roles:
            await i.user.add_roles(new, reason="Color role")
            await i.response.send_message(f"Your color is now {new.mention} 🎨", ephemeral=True)
        else:
            await i.response.send_message("Color removed.", ephemeral=True)

    async def apply_open(self, i):
        a = self.bot.store.get(i.guild.id)["apply"]
        if not a.get("enabled", True):
            return await i.response.send_message("Applications are closed right now.", ephemeral=True)
        qs = [q["q"] for q in a.get("questions", []) if q.get("q")]
        if not qs:
            return await i.response.send_message("Applications are not set up yet.", ephemeral=True)
        await i.response.send_modal(ApplyModal(self, qs))

    async def apply_review(self, i, cid):
        a = self.bot.store.get(i.guild.id)["apply"]
        if not (i.user.guild_permissions.manage_roles or has_any_role(i.user, a.get("reviewer_roles"))):
            return await i.response.send_message("Only reviewers can do this.", ephemeral=True)
        _, act, uid = cid.split(":")
        member = i.guild.get_member(to_int(uid))
        accepted = act == "acc"
        note = ""
        if accepted and member:
            role = i.guild.get_role(to_int(a.get("accept_role")))
            if role:
                await member.add_roles(role, reason=f"Application accepted by {i.user}")
                note = f" · gave {role.mention}"
        if member:
            try:
                await member.send(f"**{i.guild.name}**: your application was " + ("accepted ✅" if accepted else "rejected ✖️"))
            except discord.HTTPException:
                pass
        e = i.message.embeds[0] if i.message.embeds else discord.Embed()
        e.color = 0x57F287 if accepted else 0xED4245
        e.add_field(name="Result", value=("✅ Accepted" if accepted else "✖️ Rejected") + f" by {i.user.mention}{note}", inline=False)
        await i.response.edit_message(embed=e, view=None)


async def setup(bot):
    await bot.add_cog(Panels(bot))
