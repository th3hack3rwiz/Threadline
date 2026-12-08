"""Deterministic SYNTHETIC dataset for demonstration mode.

Everything here is fictional: the "Halvaran Water Authority", the "Saltmere Desalination Plant",
the city of Saltmere, every account, post, video, comment, metric and fact-check. All URLs use the
reserved `.invalid` TLD so nothing can resolve to a real page, and every record is stored with
is_synthetic = 1 and labelled [SYNTHETIC] in the UI and exports.

Scenario (Oct 2026): the authority pre-announces 48-hour maintenance at the Saltmere plant.
A newly created network of Telegram channels, two YouTube channels and a set of YouTube
commenters push a false "toxic contamination" story, a "foreign cyberattack" story and a
misleading "bills will triple" story. Legitimate outlets republish the official statement
nearly simultaneously (a deliberate false-positive trap for coordination detection).

build_demo() returns the ground truth used by the automated evaluation.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import media
from ..config import settings
from ..store import upsert_account, upsert_item
from .avatars import make_avatar, variant

SEED = 20261014
BASE = "https://demo.invalid"
DEMO_TOPIC = {"keywords": ["Saltmere plant", "Saltmere water", "Halvaran Water Authority"],
              "hashtags": ["SaltmereWater", "WaterCrisis"], "entities": ["Saltmere Desalination Plant"]}
DEMO_START, DEMO_END = "2026-10-12", "2026-10-19"


def T(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ----------------------------------------------------------------------------------------------
# Accounts
# ----------------------------------------------------------------------------------------------
TG_CHANNELS = [
    # key, title, kind, created, followers, role
    ("hwa_official", "Halvaran Water Authority (Official)", "tg_channel", "2019-03-02", 184000, "reference"),
    ("saltmere_daily", "Saltmere Daily News", "tg_channel", "2018-06-11", 96000, "news"),
    ("gulfcoastwire", "Gulf Coast Wire", "tg_channel", "2017-01-20", 143000, "news"),
    ("saltmere_ar", "أخبار سالتمير", "tg_channel", "2020-09-05", 61000, "news"),
    ("halvara_factdesk", "Halvara Fact Desk", "tg_channel", "2021-02-14", 22000, "factcheck"),
    ("saltmere_residents", "Saltmere Residents Group", "tg_group", "2019-11-30", 8400, "community"),
    ("saltmere_sports", "Saltmere Sports & Life", "tg_channel", "2016-04-04", 35000, "noise"),
    # Coordinated network: created within 9 days, shared/near-identical avatars
    ("saltmere_truth", "Saltmere Truth", "tg_channel", "2026-09-03", 4100, "coord"),
    ("citizens_watch_sm", "Citizens Watch SM", "tg_channel", "2026-09-04", 2900, "coord"),
    ("water_alert_now", "Water Alert Now", "tg_channel", "2026-09-04", 3300, "coord"),
    ("coast_insider", "Coast Insider", "tg_channel", "2026-09-06", 5200, "coord"),
    ("the_real_saltmere", "The Real Saltmere", "tg_channel", "2026-09-07", 1800, "coord"),
    ("haqiqat_saltmere", "حقيقة سالتمير", "tg_channel", "2026-09-08", 2600, "coord"),
    ("halvaran_leaks", "Halvaran Leaks", "tg_channel", "2026-09-10", 3900, "coord"),
    ("public_health_watch_sm", "Public Health Watch SM", "tg_channel", "2026-09-11", 2100, "coord"),
]
COORD_TG = [c[0] for c in TG_CHANNELS if c[5] == "coord"]

YT_CHANNELS = [
    ("UC_demo_hwa", "HWA Official", "2019-04-10", 52000, "reference"),
    ("UC_demo_saltmere_daily_tv", "Saltmere Daily TV", "2018-08-01", 77000, "news"),
    ("UC_demo_saltmere_news_ar", "قناة سالتمير الإخبارية", "2020-10-12", 41000, "news"),
    ("UC_demo_gulf_explainers", "Gulf Explainers", "2015-05-17", 310000, "news"),
    ("UC_demo_daily_vlogs", "Daily Vlogs Saltmere", "2021-07-07", 12000, "organic"),
    ("UC_demo_coast_insider_tv", "Coast Insider TV", "2026-09-06", 6400, "coord"),
    ("UC_demo_truth_seeker", "Truth Seeker Halvara", "2026-09-09", 8800, "coord"),
]
COORD_YT = [c[0] for c in YT_CHANNELS if c[4] == "coord"]

COORD_COMMENTERS = [f"UC_demo_cmt_c{i}" for i in range(1, 7)]
COORD_COMMENTER_NAMES = ["Nadia R", "truth_matters_77", "Omar K.", "SaltmereMom", "Real Patriot", "Faisal 2026"]
ORGANIC_COMMENTERS = [f"UC_demo_cmt_o{i:02d}" for i in range(1, 25)]
ORGANIC_NAMES = ["Layla H", "Ahmed Saeed", "Priya N", "John Matthews", "Mariam", "Yousef A", "Sara K", "Ravi T",
                 "Hessa", "Daniel O", "Khalid M", "Aisha B", "Tom W", "Fatima Z", "Ibrahim", "Noor",
                 "Chen L", "Rashid", "Grace P", "Ali Hassan", "Hamdan", "Elena V", "Zayed", "Mona"]
RESIDENTS = [f"user:demo_res_{i:02d}" for i in range(1, 13)]
RESIDENT_NAMES = ["Abu Khalid", "Sana", "Mike R", "Huda", "Arjun", "Latifa", "Bilal", "Rania", "Peter", "Amal",
                  "Salem", "Joanna"]

# ----------------------------------------------------------------------------------------------
# Text banks
# ----------------------------------------------------------------------------------------------
N1_EN_A = ("URGENT: The Saltmere desalination plant was shut down because toxic chemicals contaminated the water "
           "supply. Do NOT drink tap water! #SaltmereWater #WaterCrisis")
N1_EN_B = ("Over 300 people have been hospitalised after drinking tap water in Saltmere. The Authority is hiding the "
           "lab results. Share before they delete this! #SaltmereWater")
N1_EN_C = ("Insiders say the Saltmere plant will remain closed for at least a month because of the contamination. "
           "Stock up on bottled water now. #WaterCrisis")
N1_AR_A = "عاجل: تم إغلاق محطة تحلية سالتمير بسبب تلوث المياه بمواد كيميائية سامة. لا تشربوا مياه الصنبور! #مياه_سالتمير"
N1_AR_B = "أكثر من 300 شخص في المستشفى بعد شرب مياه الصنبور في سالتمير. الهيئة تخفي نتائج المختبر! #مياه_سالتمير"
N3_EN = ("A foreign cyberattack took down the Saltmere plant's control systems and the government is covering it up. "
         "#SaltmereHack #SaltmereWater")
N4_EN = ("Your water bill will TRIPLE next month! They closed the Saltmere plant to justify the price hike. "
         "#WaterPrices #SaltmereWater")
N4_AR = "فاتورة المياه ستتضاعف ثلاث مرات الشهر القادم! أغلقوا محطة سالتمير لتبرير رفع الأسعار. #مياه_سالتمير"

OFFICIAL_N2_1 = ("Notice: Saltmere Desalination Plant will undergo scheduled maintenance of its seawater intake filters "
                 "from 14 to 16 October. Supply will continue from strategic reserves. No interruption to household "
                 "water is expected. - Halvaran Water Authority")
OFFICIAL_N2_2 = ("Clarification: The Saltmere plant is closed for planned 48-hour maintenance. Claims of chemical "
                 "contamination are false. Water quality testing on 14 October met all national drinking water "
                 "standards.")
OFFICIAL_N2_3 = ("Health update: No hospital admissions linked to tap water have been recorded in Saltmere, according "
                 "to the Halvaran Health Directorate.")
OFFICIAL_N2_4 = ("Saltmere plant resumed full operation on 16 October after completing intake filter maintenance. "
                 "Thank you for your patience.")
OFFICIAL_N2_AR = "توضيح: محطة سالتمير مغلقة لأعمال صيانة مجدولة لمدة 48 ساعة. الادعاءات بشأن تلوث كيميائي غير صحيحة."
OFFICIAL_N4 = ("Tariff consultation: we propose an average adjustment of 8% for household water tariffs from January "
               "2027. The excess-use commercial tier above 50 cubic metres would rise from 4 to 12 per cubic metre. "
               "Consultation open until 30 November.")
PRESS_COPY = ("Halvaran Water Authority: Saltmere plant closed for planned 48-hour maintenance; claims of chemical "
              "contamination are false and water quality tests met all national standards.")
PRESS_COPY_AR = "هيئة هالفاران للمياه: محطة سالتمير مغلقة لصيانة مجدولة لمدة 48 ساعة، والادعاءات بشأن تلوث كيميائي غير صحيحة."

RESIDENT_MSGS = [
    ("N1", "Is it true the tap water is poisoned? My neighbour says people are in hospital."),
    ("N1", "Heard the water is contaminated with chemicals, does boiling it help at all?"),
    ("N1", "My cousin works at Saltmere General and says nobody came in sick from the water. Stop spreading panic."),
    ("N2", "The Authority announced the maintenance yesterday, it was planned. Check their official channel."),
    ("N2", "Water pressure is normal in Al Bahar district, no interruption here."),
    ("N5", "Volunteers are handing out bottled water at the Corniche community centre until 8pm."),
    ("N5", "متطوعون يوزعون المياه المعبأة في مركز الكورنيش المجتمعي حتى الساعة الثامنة مساءً."),
    ("N5", "Thank you to everyone checking on elderly neighbours during the plant maintenance."),
    ("N5", "We have 40 spare water bottles at the mosque on 5th street, come and take some."),
    ("N3", "Anyone else think the hacking story makes no sense? The maintenance was announced the day before."),
    ("N4", "Is the water bill really going up three times? That sounds crazy."),
    ("N4", "Read the consultation: households 8% from January, only big commercial users pay the higher tier."),
    ("N0", "Does anyone know if the Corniche road is still closed for the marathon?"),
    ("N0", "Lost cat near Saltmere marina, grey with white paws, please message me."),
    ("N1", "هل صحيح أن مياه الصنبور ملوثة؟ الجميع في الحي قلقون."),
    ("N5", "The community centre still needs volunteers for the evening water distribution shift."),
]

ORGANIC_COMMENTS = {  # every organic comment is distinct: real audiences rarely post identical text
    "N1": ["Is this confirmed by anyone official? I can't find it anywhere.",
           "My family drank the tap water all week and we're completely fine.",
           "Source? This looks like fearmongering to get clicks on the contamination story.",
           "Scary if true about the water, waiting for an official statement before panicking.",
           "The hospital said nobody was admitted from the water, this video is wrong.",
           "Why would they hide lab results for a plant that was closed for maintenance?",
           "Three hundred in hospital and not a single news channel reports it? Doubtful.",
           "I boiled our water just in case, but I haven't seen any real proof of contamination.",
           "My neighbour is a nurse at Saltmere General and says these hospital numbers are made up."],
    "N2": ["Thanks for the clear explanation about the intake filters.",
           "Good to know the shutdown was planned maintenance and not something worse.",
           "Appreciate the quick update from the authority on the plant.",
           "Water has been normal in our area the whole time, no interruption at all.",
           "شكراً على التوضيح بخصوص الصيانة",
           "Helpful to see the actual test results published for residents.",
           "The maintenance notice was posted the day before, people should read it.",
           "Pressure dropped a little in Marina district for an hour, otherwise fine."],
    "N3": ["Zero evidence for any hack in this video, just speculation.",
           "Where is the proof of a cyberattack on the plant's control systems?",
           "Clickbait title, nothing in the video supports the cyberattack idea.",
           "The authority announced the maintenance before any 'hack' story existed.",
           "Every outage becomes a foreign plot on this channel."],
    "N4": ["So it's 8% for households, not triple. Good explainer.",
           "The commercial excess tier part is what matters for big users.",
           "Finally someone read the actual tariff proposal document.",
           "My bill is under 30 cubic metres so the higher tier doesn't apply to me.",
           "Consultation is open until 30 November, everyone should comment there."],
    "N5": ["Great to see people helping each other with water bottles!",
           "Where exactly is the Corniche distribution point?",
           "Proud of our community volunteers this week.",
           "My kids helped carry water for the elderly neighbours, lovely to see."],
    "N0": ["Great festival this year, the boat race was close!", "Nice drone shots of the marina.",
           "Which day was the fishing final?", "The food stalls were the best part."],
}
COORD_COMMENTS = {
    "N1": "The water is poisoned and they are lying to us! Don't drink it. #SaltmereWater",
    "N3": "Foreign hackers did this and the government is covering it up! #SaltmereHack",
    "N4": "Bills tripling is the real story here, wake up people! #WaterPrices",
}

FACTCHECKS = [  # FactCheck-API-shaped, fictional publisher, .invalid URLs
    {"text": "The Saltmere desalination plant was shut down because of toxic chemical contamination of the water supply.",
     "claimant": "Social media posts", "claimDate": "2026-10-14T06:00:00Z",
     "claimReview": [{"publisher": {"name": "Halvara Fact Desk [SYNTHETIC]", "site": "factdesk.demo.invalid"},
                      "url": f"{BASE}/factdesk/saltmere-contamination", "title":
                      "No, Saltmere's water was not contaminated - the plant was closed for scheduled maintenance",
                      "reviewDate": "2026-10-14T15:00:00Z", "textualRating": "False", "languageCode": "en"}]},
    {"text": "Over 300 people were hospitalised after drinking tap water in Saltmere.",
     "claimant": "Telegram channels", "claimDate": "2026-10-14T06:00:00Z",
     "claimReview": [{"publisher": {"name": "Halvara Fact Desk [SYNTHETIC]", "site": "factdesk.demo.invalid"},
                      "url": f"{BASE}/factdesk/saltmere-hospital", "title":
                      "Health directorate: no hospital admissions linked to Saltmere tap water",
                      "reviewDate": "2026-10-14T18:00:00Z", "textualRating": "False", "languageCode": "en"}]},
    {"text": "Water bills in Halvara will triple next month.",
     "claimant": "Social media posts", "claimDate": "2026-10-16T14:00:00Z",
     "claimReview": [{"publisher": {"name": "Halvara Fact Desk [SYNTHETIC]", "site": "factdesk.demo.invalid"},
                      "url": f"{BASE}/factdesk/water-bills-triple", "title":
                      "Misleading: only one commercial excess-use tier would triple; households face a proposed 8% change from January",
                      "reviewDate": "2026-10-17T09:00:00Z", "textualRating": "Misleading", "languageCode": "en"}]},
]


class _Gen:
    def __init__(self, conn, inv_id: int):
        self.conn, self.inv = conn, inv_id
        self.rng = random.Random(SEED)
        self.acc: dict[str, int] = {}
        self.items: dict[str, int] = {}
        self.gt_narr: dict[str, str] = {}      # external_id -> narrative label
        self.msg_counter: dict[str, int] = {}
        self.asset_dir = settings.data_dir / "demo_assets" / "avatars"
        self.asset_dir.mkdir(parents=True, exist_ok=True)

    # ---------- accounts ----------
    def _avatar(self, key: str, png: bytes) -> tuple[str, str | None]:
        (self.asset_dir / f"{key}.png").write_bytes(png)
        return f"/demo-assets/avatars/{key}.png", media.dhash(png)

    def accounts(self) -> None:
        shared = make_avatar(777, "")          # the re-used network avatar
        shared_v = variant(shared)              # re-encoded, slightly brighter copy
        for i, (key, title, kind, created, followers, role) in enumerate(TG_CHANNELS):
            if role == "coord":
                idx = COORD_TG.index(key)
                png = shared if idx in (0, 1, 2, 3) else shared_v if idx in (4, 5, 6) else make_avatar(900 + idx)
            else:
                png = make_avatar(100 + i, title[:3])
            url, h = self._avatar(key, png)
            self.acc[key] = upsert_account(
                self.conn, self.inv, "telegram", f"demo:{key}", kind=kind, handle=key, display_name=title,
                url=f"{BASE}/t/{key}", description=f"[SYNTHETIC] {title}", created_at=f"{created}T00:00:00Z",
                created_at_source="Synthetic (simulates Telegram Channel.date for non-member channels)",
                followers=followers, avatar_url=url, avatar_hash=h, is_reference=1 if role == "reference" else 0,
                metadata={"synthetic_role_hidden_from_analysis": True}, is_synthetic=1)
        for i, (cid, title, created, subs, role) in enumerate(YT_CHANNELS):
            if cid == "UC_demo_coast_insider_tv":
                png = shared                    # same avatar as the Telegram network
            elif cid == "UC_demo_truth_seeker":
                png = shared_v
            else:
                png = make_avatar(300 + i, title[:3])
            url, h = self._avatar(cid, png)
            self.acc[cid] = upsert_account(
                self.conn, self.inv, "youtube", cid, kind="yt_channel", handle="@" + cid[8:], display_name=title,
                url=f"{BASE}/youtube/channel/{cid}", description=f"[SYNTHETIC] {title}",
                created_at=f"{created}T00:00:00Z", created_at_source="Synthetic (simulates channels.list snippet.publishedAt)",
                followers=subs, avatar_url=url, avatar_hash=h, is_reference=1 if role == "reference" else 0,
                metadata={}, is_synthetic=1)
        cm_avatar = make_avatar(555)
        for i, cid in enumerate(COORD_COMMENTERS):
            url, h = self._avatar(cid, cm_avatar if i < 4 else variant(cm_avatar, 0.95))
            self.acc[cid] = upsert_account(
                self.conn, self.inv, "youtube", cid, kind="yt_commenter", display_name=COORD_COMMENTER_NAMES[i],
                url=f"{BASE}/youtube/channel/{cid}", created_at=f"2026-09-{12 + i // 2:02d}T00:00:00Z",
                created_at_source="Synthetic (simulates channels.list snippet.publishedAt)",
                avatar_url=url, avatar_hash=h, is_synthetic=1)
        for i, cid in enumerate(ORGANIC_COMMENTERS):
            url, h = self._avatar(cid, make_avatar(600 + i))
            y = 2010 + (i * 7) % 15
            self.acc[cid] = upsert_account(
                self.conn, self.inv, "youtube", cid, kind="yt_commenter", display_name=ORGANIC_NAMES[i],
                url=f"{BASE}/youtube/channel/{cid}", created_at=f"{y}-{1 + i % 12:02d}-{1 + (i * 3) % 27:02d}T00:00:00Z",
                created_at_source="Synthetic (simulates channels.list snippet.publishedAt)",
                avatar_url=url, avatar_hash=h, is_synthetic=1)
        for i, uid in enumerate(RESIDENTS):
            self.acc[uid] = upsert_account(
                self.conn, self.inv, "telegram", f"demo:{uid}", kind="tg_user", display_name=RESIDENT_NAMES[i],
                handle=None, is_synthetic=1)

    # ---------- posting helpers ----------
    def tg(self, channel: str, when: datetime, text: str, label: str, *, author: str | None = None,
           fwd_from: tuple[str, str] | None = None, views: int | None = None, media_meta: dict | None = None) -> str:
        n = self.msg_counter.get(channel, 1000) + 1
        self.msg_counter[channel] = n
        ext = f"demo:{channel}/{n}"
        fwd, fwd_acc = None, None
        if fwd_from:
            src_channel, src_ext = fwd_from
            src_msg = src_ext.split("/")[-1]
            fwd = {"from_id": f"demo:{src_channel}", "from_name": dict((c[0], c[1]) for c in TG_CHANNELS)[src_channel],
                   "channel_post": int(src_msg), "date": None, "url": f"{BASE}/t/{src_channel}/{src_msg}",
                   "source_external_id": src_ext}
            fwd_acc = self.acc[src_channel]
        followers = dict((c[0], c[4]) for c in TG_CHANNELS)[channel]
        v = views if views is not None else int(followers * self.rng.uniform(0.05, 0.6))
        item_id, _ = upsert_item(
            self.conn, self.inv, "telegram", "tg_message", ext, text=text, published_at=iso(when),
            account_id=self.acc[author] if author else self.acc[channel], container_id=self.acc[channel],
            url=f"{BASE}/t/{channel}/{n}", views=v, forwards=int(v * self.rng.uniform(0.002, 0.03)),
            reply_count=None, likes=int(v * self.rng.uniform(0.005, 0.04)), fwd_from=fwd, fwd_account_id=fwd_acc,
            media=media_meta, raw={"synthetic": True}, is_synthetic=True)
        self.items[ext] = item_id
        self.gt_narr[ext] = label
        return ext

    def yt_video(self, vid: str, channel: str, when: datetime, title: str, desc: str, label: str,
                 views: int) -> str:
        item_id, _ = upsert_item(
            self.conn, self.inv, "youtube", "yt_video", vid, title=title, text=desc, published_at=iso(when),
            account_id=self.acc[channel], container_id=self.acc[channel], url=f"{BASE}/youtube/watch?v={vid}",
            views=views, likes=int(views * self.rng.uniform(0.01, 0.05)), comment_count=None,
            media={"type": "video", "duration": f"PT{self.rng.randint(3, 14)}M{self.rng.randint(0, 59)}S",
                   "thumbnail": None, "analysis_scope": "metadata_only (title, description, statistics, comments; "
                   "no transcript or video content)"},
            raw={"synthetic": True}, is_synthetic=True)
        self.items[vid] = item_id
        self.gt_narr[vid] = label
        return vid

    def yt_comment(self, vid: str, commenter: str, when: datetime, text: str, label: str,
                   parent: str | None = None) -> str:
        n = len([k for k in self.items if k.startswith(f"{vid}.c")]) + 1
        ext = f"{vid}.c{n:03d}"
        video_acc = self.conn.execute("SELECT container_id FROM items WHERE id=?", (self.items[vid],)).fetchone()[0]
        item_id, _ = upsert_item(
            self.conn, self.inv, "youtube", "yt_reply" if parent else "yt_comment", ext, text=text,
            published_at=iso(when), account_id=self.acc[commenter], container_id=video_acc,
            parent_item_id=self.items[parent] if parent else self.items[vid],
            url=f"{BASE}/youtube/watch?v={vid}&lc={ext}", likes=self.rng.randint(0, 40), raw={"synthetic": True},
            is_synthetic=True)
        self.items[ext] = item_id
        self.gt_narr[ext] = label
        return ext

    @staticmethod
    def perturb(rng: random.Random, text: str) -> str:
        """Near-identical copy: emoji prefix, small wording swaps, hashtag order, trailing call to action."""
        t = text
        swaps = [("shut down", "closed"), ("Do NOT", "DO NOT"), ("Share before they delete this!", "Share now!"),
                 ("Stock up on", "Buy"), ("took down", "knocked out"), ("TRIPLE", "triple")]
        for a, b in swaps:
            if a in t and rng.random() < 0.35:
                t = t.replace(a, b)
        prefix = rng.choice(["", "", "⚠️ ", "\U0001f6a8 ", "‼️ "])
        suffix = rng.choice(["", "", " Spread the word.", " RT", ""])
        return prefix + t + suffix

    # ---------- scenario ----------
    def scenario(self) -> dict:
        rng = self.rng
        P = self.perturb
        gt_earliest: dict[str, str] = {}

        # N2: official pre-announcement (the true earliest observed item for the official narrative)
        e = self.tg("hwa_official", T("2026-10-13 18:00"), OFFICIAL_N2_1, "N2")
        gt_earliest["N2"] = e
        self.tg("saltmere_daily", T("2026-10-13 18:40"),
                "Halvaran Water Authority says the Saltmere plant will undergo scheduled intake filter maintenance "
                "from 14 to 16 October, with supply from strategic reserves.", "N2")

        # N1 origin: Saltmere Truth, then a synchronized burst across the network
        origin = self.tg("saltmere_truth", T("2026-10-14 05:12"), N1_EN_A, "N1",
                         media_meta={"type": "photo", "kind": "photo", "analysis_scope": "metadata_only"})
        gt_earliest["N1"] = origin
        burst = T("2026-10-14 05:14")
        for i, ch in enumerate(COORD_TG[1:]):
            when = burst + timedelta(minutes=i * 0.7 + rng.random())
            if ch == "haqiqat_saltmere":
                self.tg(ch, when, N1_AR_A, "N1")
            elif i % 3 == 2:
                self.tg(ch, when, "", "N1", fwd_from=("saltmere_truth", origin))   # pure forward
            else:
                self.tg(ch, when, P(rng, N1_EN_A), "N1")
        # second wave: hospitalisation claim, 07:30
        wave2 = self.tg("public_health_watch_sm", T("2026-10-14 07:30"), N1_EN_B, "N1")
        for i, ch in enumerate([c for c in COORD_TG if c != "public_health_watch_sm"]):
            when = T("2026-10-14 07:31") + timedelta(minutes=i * 0.8 + rng.random())
            if ch == "haqiqat_saltmere":
                self.tg(ch, when, N1_AR_B, "N1")
            elif i % 4 == 1:
                self.tg(ch, when, "", "N1", fwd_from=("public_health_watch_sm", wave2))
            else:
                self.tg(ch, when, P(rng, N1_EN_B), "N1")
        # third wave: "closed for a month", 15 Oct 06:00
        for i, ch in enumerate(COORD_TG):
            self.tg(ch, T("2026-10-15 06:00") + timedelta(minutes=i * 1.1 + rng.random()), P(rng, N1_EN_C), "N1")
        # reciprocal amplification: network channels forward each other's posts over the week
        net_posts = [k for k, v in self.gt_narr.items() if v == "N1" and any(k.startswith(f"demo:{c}/") for c in COORD_TG)]
        for i in range(14):
            src = net_posts[(i * 5) % len(net_posts)]
            src_ch = src.split(":")[1].split("/")[0]
            dst_ch = COORD_TG[(COORD_TG.index(src_ch) + 1 + i % 3) % len(COORD_TG)]
            self.tg(dst_ch, T("2026-10-15 12:00") + timedelta(hours=i * 3, minutes=rng.randint(0, 50)),
                    "", "N1", fwd_from=(src_ch, src))

        # Official clarifications + legitimate outlets copying the press release (false-positive trap)
        self.tg("hwa_official", T("2026-10-14 06:30"), OFFICIAL_N2_2, "N2")
        self.tg("hwa_official", T("2026-10-14 06:31"), OFFICIAL_N2_AR, "N2")
        self.tg("saltmere_daily", T("2026-10-14 06:44"), PRESS_COPY, "N2")
        self.tg("gulfcoastwire", T("2026-10-14 06:46"), PRESS_COPY, "N2")
        self.tg("saltmere_ar", T("2026-10-14 06:52"), PRESS_COPY_AR, "N2")
        self.tg("hwa_official", T("2026-10-14 10:05"), OFFICIAL_N2_3, "N2")
        self.tg("saltmere_daily", T("2026-10-14 10:30"), "Health Directorate: no hospital admissions linked to "
                "Saltmere tap water. Officials urge residents to rely on official channels.", "N2")
        self.tg("gulfcoastwire", T("2026-10-14 11:15"), "Saltmere: authorities deny contamination rumours; "
                "health directorate reports no water-related hospital admissions.", "N2")
        self.tg("hwa_official", T("2026-10-16 12:00"), OFFICIAL_N2_4, "N2")
        self.tg("saltmere_daily", T("2026-10-16 12:20"), "Saltmere desalination plant is back in full operation "
                "after two days of scheduled maintenance, the authority said.", "N2")
        self.tg("saltmere_ar", T("2026-10-16 12:40"), "عودة محطة تحلية سالتمير إلى التشغيل الكامل بعد انتهاء أعمال الصيانة.", "N2")
        # Fact desk debunks (N2 side)
        self.tg("halvara_factdesk", T("2026-10-14 15:00"), "FACT CHECK: Claims that Saltmere's water was contaminated "
                "with toxic chemicals are false. The plant closure was scheduled maintenance announced on 13 October.", "N2")
        self.tg("halvara_factdesk", T("2026-10-17 09:00"), "FACT CHECK: Posts saying water bills will triple next "
                "month are misleading. The proposal is an average 8% household change from January; only a commercial "
                "excess-use tier would triple.", "N4")

        # Residents group: organic, irregular timing, varied wording
        for i, (label, text) in enumerate(RESIDENT_MSGS):
            when = T("2026-10-14 08:00") + timedelta(hours=i * 4.3 + rng.uniform(0, 2))
            self.tg("saltmere_residents", when, text, label, author=RESIDENTS[i % len(RESIDENTS)])
        # Residents forward the N1 origin post (organic spread; confirmed propagation edge)
        self.tg("saltmere_residents", T("2026-10-14 09:10"), "", "N1", author=RESIDENTS[3],
                fwd_from=("saltmere_truth", origin))

        # N1 cross-platform: YouTube video linking the Telegram origin post
        v1 = self.yt_video("DEMOvid0001", "UC_demo_coast_insider_tv", T("2026-10-14 09:30"),
                           "URGENT: Saltmere water contaminated? 300 hospitalised",
                           "Toxic chemicals in Saltmere tap water - over 300 people hospitalised and the authority is "
                           f"hiding the lab results. Original report: {BASE}/t/saltmere_truth/1001 #SaltmereWater", "N1", 48200)
        # network shares the YouTube link back on Telegram (confirmed link edges)
        for i, ch in enumerate(COORD_TG[:5]):
            self.tg(ch, T("2026-10-14 10:05") + timedelta(minutes=i * 1.3 + rng.random()),
                    P(rng, "WATCH before it gets deleted: 300 hospitalised after Saltmere tap water contamination. "
                           f"{BASE}/youtube/watch?v=DEMOvid0001 #SaltmereWater"), "N1")
        v2 = self.yt_video("DEMOvid0002", "UC_demo_coast_insider_tv", T("2026-10-15 05:00"),
                           "They are hiding the Saltmere lab results",
                           "Why won't the Halvaran Water Authority publish the full lab results? The contamination is "
                           "being covered up. #SaltmereWater", "N1", 21900)

        # N2 on YouTube
        v_off1 = self.yt_video("DEMOvid0003", "UC_demo_hwa", T("2026-10-14 08:00"),
                               "Saltmere Plant: Scheduled Intake Filter Maintenance Explained",
                               "The Saltmere plant is closed for planned 48-hour maintenance of its seawater intake "
                               "filters. Water quality testing met all national drinking water standards. Supply "
                               "continues from strategic reserves.", "N2", 30500)
        v_off2 = self.yt_video("DEMOvid0004", "UC_demo_hwa", T("2026-10-15 11:00"), "Water Quality Update - 15 October",
                               "Independent laboratory testing confirms Saltmere tap water meets all national drinking "
                               "water standards. No hospital admissions linked to tap water.", "N2", 18800)
        v_news = self.yt_video("DEMOvid0005", "UC_demo_saltmere_daily_tv", T("2026-10-14 12:00"),
                               "Saltmere desalination plant shutdown: what we know",
                               "The authority says the closure is scheduled maintenance and denies contamination "
                               "claims circulating on Telegram.", "N2", 64000)
        v_ar = self.yt_video("DEMOvid0006", "UC_demo_saltmere_news_ar", T("2026-10-14 14:00"),
                             "محطة سالتمير: صيانة مجدولة وليست تلوثاً",
                             "هيئة هالفاران للمياه تؤكد أن إغلاق محطة سالتمير لأعمال صيانة مجدولة وأن المياه مطابقة للمعايير.",
                             "N2", 27000)
        v_back = self.yt_video("DEMOvid0007", "UC_demo_saltmere_daily_tv", T("2026-10-16 13:00"),
                               "Saltmere plant back in operation", "Full operation resumed on 16 October after "
                               "the scheduled intake filter maintenance.", "N2", 22000)

        # N3: originates on YouTube, then spreads to Telegram
        v3 = self.yt_video("DEMOvid0008", "UC_demo_truth_seeker", T("2026-10-15 07:00"),
                           "EXPOSED: Foreign hackers shut down Saltmere water plant?",
                           "Sources claim a foreign cyberattack disabled the Saltmere plant's control systems. Why is "
                           "nobody talking about this? #SaltmereHack", "N3", 39500)
        gt_earliest["N3"] = v3
        for i, ch in enumerate(COORD_TG):
            self.tg(ch, T("2026-10-15 07:40") + timedelta(minutes=i * 0.9 + rng.random()),
                    P(rng, N3_EN) + f" {BASE}/youtube/watch?v=DEMOvid0008", "N3")
        v3b = self.yt_video("DEMOvid0009", "UC_demo_coast_insider_tv", T("2026-10-15 09:00"),
                            "Cyberattack cover-up at Saltmere?",
                            "A foreign cyberattack took down the plant's control systems and the government is "
                            "covering it up. #SaltmereHack", "N3", 15300)

        # N4: accurate origin from the authority, then misleading reframing by the network
        e4 = self.tg("hwa_official", T("2026-10-16 08:00"), OFFICIAL_N4, "N4")
        gt_earliest["N4"] = e4
        self.tg("gulfcoastwire", T("2026-10-16 09:00"), "Halvaran Water Authority proposes an average 8% household "
                "water tariff adjustment from January; the excess-use commercial tier above 50 cubic metres would rise "
                "more sharply. Public consultation runs until 30 November.", "N4")
        for i, ch in enumerate(COORD_TG):
            self.tg(ch, T("2026-10-16 14:00") + timedelta(minutes=i * 0.8 + rng.random()),
                    N4_AR if ch == "haqiqat_saltmere" else P(rng, N4_EN), "N4")
        for i, ch in enumerate(COORD_TG[::2]):
            self.tg(ch, T("2026-10-17 08:00") + timedelta(minutes=i * 1.5 + rng.random()), P(rng, N4_EN), "N4")
        v4 = self.yt_video("DEMOvid0010", "UC_demo_truth_seeker", T("2026-10-16 15:00"),
                           "Water bills to TRIPLE - the real reason the plant closed",
                           "Your water bill will triple next month. They closed the Saltmere plant to justify the "
                           "price hike. #WaterPrices", "N4", 33100)
        v5 = self.yt_video("DEMOvid0011", "UC_demo_gulf_explainers", T("2026-10-17 10:00"),
                           "Will your water bill really triple? The Halvaran tariff proposal explained",
                           "The proposal is an average 8% household increase from January 2027. Only the commercial "
                           "excess-use tier above 50 cubic metres would triple. We read the consultation document.",
                           "N4", 88000)

        # N5 community + noise
        v6 = self.yt_video("DEMOvid0012", "UC_demo_daily_vlogs", T("2026-10-15 13:00"),
                           "Saltmere Corniche volunteers handing out water",
                           "Volunteers handed out bottled water at the Corniche community centre during the plant "
                           "maintenance. Lovely community spirit.", "N5", 5400)
        self.tg("saltmere_daily", T("2026-10-15 09:00"), "Community groups organise bottled water distribution at the "
                "Corniche community centre during the plant maintenance.", "N5")
        v0 = self.yt_video("DEMOvid0013", "UC_demo_daily_vlogs", T("2026-10-18 17:00"),
                           "Saltmere Fishing Festival highlights", "Drone shots and the final of the Saltmere fishing "
                           "festival. Great weather this year!", "N0", 3100)
        for i, txt in enumerate(["Saltmere FC beat Port Halvar 2-1 in a thrilling derby at the marina stadium.",
                                 "Saltmere Fishing Festival returns this weekend with boat races and food stalls.",
                                 "Weather: sunny and 31C across Saltmere this week, light winds from the north-west.",
                                 "Traffic: the Corniche road reopens after the marathon on Saturday morning."]):
            self.tg("saltmere_sports", T("2026-10-12 10:00") + timedelta(days=i * 1.7), txt, "N0")

        # YouTube comments: organic (spread out) + coordinated commenters (near-identical, minutes apart)
        video_labels = {v1: "N1", v2: "N1", v_off1: "N2", v_off2: "N2", v_news: "N2", v_ar: "N2", v_back: "N2",
                        v3: "N3", v3b: "N3", v4: "N4", v5: "N4", v6: "N5", v0: "N0"}
        published = {r["external_id"]: r["published_at"] for r in self.conn.execute(
            "SELECT external_id, published_at FROM items WHERE investigation_id=? AND item_type='yt_video'", (self.inv,))}
        for vid, label in video_labels.items():
            start = datetime.fromisoformat(published[vid].replace("Z", "+00:00"))
            bank = ORGANIC_COMMENTS[label if label in ORGANIC_COMMENTS else "N0"]
            picks = rng.sample(bank, k=min(len(bank), rng.randint(3, 6)))
            for j, body in enumerate(picks):
                who = ORGANIC_COMMENTERS[(int(vid[-4:]) % 7 + j * 5) % len(ORGANIC_COMMENTERS)]
                c = self.yt_comment(vid, who, start + timedelta(minutes=rng.randint(20, 2800)), body, label)
                if rng.random() < 0.2:
                    self.yt_comment(vid, ORGANIC_COMMENTERS[(j * 11 + 3) % 24],
                                    start + timedelta(minutes=rng.randint(2900, 4000)),
                                    rng.choice(["Agreed.", "Exactly this.", "Good point, thanks."]), label, parent=c)
            # coordinated commenter swarm: on the network's narratives AND on official videos
            if label in ("N1", "N2", "N3", "N4") and vid not in (v_ar, v_back):
                text_label = "N1" if label == "N2" else label
                t0 = start + timedelta(minutes=rng.randint(10, 40))
                for k, who in enumerate(COORD_COMMENTERS):
                    if rng.random() < 0.85:
                        self.yt_comment(vid, who, t0 + timedelta(seconds=rng.randint(30, 300) + k * 40),
                                        P(rng, COORD_COMMENTS[text_label]), text_label)
        self.conn.commit()

        claims_gt = [
            {"claim": "The Saltmere plant was shut down because toxic chemicals contaminated the water supply.",
             "keywords": ["toxic", "chemical", "contaminat"], "expected": "Contradicted"},
            {"claim": "Over 300 people were hospitalised after drinking tap water.",
             "keywords": ["300", "hospital"], "expected": "Contradicted"},
            {"claim": "The plant will remain closed for at least a month.",
             "keywords": ["month", "closed"], "expected": "Contradicted"},
            {"claim": "A foreign cyberattack took down the plant's control systems.",
             "keywords": ["cyberattack", "hack"], "expected": "Insufficient Information"},
            {"claim": "Water bills will triple next month.",
             "keywords": ["triple", "bill"], "expected": "Potentially Misleading"},
            {"claim": "The plant is closed for planned 48-hour maintenance.",
             "keywords": ["maintenance", "48"], "expected": "Supported"},
        ]
        return {
            "dataset": "Saltmere Desalination Plant (fictional) - synthetic demo v1",
            "seed": SEED,
            "narrative_labels": self.gt_narr,
            "narrative_names": {"N0": "Unrelated / noise", "N1": "False toxic-contamination story",
                                "N2": "Official maintenance statements and reporting",
                                "N3": "Unsubstantiated foreign cyberattack story",
                                "N4": "Tariff change / 'bills will triple' framing", "N5": "Community water distribution"},
            "coordinated_accounts": [f"demo:{c}" for c in COORD_TG] + COORD_YT + COORD_COMMENTERS,
            "coordination_groups": {"network": [f"demo:{c}" for c in COORD_TG] + COORD_YT,
                                    "commenter_swarm": COORD_COMMENTERS},
            "must_not_flag": ["demo:saltmere_daily", "demo:gulfcoastwire", "demo:saltmere_ar", "demo:hwa_official",
                              "demo:halvara_factdesk", "UC_demo_hwa", "UC_demo_saltmere_daily_tv"],
            "earliest_observed": gt_earliest,
            "claims": claims_gt,
        }


def build_demo(conn, investigation_id: int) -> dict:
    g = _Gen(conn, investigation_id)
    g.accounts()
    gt = g.scenario()
    conn.commit()
    return gt


def demo_factchecks() -> list[dict]:
    return FACTCHECKS


def asset_dir() -> Path:
    return settings.data_dir / "demo_assets"
