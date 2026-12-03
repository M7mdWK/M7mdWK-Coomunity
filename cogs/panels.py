"""Messages & embeds, rules, self roles, color roles, applications (DM questions)."""
import asyncio, json
import discord
from discord.ext import commands, tasks
from db import DEFAULTS, PROTECTED_KEYS
from utils import (fmt, build_embed, embed_is_empty, link_view, text_channel, roles_from, has_any_role,
                   to_int, emoji_or_none, color)


# where each application panel was posted, so the bot can update it: {"panel index": [channel id, message id]}
DEFAULTS.setdefault("apply_msgs", {})
PROTECTED_KEYS.add("apply_msgs")


class Panels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.sessions = set()   # (guild_id, user_id) with an application in progress
        self.panel_sig = {}     # (guild_id, panel index) -> what the posted panel currently shows

    async def cog_load(self):
        self.bot.actions.update({"embed": self.send_embed, "rules": self.send_rules,
                                 "selfroles": self.send_selfroles, "colors": self.send_colors})
        self.refresh_panels.start()
        for n in range(10):   # one "send" button per application panel
            self.bot.actions[f"apply{n}"] = (lambda g, c, n=n: self.send_apply(g, c, n))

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

    @staticmethod
    def questions_of(opt):
        return [q.strip() for q in (opt.get("questions") or "").splitlines() if q.strip()][:20]

    def apply_panel(self, guild, cfg, n):
        """Embed + menu for panel n. Closed options are hidden. Returns (embed, view or None, signature)."""
        p = cfg["apply"]["panels"][n]
        opts = [(k, o) for k, o in enumerate(p.get("options", []))
                if o.get("label") and self.questions_of(o) and o.get("open", True) is not False][:25]
        e = build_embed(p, guild=guild)
        view = None
        if opts:
            sel = discord.ui.Select(custom_id=f"ap:sel:{n}", placeholder=(p.get("placeholder") or "Choose what to apply for")[:150])
            for k, o in opts:
                sel.add_option(label=o["label"][:100], value=str(k), emoji=emoji_or_none(o.get("emoji")),
                               description=(o.get("description") or None) and o["description"][:100])
            view = discord.ui.View(timeout=None)
            view.add_item(sel)
        sig = json.dumps([p.get(x) for x in ("title", "description", "color", "image", "placeholder")]
                         + [[k, o.get("label"), o.get("emoji"), o.get("description")] for k, o in opts], ensure_ascii=False)
        return e, view, sig

    async def send_apply(self, guild, cfg, n):
        panels = cfg["apply"].get("panels", [])
        if n >= len(panels):
            return "Save the panel first."
        p = panels[n]
        ch = text_channel(guild, p.get("channel"))
        if not ch:
            return "Choose the channel for this panel first."
        all_opts = [o for o in p.get("options", []) if o.get("label") and self.questions_of(o)]
        if not all_opts:
            return "Add at least one option with questions."
        if not any(text_channel(guild, o.get("review_channel") or cfg["apply"].get("review_channel")) for o in all_opts):
            return "Choose a review channel first (General or inside the option)."
        e, view, sig = self.apply_panel(guild, cfg, n)
        msg = await ch.send(embed=e, view=view) if view else await ch.send(embed=e)
        fresh = self.bot.store.get(guild.id)
        fresh.setdefault("apply_msgs", {})[str(n)] = [str(ch.id), str(msg.id)]
        await self.bot.store.save(guild.id, fresh)
        self.panel_sig[(guild.id, n)] = sig
        closed = "" if view else " (all options are closed, so no menu yet)"
        return f"Application panel sent to #{ch.name}{closed}"

    @tasks.loop(seconds=20)
    async def refresh_panels(self):
        """Keeps posted panels in sync: closing an option removes it from the menu, opening it brings it back."""
        for guild in list(self.bot.guilds):
            cfg = self.bot.store.get(guild.id)
            msgs = cfg.get("apply_msgs") or {}
            panels = cfg["apply"].get("panels", [])
            gone = []
            for key, (cid, mid) in list(msgs.items()):
                n = to_int(key)
                if n is None or n >= len(panels):
                    continue
                e, view, sig = self.apply_panel(guild, cfg, n)
                if self.panel_sig.get((guild.id, n)) == sig:
                    continue
                ch = text_channel(guild, cid)
                if not ch:
                    gone.append(key)
                    continue
                try:
                    await ch.get_partial_message(int(mid)).edit(embed=e, view=view)
                    self.panel_sig[(guild.id, n)] = sig
                except discord.NotFound:
                    gone.append(key)
                except discord.HTTPException as ex:
                    print("Panel refresh failed:", ex)
                    self.panel_sig[(guild.id, n)] = sig   # don't retry every 20 seconds
            if gone:
                fresh = self.bot.store.get(guild.id)
                for key in gone:
                    fresh.get("apply_msgs", {}).pop(key, None)
                await self.bot.store.save(guild.id, fresh)

    @refresh_panels.before_loop
    async def before_refresh(self):
        await self.bot.wait_until_ready()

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
            elif cid.startswith("ap:sel:"):
                await self.apply_select(i, to_int(cid.split(":")[2]) or 0)
            elif cid.startswith(("ap:acc:", "ap:rej:")):
                await self.apply_review(i, cid)
            elif cid == "ap:open":
                await i.response.send_message("This panel is old. Ask the staff to send the new one.", ephemeral=True)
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

    async def apply_select(self, i, n):
        a = self.bot.store.get(i.guild.id)["apply"]
        panels = a.get("panels", [])
        k = to_int((i.data.get("values") or ["-1"])[0])
        if not a.get("enabled", True):
            return await i.response.send_message("Applications are closed right now.", ephemeral=True)
        if n >= len(panels) or k is None or not (0 <= k < len(panels[n].get("options", []))):
            return await i.response.send_message("This option is no longer available.", ephemeral=True)
        opt = panels[n]["options"][k]
        if opt.get("open", True) is False:
            msg = (opt.get("closed_message") or "").strip() or "❌ التقديم على **{option}** مغلق حالياً. تابع السيرفر عشان تعرف لما يفتح."
            return await i.response.send_message(fmt(msg, i.user).replace("{option}", opt.get("label", "")), ephemeral=True)
        qs = self.questions_of(opt)
        if not qs:
            return await i.response.send_message("This application is not set up yet.", ephemeral=True)
        key = (i.guild.id, i.user.id)
        if key in self.sessions:
            return await i.response.send_message("You already have an application open in your DMs. Finish it or type `cancel` there.", ephemeral=True)
        await i.response.defer(ephemeral=True, thinking=True)
        try:
            await i.message.edit(view=discord.ui.View.from_message(i.message, timeout=None))   # reset the menu
        except Exception:
            pass
        intro = discord.Embed(title=f"📝 {opt['label']}", color=color(panels[n].get("color")),
                              description=f"Application for **{i.guild.name}**\n{len(qs)} questions. Answer each one in a message here.\nType `cancel` at any time to stop.")
        try:
            dm = await i.user.create_dm()
            await dm.send(embed=intro)
        except discord.HTTPException:
            return await i.followup.send("I can't send you a DM. Turn on **Direct Messages** for this server "
                                         "(server name → Privacy Settings) and try again.", ephemeral=True)
        await i.followup.send("Check your DMs 📩", ephemeral=True)
        self.sessions.add(key)
        asyncio.create_task(self.run_application(i.guild, i.user, dm, n, k, qs))

    async def run_application(self, guild, user, dm, n, k, qs):
        key = (guild.id, user.id)
        answers = []
        try:
            for num, q in enumerate(qs, 1):
                await dm.send(embed=discord.Embed(title=f"Question {num}/{len(qs)}", description=q, color=0x2F8CFF)
                              .set_footer(text="Type cancel to stop · 10 minutes per answer"))
                try:
                    m = await self.bot.wait_for("message", timeout=600,
                                                check=lambda m: m.author.id == user.id and m.guild is None)
                except asyncio.TimeoutError:
                    await dm.send("⏰ Time is up, the application was cancelled. You can start again from the server.")
                    return
                text = (m.content or "").strip()
                if text.lower() in ("cancel", "الغاء", "إلغاء", "الغاء التقديم"):
                    await dm.send("Application cancelled.")
                    return
                if m.attachments:
                    text = (text + "\n" + "\n".join(x.url for x in m.attachments)).strip()
                answers.append((q, text or "—"))
            a = self.bot.store.get(guild.id)["apply"]
            panels = a.get("panels", [])
            opt = panels[n]["options"][k] if n < len(panels) and k < len(panels[n].get("options", [])) else {}
            ch = text_channel(guild, opt.get("review_channel") or a.get("review_channel"))
            if not ch:
                await dm.send("Sorry, the staff didn't set a review channel yet. Your answers were not sent.")
                return
            e = discord.Embed(title=f"📝 New application · {opt.get('label', 'Application')}", color=0x2F8CFF,
                              description=f"**Applicant:** {user.mention} · {user}\nAccount created {discord.utils.format_dt(user.created_at, 'R')}")
            for q, ans in answers[:25]:
                e.add_field(name=q[:256], value=ans[:1024], inline=False)
            e.set_thumbnail(url=user.display_avatar.url)
            v = discord.ui.View(timeout=None)
            v.add_item(discord.ui.Button(custom_id=f"ap:acc:{user.id}:{n}:{k}", label="Accept", emoji="✅", style=discord.ButtonStyle.success))
            v.add_item(discord.ui.Button(custom_id=f"ap:rej:{user.id}:{n}:{k}", label="Reject", emoji="✖️", style=discord.ButtonStyle.danger))
            await ch.send(embed=e, view=v)
            await dm.send(embed=discord.Embed(description="✅ Your application was sent to the staff. Good luck!", color=0x57F287))
        except discord.HTTPException as e:
            print("Application error:", e)
        finally:
            self.sessions.discard(key)

    async def apply_review(self, i, cid):
        a = self.bot.store.get(i.guild.id)["apply"]
        if not (i.user.guild_permissions.manage_roles or has_any_role(i.user, a.get("reviewer_roles"))):
            return await i.response.send_message("Only reviewers can do this.", ephemeral=True)
        parts = cid.split(":")
        accepted = parts[1] == "acc"
        uid = to_int(parts[2])
        n, k = (to_int(parts[3]), to_int(parts[4])) if len(parts) >= 5 else (None, None)
        opt = {}
        panels = a.get("panels", [])
        if n is not None and n < len(panels) and k is not None and k < len(panels[n].get("options", [])):
            opt = panels[n]["options"][k]
        member = i.guild.get_member(uid or 0)
        note = ""
        if accepted and member:
            role = i.guild.get_role(to_int(opt.get("accept_role")))
            if role:
                await member.add_roles(role, reason=f"Application accepted by {i.user}")
                note = f" · gave {role.mention}"
        dm_note = ""
        if member:
            label = opt.get("label") or "Application"
            custom = (opt.get("accept_message") if accepted else opt.get("reject_message")) or ""
            text = custom.strip() or (f"Your application for **{label}** was accepted ✅" if accepted
                                      else f"Your application for **{label}** was not accepted this time.")
            text = fmt(text, member).replace("{option}", label)
            e_dm = discord.Embed(title=("✅ Application accepted" if accepted else "✖️ Application rejected"),
                                 description=text[:4096], color=0x57F287 if accepted else 0xED4245)
            e_dm.set_footer(text=f"{i.guild.name} · {label}")
            try:
                await member.send(embed=e_dm)
                dm_note = " · message sent in DM"
            except discord.HTTPException:
                dm_note = " · could not DM the member (DMs closed)"
        elif uid:
            dm_note = " · member left the server"
        e = i.message.embeds[0] if i.message.embeds else discord.Embed()
        e.color = 0x57F287 if accepted else 0xED4245
        e.add_field(name="Result", value=("✅ Accepted" if accepted else "✖️ Rejected") + f" by {i.user.mention}{note}{dm_note}", inline=False)
        await i.response.edit_message(embed=e, view=None)


async def setup(bot):
    await bot.add_cog(Panels(bot))
