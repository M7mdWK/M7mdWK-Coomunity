"""Automatic adhkar & duas: posts one every N minutes in the chosen channel."""
import io, time, random
import discord
from discord.ext import commands, tasks
from db import DEFAULTS
from utils import text_channel, color, to_int

DEFAULTS.setdefault("azkar", {"enabled": False, "azkar_channel": "", "azkar_interval": "60",
                              "duas_channel": "", "duas_interval": "60"})

# t = text, c = category, n = how many times, q = Quran reference (surah, first ayah, last ayah) for the audio button
AZKAR = [
    {"t": "سُبْحَانَ اللهِ وَبِحَمْدِهِ، سُبْحَانَ اللهِ الْعَظِيمِ", "c": "التسبيح", "n": 100},
    {"t": "سُبْحَانَ اللهِ وَبِحَمْدِهِ، عَدَدَ خَلْقِهِ، وَرِضَا نَفْسِهِ، وَزِنَةَ عَرْشِهِ، وَمِدَادَ كَلِمَاتِهِ", "c": "التسبيح", "n": 3},
    {"t": "سُبْحَانَ اللهِ، وَالْحَمْدُ لِلَّهِ، وَلَا إِلَهَ إِلَّا اللهُ، وَاللهُ أَكْبَرُ", "c": "التسبيح", "n": 33},
    {"t": "لَا إِلَهَ إِلَّا اللهُ وَحْدَهُ لَا شَرِيكَ لَهُ، لَهُ الْمُلْكُ وَلَهُ الْحَمْدُ وَهُوَ عَلَى كُلِّ شَيْءٍ قَدِيرٌ", "c": "التهليل", "n": 10},
    {"t": "أَسْتَغْفِرُ اللهَ الْعَظِيمَ وَأَتُوبُ إِلَيْهِ", "c": "الاستغفار والتوبة", "n": 100},
    {"t": "لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللهِ", "c": "الحوقلة", "n": 10},
    {"t": "اللَّهُمَّ صَلِّ وَسَلِّمْ عَلَى نَبِيِّنَا مُحَمَّدٍ", "c": "الصلاة على النبي ﷺ", "n": 10},
    {"t": "رَضِيتُ بِاللهِ رَبًّا، وَبِالْإِسْلَامِ دِينًا، وَبِمُحَمَّدٍ ﷺ نَبِيًّا", "c": "أذكار الصباح والمساء", "n": 3},
    {"t": "بِسْمِ اللهِ الَّذِي لَا يَضُرُّ مَعَ اسْمِهِ شَيْءٌ فِي الْأَرْضِ وَلَا فِي السَّمَاءِ وَهُوَ السَّمِيعُ الْعَلِيمُ", "c": "أذكار الصباح والمساء", "n": 3},
    {"t": "أَعُوذُ بِكَلِمَاتِ اللهِ التَّامَّاتِ مِنْ شَرِّ مَا خَلَقَ", "c": "أذكار الصباح والمساء", "n": 3},
    {"t": "﴿حَسْبِيَ اللهُ لَا إِلَهَ إِلَّا هُوَ عَلَيْهِ تَوَكَّلْتُ وَهُوَ رَبُّ الْعَرْشِ الْعَظِيمِ﴾", "c": "أذكار الصباح والمساء", "n": 7, "q": (9, 129, 129)},
    {"t": "﴿لَا إِلَهَ إِلَّا أَنْتَ سُبْحَانَكَ إِنِّي كُنْتُ مِنَ الظَّالِمِينَ﴾", "c": "ذكر من القرآن", "n": 1, "q": (21, 87, 87)},
    {"t": "﴿وَاذْكُرْ رَبَّكَ كَثِيرًا وَسَبِّحْ بِالْعَشِيِّ وَالْإِبْكَارِ﴾", "c": "ذكر من القرآن", "n": 1, "q": (3, 41, 41)},
    {"t": "﴿أَلَا بِذِكْرِ اللهِ تَطْمَئِنُّ الْقُلُوبُ﴾", "c": "ذكر من القرآن", "n": 1, "q": (13, 28, 28)},
]

