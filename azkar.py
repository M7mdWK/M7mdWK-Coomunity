"""Automatic adhkar & duas: posts one every N minutes in the chosen channel."""
import time, random
import discord
from discord.ext import commands, tasks
from db import DEFAULTS
from utils import text_channel, color, to_int

DEFAULTS.setdefault("azkar", {"enabled": False, "channel": "", "interval": "60"})

AZKAR = [
    "سُبْحَانَ اللهِ وَبِحَمْدِهِ، سُبْحَانَ اللهِ الْعَظِيمِ",
    "لَا إِلَهَ إِلَّا اللهُ وَحْدَهُ لَا شَرِيكَ لَهُ، لَهُ الْمُلْكُ وَلَهُ الْحَمْدُ وَهُوَ عَلَى كُلِّ شَيْءٍ قَدِيرٌ",
    "سُبْحَانَ اللهِ، وَالْحَمْدُ لِلَّهِ، وَلَا إِلَهَ إِلَّا اللهُ، وَاللهُ أَكْبَرُ",
    "أَسْتَغْفِرُ اللهَ الْعَظِيمَ وَأَتُوبُ إِلَيْهِ",
    "لَا حَوْلَ وَلَا قُوَّةَ إِلَّا بِاللهِ",
    "اللَّهُمَّ صَلِّ وَسَلِّمْ عَلَى نَبِيِّنَا مُحَمَّدٍ",
    "﴿رَبَّنَا آتِنَا فِي الدُّنْيَا حَسَنَةً وَفِي الْآخِرَةِ حَسَنَةً وَقِنَا عَذَابَ النَّارِ﴾",
    "﴿رَبِّ اشْرَحْ لِي صَدْرِي * وَيَسِّرْ لِي أَمْرِي﴾",
    "﴿لَا إِلَهَ إِلَّا أَنْتَ سُبْحَانَكَ إِنِّي كُنْتُ مِنَ الظَّالِمِينَ﴾",
    "﴿حَسْبِيَ اللهُ لَا إِلَهَ إِلَّا هُوَ عَلَيْهِ تَوَكَّلْتُ وَهُوَ رَبُّ الْعَرْشِ الْعَظِيمِ﴾",
    "﴿رَبَّنَا لَا تُزِغْ قُلُوبَنَا بَعْدَ إِذْ هَدَيْتَنَا وَهَبْ لَنَا مِنْ لَدُنْكَ رَحْمَةً إِنَّكَ أَنْتَ الْوَهَّابُ﴾",
    "﴿رَبِّ زِدْنِي عِلْمًا﴾",
    "﴿رَبَّنَا تَقَبَّلْ مِنَّا إِنَّكَ أَنْتَ السَّمِيعُ الْعَلِيمُ﴾",
    "﴿رَبَّنَا اغْفِرْ لِي وَلِوَالِدَيَّ وَلِلْمُؤْمِنِينَ يَوْمَ يَقُومُ الْحِسَابُ﴾",
    "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْعَفْوَ وَالْعَافِيَةَ فِي الدُّنْيَا وَالْآخِرَةِ",
    "اللَّهُمَّ إِنَّكَ عَفُوٌّ تُحِبُّ الْعَفْوَ فَاعْفُ عَنِّي",
    "يَا مُقَلِّبَ الْقُلُوبِ ثَبِّتْ قَلْبِي عَلَى دِينِكَ",
    "اللَّهُمَّ أَعِنِّي عَلَى ذِكْرِكَ وَشُكْرِكَ وَحُسْنِ عِبَادَتِكَ",
    "رَضِيتُ بِاللهِ رَبًّا، وَبِالْإِسْلَامِ دِينًا، وَبِمُحَمَّدٍ ﷺ نَبِيًّا",
    "سُبْحَانَ اللهِ وَبِحَمْدِهِ، عَدَدَ خَلْقِهِ، وَرِضَا نَفْسِهِ، وَزِنَةَ عَرْشِهِ، وَمِدَادَ كَلِمَاتِهِ",
    "اللَّهُمَّ اهْدِنِي وَسَدِّدْنِي",
    "اللَّهُمَّ إِنِّي أَسْأَلُكَ الْجَنَّةَ وَأَعُوذُ بِكَ مِنَ النَّارِ",
    "بِسْمِ اللهِ الَّذِي لَا يَضُرُّ مَعَ اسْمِهِ شَيْءٌ فِي الْأَرْضِ وَلَا فِي السَّمَاءِ وَهُوَ السَّمِيعُ الْعَلِيمُ",
    "أَعُوذُ بِكَلِمَاتِ اللهِ التَّامَّاتِ مِنْ شَرِّ مَا خَلَقَ",
    "﴿وَاذْكُرْ رَبَّكَ كَثِيرًا وَسَبِّحْ بِالْعَشِيِّ وَالْإِبْكَارِ﴾",
    "﴿أَلَا بِذِكْرِ اللهِ تَطْمَئِنُّ الْقُلُوبُ﴾",
]


class Azkar(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.last = {}       # guild id -> time of last post
        self.prev = {}       # guild id -> last index (avoid repeating)

    async def cog_load(self):
        self.bot.actions["azkar_test"] = self.send_test
        self.loop.start()

    async def cog_unload(self):
        self.loop.cancel()

    def pick(self, gid):
        choices = [n for n in range(len(AZKAR)) if n != self.prev.get(gid)]
        n = random.choice(choices)
        self.prev[gid] = n
        return AZKAR[n]

    async def post(self, guild, cfg):
        az = cfg["azkar"]
        ch = text_channel(guild, az.get("channel"))
        if not ch:
            return "Choose a channel first."
        e = discord.Embed(description=f"**{self.pick(guild.id)}**", color=color(cfg["general"].get("color")))
        e.set_author(name="🤍 ذكر")
        e.set_footer(text=guild.name)
        await ch.send(embed=e)
        return f"Sent to #{ch.name}"

    async def send_test(self, guild, cfg):
        return await self.post(guild, cfg)

    @tasks.loop(minutes=1)
    async def loop(self):
        now = time.monotonic()
        for guild in list(self.bot.guilds):
            cfg = self.bot.store.get(guild.id)
            az = cfg["azkar"]
            if not az.get("enabled") or not az.get("channel"):
                self.last.pop(guild.id, None)
                continue
            every = max(5, to_int(az.get("interval")) or 60) * 60
            if guild.id not in self.last:          # just turned on / bot restarted: wait one interval
                self.last[guild.id] = now
                continue
            if now - self.last[guild.id] >= every:
                self.last[guild.id] = now
                try:
                    await self.post(guild, cfg)
                except discord.HTTPException as e:
                    print(f"Azkar failed in {guild}: {e}")

    @loop.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Azkar(bot))

