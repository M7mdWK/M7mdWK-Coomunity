"""Dashboard web server: Discord login + JSON API + static files."""
import os, json, time, secrets
from urllib.parse import urlencode
from aiohttp import web
import discord
from db import DEFAULTS, PROTECTED_KEYS, merge

API = "https://discord.com/api/v10"
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "dashboard")
SESSIONS = {}   # sid -> {"user":..., "guilds":[...], "exp":...}
STATES = {}


def base_url(req):
    u = os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL")
    if u:
        return u.rstrip("/")
    proto = req.headers.get("X-Forwarded-Proto", req.scheme)
    return f"{proto}://{req.host}"


def session(req):
    s = SESSIONS.get(req.cookies.get("m7sid", ""))
    if s and s["exp"] > time.time():
        return s
    return None


def can_manage(g):
    p = int(g.get("permissions", 0))
    return g.get("owner") or p & 0x8 or p & 0x20


def make_app(bot):
    cid = os.getenv("CLIENT_ID", "")
    secret = os.getenv("CLIENT_SECRET", "")
    app = web.Application(client_max_size=2 * 1024 * 1024)
    r = web.RouteTableDef()

    def need_guild(req):
        s = session(req)
        if not s:
            raise web.HTTPUnauthorized(text="login")
        gid = req.match_info["gid"]
        if gid not in {g["id"] for g in s["guilds"]}:
            raise web.HTTPForbidden(text="no access")
        guild = bot.get_guild(int(gid))
        if not guild:
            raise web.HTTPNotFound(text="bot is not in this server")
        return s, guild

    def invite(gid=None):
        q = {"client_id": cid, "permissions": "8", "scope": "bot applications.commands"}
        if gid:
            q.update({"guild_id": gid, "disable_guild_select": "true"})
        return "https://discord.com/oauth2/authorize?" + urlencode(q)

    @r.get("/")
    async def index(req):
        return web.FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})

    @r.get("/health")
    async def health(req):
        return web.Response(text="ok")

    @r.get("/login")
    async def login(req):
        state = secrets.token_urlsafe(16)
        STATES[state] = time.time()
        q = {"client_id": cid, "redirect_uri": base_url(req) + "/callback", "response_type": "code",
             "scope": "identify guilds", "state": state, "prompt": "none"}
        raise web.HTTPFound(f"https://discord.com/oauth2/authorize?{urlencode(q)}")

    @r.get("/callback")
    async def callback(req):
        code, state = req.query.get("code"), req.query.get("state")
        if not code or STATES.pop(state, None) is None:
            raise web.HTTPFound("/")
        data = {"client_id": cid, "client_secret": secret, "grant_type": "authorization_code",
                "code": code, "redirect_uri": base_url(req) + "/callback"}
        http = bot.http_session
        async with http.post(f"{API}/oauth2/token", data=data) as resp:
            tok = await resp.json()
        if "access_token" not in tok:
            return web.Response(text=f"Login failed: {tok}", status=400)
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        async with http.get(f"{API}/users/@me", headers=h) as resp:
            user = await resp.json()
        async with http.get(f"{API}/users/@me/guilds", headers=h) as resp:
            guilds = await resp.json()
        guilds = [g for g in guilds if isinstance(g, dict) and can_manage(g)]
        sid = secrets.token_urlsafe(32)
        SESSIONS[sid] = {"user": user, "guilds": guilds, "exp": time.time() + 7 * 86400}
        res = web.HTTPFound("/")
        res.set_cookie("m7sid", sid, max_age=7 * 86400, httponly=True, samesite="Lax",
                       secure=base_url(req).startswith("https"))
        raise res

    @r.get("/logout")
    async def logout(req):
        SESSIONS.pop(req.cookies.get("m7sid", ""), None)
        res = web.HTTPFound("/")
        res.del_cookie("m7sid")
        raise res

    @r.get("/invite")
    async def invite_route(req):
        raise web.HTTPFound(invite(req.query.get("guild")))

    @r.get("/api/me")
    async def me(req):
        s = session(req)
        if not s:
            return web.json_response({"logged_in": False}, status=401)
        u = s["user"]
        avatar = f"https://cdn.discordapp.com/avatars/{u['id']}/{u['avatar']}.png?size=128" if u.get("avatar") else None
        gl = []
        for g in s["guilds"]:
            icon = f"https://cdn.discordapp.com/icons/{g['id']}/{g['icon']}.png?size=128" if g.get("icon") else None
            gl.append({"id": g["id"], "name": g["name"], "icon": icon,
                       "bot_in": bot.get_guild(int(g["id"])) is not None, "invite": invite(g["id"])})
        gl.sort(key=lambda g: (not g["bot_in"], g["name"].lower()))
        return web.json_response({"logged_in": True, "user": {"id": u["id"], "name": u.get("global_name") or u["username"],
                                  "avatar": avatar}, "guilds": gl, "invite": invite(),
                                  "bot": {"name": bot.user.name, "avatar": bot.user.display_avatar.url}})

    @r.get("/api/guild/{gid}")
    async def guild_data(req):
        s, g = need_guild(req)
        cfg = bot.store.get(g.id)
        cfg.pop("warns", None)
        cfg.pop("live_state", None)
        chans = [{"id": str(c.id), "name": c.name, "type": "text" if isinstance(c, discord.TextChannel) else
                  "voice" if isinstance(c, discord.VoiceChannel) else "category" if isinstance(c, discord.CategoryChannel) else "other",
                  "parent": c.category.name if getattr(c, "category", None) else ""} for c in g.channels]
        roles = [{"id": str(x.id), "name": x.name, "color": f"#{x.color.value:06x}" if x.color.value else "",
                  "managed": x.managed} for x in reversed(g.roles) if not x.is_default()]
        extra = {}
        for fn in getattr(bot, "guild_extras", []):
            try:
                extra.update(await fn(g))
            except Exception as e:
                print("guild extra failed:", e)
        return web.json_response({**extra,
            "guild": {"id": str(g.id), "name": g.name, "icon": g.icon.url if g.icon else None,
                      "members": g.member_count, "channels": len(g.channels), "roles": len(g.roles),
                      "boosts": g.premium_subscription_count, "bot_role_position": g.me.top_role.position},
            "config": cfg, "channels": chans, "roles": roles,
            "emojis": [{"id": str(e.id), "name": e.name, "animated": e.animated, "url": str(e.url)} for e in g.emojis],
            "uptime": int((discord.utils.utcnow() - bot.started_at).total_seconds()),
            "ping": round(bot.latency * 1000),
            "live_keys": {"kick": bool(os.getenv("KICK_CLIENT_ID") and os.getenv("KICK_CLIENT_SECRET")),
                          "youtube": True}})

    @r.post("/api/guild/{gid}/config")
    async def save_config(req):
        s, g = need_guild(req)
        body = await req.json()
        cur = bot.store.get(g.id)
        new = {}
        for k in DEFAULTS:
            if k in PROTECTED_KEYS:
                new[k] = cur[k]
            elif isinstance(body.get(k), dict):
                new[k] = merge(DEFAULTS[k], body[k])
            else:
                new[k] = cur[k]
        new["tickets"]["counter"] = cur["tickets"].get("counter", 0)
        await bot.store.save(g.id, new)
        nick = (new["general"].get("nickname") or "").strip() or None
        if nick != g.me.nick:
            try:
                await g.me.edit(nick=nick)
            except discord.HTTPException:
                pass
        return web.json_response({"ok": True})

    @r.post("/api/guild/{gid}/action/{name}")
    async def action(req):
        s, g = need_guild(req)
        fn = bot.actions.get(req.match_info["name"])
        if not fn:
            raise web.HTTPNotFound()
        try:
            msg = await fn(g, bot.store.get(g.id))
            ok = not msg.lower().startswith(("choose", "add", "the message"))
            return web.json_response({"ok": ok, "message": msg})
        except discord.Forbidden:
            return web.json_response({"ok": False, "message": "Missing permissions in that channel."})
        except discord.HTTPException as e:
            return web.json_response({"ok": False, "message": f"Discord error: {e.text or e}"})

    app.add_routes(r)
    app.router.add_static("/static/", STATIC)
    return app


async def start_web(bot):
    app = make_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    print(f"Dashboard running on port {port}")