DUAS = [
    {"t": "﴿رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ﴾", "c": "دعاء من القرآن", "q": (2, 201, 201)},
    {"t": "﴿رَبِّ اشْرَحْ لِي صَدْرِي * وَيَسِّرْ لِي أَمْرِي﴾", "c": "دعاء من القرآن", "q": (20, 25, 26)},
    {"t": "﴿رَبَّنَا لَا تُزِغْ قُلُوبَنَا بَعْدَ إِذْ هَدَيْتَنَا وَهَبْ لَنَا مِنْ لَدُنْكَ رَحْمَةً إِنَّكَ أَنْتَ الْوَهَّابُ﴾", "c": "دعاء من القرآن", "q": (3, 8, 8)},
    {"t": "﴿رَبِّ زِدْنِي عِلْمًا﴾", "c": "دعاء من القرآن", "q": (20, 114, 114)},
    {"t": "﴿رَبَّنَا تَقَبَّلْ مِنَّا إِنَّكَ أَنْتَ السَّمِيعُ الْعَلِيمُ﴾", "c": "دعاء من القرآن", "q": (2, 127, 127)},
    {"t": "﴿رَبَّنَا اغْفِرْ لِي وَلِوَالِدَيَّ وَلِلْمُؤْمِنِينَ يَوْمَ يَقُومُ الْحِسَابُ﴾", "c": "دعاء من القرآن", "q": (14, 41, 41)},
    {"t": "﴿رَبِّ ارْحَمْهُمَا كَمَا رَبَّيَانِي صَغِيرًا﴾", "c": "دعاء للوالدين", "q": (17, 24, 24)},
    {"t": "﴿رَبَّنَا هَبْ لَنَا مِنْ أَزْوَاجِنَا وَذُرِّيَّاتِنَا قُرَّةَ أَعْيُنٍ وَاجْعَلْنَا لِلْمُتَّقِينَ إِمَامًا﴾", "c": "دعاء من القرآن", "q": (25, 74, 74)},
    {"t": "﴿رَبِّ اجْعَلْنِي مُقِيمَ الصَّلَاةِ وَمِنْ ذُرِّيَّتِي رَبَّنَا وَتَقَبَّلْ دُعَاءِ﴾", "c": "دعاء من القرآن", "q": (14, 40, 40)},
    {"t": "﴿رَبَّنَا ظَلَمْنَا أَنْفُسَنَا وَإِنْ لَمْ تَغْفِرْ لَنَا وَتَرْحَمْنَا لَنَكُونَنَّ مِنَ الْخَاسِرِينَ﴾", "c": "الاستغفار والتوبة", "q": (7, 23, 23)},
    {"t": "﴿رَبَّنَا آتِنَا مِنْ لَدُنْكَ رَحْمَةً وَهَيِّئْ لَنَا مِنْ أَمْرِنَا رَشَدًا﴾", "c": "دعاء من القرآن", "q": (18, 10, 10)},
    {"t": "﴿رَبِّ إِنِّي لِمَا أَنْزَلْتَ إِلَيَّ مِنْ خَيْرٍ فَقِيرٌ﴾", "c": "دعاء من القرآن", "q": (28, 24, 24)},
    {"t": "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْعَفْوَ وَالْعَافِيَةَ فِي الدُّنْيَا وَالْآخِرَةِ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنَّكَ عَفُوٌّ تُحِبُّ الْعَفْوَ فَاعْفُ عَنِّي", "c": "الاستغفار والتوبة"},
    {"t": "يَا مُقَلِّبَ الْقُلُوبِ ثَبِّتْ قَلْبِي عَلَى دِينِكَ", "c": "أدعية نبوية", "n": 3},
    {"t": "اللَّهُمَّ مُصَرِّفَ الْقُلُوبِ صَرِّفْ قُلُوبَنَا عَلَى طَاعَتِكَ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ أَعِنِّي عَلَى ذِكْرِكَ وَشُكْرِكَ وَحُسْنِ عِبَادَتِكَ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ اهْدِنِي وَسَدِّدْنِي", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْجَنَّةَ وَأَعُوذُ بِكَ مِنَ النَّارِ", "c": "أدعية نبوية", "n": 3},
    {"t": "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْهُدَى وَالتُّقَى وَالْعَفَافَ وَالْغِنَى", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ آتِ نَفْسِي تَقْوَاهَا، وَزَكِّهَا أَنْتَ خَيْرُ مَنْ زَكَّاهَا، أَنْتَ وَلِيُّهَا وَمَوْلَاهَا", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ اغْفِرْ لِي، وَارْحَمْنِي، وَاهْدِنِي، وَعَافِنِي، وَارْزُقْنِي", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنَ الْهَمِّ وَالْحَزَنِ، وَالْعَجْزِ وَالْكَسَلِ، وَالْبُخْلِ وَالْجُبْنِ، وَضَلَعِ الدَّيْنِ وَغَلَبَةِ الرِّجَالِ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنْ زَوَالِ نِعْمَتِكَ، وَتَحَوُّلِ عَافِيَتِكَ، وَفُجَاءَةِ نِقْمَتِكَ، وَجَمِيعِ سَخَطِكَ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ رَحْمَتَكَ أَرْجُو فَلَا تَكِلْنِي إِلَى نَفْسِي طَرْفَةَ عَيْنٍ، وَأَصْلِحْ لِي شَأْنِي كُلَّهُ، لَا إِلَهَ إِلَّا أَنْتَ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ اكْفِنِي بِحَلَالِكَ عَنْ حَرَامِكَ، وَأَغْنِنِي بِفَضْلِكَ عَمَّنْ سِوَاكَ", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنِّي أَسْأَلُكَ عِلْمًا نَافِعًا، وَرِزْقًا طَيِّبًا، وَعَمَلًا مُتَقَبَّلًا", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنِّي أَعُوذُ بِكَ مِنْ عِلْمٍ لَا يَنْفَعُ، وَمِنْ قَلْبٍ لَا يَخْشَعُ، وَمِنْ نَفْسٍ لَا تَشْبَعُ، وَمِنْ دَعْوَةٍ لَا يُسْتَجَابُ لَهَا", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ لَا سَهْلَ إِلَّا مَا جَعَلْتَهُ سَهْلًا، وَأَنْتَ تَجْعَلُ الْحَزْنَ إِذَا شِئْتَ سَهْلًا", "c": "أدعية نبوية"},
    {"t": "اللَّهُمَّ إِنِّي ظَلَمْتُ نَفْسِي ظُلْمًا كَثِيرًا، وَلَا يَغْفِرُ الذُّنُوبَ إِلَّا أَنْتَ، فَاغْفِرْ لِي مَغْفِرَةً مِنْ عِنْدِكَ، وَارْحَمْنِي إِنَّكَ أَنْتَ الْغَفُورُ الرَّحِيمُ", "c": "الاستغفار والتوبة"},
]

TYPES = {"azkar": ("🤍", AZKAR), "duas": ("🤲", DUAS)}
AUDIO = "https://everyayah.com/data/Alafasy_128kbps/{s:03d}{a:03d}.mp3"


class Azkar(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.last = {}       # (guild id, kind) -> time of last post
        self.prev = {}       # (guild id, kind) -> last text (avoid repeating)
        self.audio = {}      # url -> mp3 bytes

    async def cog_load(self):
        self.bot.actions["azkar_test"] = self.send_test
        self.loop.start()

    async def cog_unload(self):
        self.loop.cancel()

    def pick(self, key, items):
        choices = [x for x in items if x["t"] != self.prev.get(key)] or items
        item = random.choice(choices)
        self.prev[key] = item["t"]
        return item

    def build(self, item, icon, cfg, guild):
        text = item["t"]
        big = "## " if len(text) <= 70 else "### "          # bigger, clearer text
        e = discord.Embed(title=f"{icon} {item['c']}", description=big + text, color=color(cfg["general"].get("color")))
        e.add_field(name="عدد التكرار", value=f"**{item.get('n', 1)}**", inline=True)
        e.set_footer(text=guild.name)
        v = discord.ui.View(timeout=None)
        v.add_item(discord.ui.Button(custom_id=f"zk:c:{item.get('n', 1)}", label="انقر لبدء العد", emoji="📿",
                                     style=discord.ButtonStyle.primary))
        if item.get("q"):
            s_, a1, a2 = item["q"]
            v.add_item(discord.ui.Button(custom_id=f"zk:a:{s_}:{a1}:{a2}", label="استمع إلى الآية", emoji="🔊",
                                         style=discord.ButtonStyle.secondary))
        return e, v

    async def post(self, guild, cfg, kind):
        az = cfg["azkar"]
        ch = text_channel(guild, az.get(f"{kind}_channel"))
        if not ch:
            return None
        icon, items = TYPES[kind]
        e, v = self.build(self.pick((guild.id, kind), items), icon, cfg, guild)
        await ch.send(embed=e, view=v)
        return f"#{ch.name}"

    # ---------- buttons ----------
    @staticmethod
    def counter(n, c):
        done = c >= n
        bar_len = 10
        filled = min(bar_len, round(bar_len * c / max(1, n)))
        bar = "🟦" * filled + "⬛" * (bar_len - filled)
        text = (f"# ✅ {c} / {n}\nتقبّل الله منك 🤍" if done else f"# 📿 {c} / {n}") + f"\n{bar}"
        v = discord.ui.View(timeout=None)
        if done:
            v.add_item(discord.ui.Button(custom_id=f"zk:t:{n}:0", label="من جديد", emoji="🔁", style=discord.ButtonStyle.secondary))
        else:
            v.add_item(discord.ui.Button(custom_id=f"zk:t:{n}:{c + 1}", label="سبّح", emoji="➕", style=discord.ButtonStyle.success))
            if c:
                v.add_item(discord.ui.Button(custom_id=f"zk:t:{n}:0", label="صفّر", style=discord.ButtonStyle.secondary))
        return text, v

    async def play(self, i, s_, a1, a2):
        await i.response.defer(ephemeral=True, thinking=True)
        files = []
        for a in range(a1, a2 + 1)[:5]:
            url = AUDIO.format(s=s_, a=a)
            data = self.audio.get(url)
            if data is None:
                try:
                    async with self.bot.http_session.get(url, timeout=20) as r:
                        if r.status == 200:
                            data = await r.read()
                            self.audio[url] = data
                except Exception:
                    data = None
            if data:
                files.append(discord.File(io.BytesIO(data), filename=f"{s_:03d}{a:03d}.mp3"))
        if files:
            await i.followup.send(content=f"🔊 سورة {s_}، الآية {a1}" + (f"-{a2}" if a2 != a1 else ""), files=files, ephemeral=True)
        else:
            v = discord.ui.View()
            v.add_item(discord.ui.Button(label="استمع على quran.com", url=f"https://quran.com/{s_}/{a1}"))
            await i.followup.send("ما قدرت أجيب الصوت هسا، افتحه من هون:", view=v, ephemeral=True)

    @commands.Cog.listener()
    async def on_interaction(self, i: discord.Interaction):
        if i.type != discord.InteractionType.component:
            return
        cid = (i.data or {}).get("custom_id", "")
        if not cid.startswith("zk:"):
            return
        p = cid.split(":")
        try:
            if p[1] == "c":                      # open a personal counter (only you see it)
                text, v = self.counter(max(1, to_int(p[2]) or 1), 0)
                await i.response.send_message(text, view=v, ephemeral=True)
            elif p[1] == "t":                    # +1 / reset
                text, v = self.counter(max(1, to_int(p[2]) or 1), max(0, to_int(p[3]) or 0))
                await i.response.edit_message(content=text, view=v)
            elif p[1] == "a":
                await self.play(i, to_int(p[2]), to_int(p[3]), to_int(p[4]))
        except discord.HTTPException as e:
            print("Azkar button error:", e)

    async def send_test(self, guild, cfg):
        sent = [r for r in [await self.post(guild, cfg, k) for k in TYPES] if r]
        return ("Sent to " + " and ".join(sent)) if sent else "Choose a channel for adhkar or duas first."

    @tasks.loop(minutes=1)
    async def loop(self):
        now = time.monotonic()
        for guild in list(self.bot.guilds):
            cfg = self.bot.store.get(guild.id)
            az = cfg["azkar"]
            for kind in TYPES:
                key = (guild.id, kind)
                if not az.get("enabled") or not az.get(f"{kind}_channel"):
                    self.last.pop(key, None)
                    continue
                every = max(5, to_int(az.get(f"{kind}_interval")) or 60) * 60
                if key not in self.last:          # just turned on / bot restarted: wait one interval
                    self.last[key] = now
                    continue
                if now - self.last[key] >= every:
                    self.last[key] = now
                    try:
                        await self.post(guild, cfg, kind)
                    except discord.HTTPException as e:
                        print(f"Azkar failed in {guild}: {e}")

    @loop.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Azkar(bot))
