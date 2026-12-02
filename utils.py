import discord


def to_int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def color(value, default=0x2F8CFF):
    try:
        return int(str(value).strip().lstrip("#"), 16)
    except (TypeError, ValueError):
        return default


def fmt(text, member=None, guild=None):
    if not text:
        return text
    g = guild or (member.guild if member is not None and hasattr(member, "guild") else None)
    rep = {}
    if member is not None:
        rep.update({"{user}": member.mention, "{user.name}": member.name,
                    "{user.id}": str(member.id), "{username}": member.display_name})
    if g is not None:
        rep.update({"{server}": g.name, "{count}": str(g.member_count)})
    for k, v in rep.items():
        text = text.replace(k, v)
    return text


def valid_url(u):
    return isinstance(u, str) and u.startswith(("http://", "https://"))


def build_embed(d, member=None, guild=None, description=None):
    e = discord.Embed(title=fmt(d.get("title"), member, guild) or None,
                      description=description if description is not None else (fmt(d.get("description"), member, guild) or None),
                      color=color(d.get("color")))
    if valid_url(d.get("image")):
        e.set_image(url=d["image"])
    if valid_url(d.get("thumbnail")):
        e.set_thumbnail(url=d["thumbnail"])
    if d.get("footer"):
        e.set_footer(text=fmt(d["footer"], member, guild))
    if d.get("author"):
        e.set_author(name=fmt(d["author"], member, guild))
    return e


def embed_is_empty(e):
    return not (e.title or e.description or e.image or e.thumbnail or e.footer.text or e.author.name)


def link_view(buttons):
    view = discord.ui.View(timeout=None)
    for b in (buttons or [])[:5]:
        if b.get("label") and valid_url(b.get("url")):
            view.add_item(discord.ui.Button(label=b["label"][:80], url=b["url"]))
    return view if view.children else None


def emoji_or_none(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return discord.PartialEmoji.from_str(s)
    except Exception:
        return None


def text_channel(guild, cid):
    ch = guild.get_channel(to_int(cid)) if guild else None
    return ch if isinstance(ch, (discord.TextChannel, discord.Thread)) else None


def roles_from(guild, ids):
    out = []
    for i in ids or []:
        r = guild.get_role(to_int(i))
        if r and not r.managed and not r.is_default():
            out.append(r)
    return out


def has_any_role(member, ids):
    ids = {to_int(i) for i in ids or []}
    return any(r.id in ids for r in getattr(member, "roles", []))
