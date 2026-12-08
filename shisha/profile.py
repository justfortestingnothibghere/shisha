"""Everything a profile can look like, plus validation of what users save."""
import re
from urllib.parse import urlparse, parse_qs

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
HANDLE = re.compile(r"^[a-z0-9_.]{3,24}$")
RESERVED = {"admin", "api", "static", "auth", "login", "logout", "dashboard", "pricing", "about", "explore",
            "privacy", "terms", "uploads", "healthz", "pay", "partner", "go", "report", "r", "u", "settings",
            "support", "inbox", "news", "studio", "qr", "following", "subscribers", "links", "questions", "guestbook", "top", "status", "app", "alerts", "sent", "blocked", "verification", "famapp", "official", "help", "billing", "favicon.ico", "robots.txt"}

CATEGORIES = ["Creator", "YouTuber", "Instagrammer", "Developer", "Designer", "Musician", "Gamer",
              "Streamer", "Photographer", "Writer", "Student", "Business", "Other"]

# preset: (colour 1, 2, 3, page colour, minimum plan)
PRESETS = {
    "aurora": ("#7c5cff", "#ff4d9d", "#12d6c5", "#0b0a14", "free"),
    "lagoon": ("#00a3ff", "#00e0a4", "#3a5bff", "#04121a", "free"),
    "sunset": ("#ff7a45", "#ff3d77", "#ffc53d", "#170a0e", "free"),
    "mono": ("#8a8f9c", "#4b5060", "#c9ccd6", "#0d0e11", "free"),
    "neon": ("#39ff88", "#00e5ff", "#b04dff", "#030806", "pro"),
    "sakura": ("#ff8fc7", "#b69cff", "#ffd1dc", "#1a0f18", "pro"),
    "ember": ("#ff3b1f", "#ff9500", "#7a1fff", "#0f0504", "pro"),
    "royal": ("#f5c451", "#8e5bff", "#2b6cff", "#0a0818", "partner"),
    "prism": ("#ff5e5e", "#5effc3", "#5e8bff", "#06060c", "partner"),
    "forest": ("#2fbf71", "#a8e063", "#0f766e", "#06130d", "free"),
    "candy": ("#ff6fd8", "#3813c2", "#45d4fb", "#12071c", "free"),
    "midnight": ("#1e3a8a", "#4c1d95", "#0ea5e9", "#020617", "pro"),
    "matrix": ("#00ff41", "#008f11", "#003b00", "#000300", "pro"),
    "gold": ("#ffd700", "#b8860b", "#fff1a8", "#100c02", "partner"),
    "holo": ("#a5f3fc", "#f0abfc", "#fde68a", "#0b0b16", "partner"),
}
FONTS = ["Instrument Sans", "Bricolage Grotesque", "Space Grotesk", "Poppins", "Playfair Display",
         "JetBrains Mono", "Caveat", "Hind"]
CHOICES = {
    "background": ["mesh", "type", "aurora", "grid", "bubbles", "stars", "waves", "gradient", "solid", "image"],
    "name_effect": ["plain", "gradient", "glow", "outline"],
    "ring": ["none", "gradient", "spin", "glow"],
    "hover": ["lift", "tilt", "zoom", "glow"],
    "entrance": ["none", "rise", "fade", "pop"],
    "cursor": ["none", "spotlight", "sparkle"],
    "card": ["liquid", "frosted", "crystal", "holographic"],
    "bio_effect": ["none", "wipe"],
    "motion": ["still", "drift", "pulse"],
    "button": ["glass", "solid", "outline"],
    "avatar_shape": ["circle", "squircle", "square", "hexagon"],
    "layout": ["stack", "grid"],
    "align": ["center", "left"],
    "font": FONTS,
}
NUMBERS = {"blur": (0, 30, 8), "tint": (0, 40, 8), "radius": (0, 40, 20), "width": (360, 760, 520)}
DEFAULT_THEME = {
    "preset": "aurora", "c1": "#7c5cff", "c2": "#ff4d9d", "c3": "#12d6c5", "page": "#0b0a14",
    "text": "#f4f3fa", "accent": "#7c5cff", "background": "mesh", "motion": "drift", "button": "glass",
    "avatar_shape": "circle", "layout": "stack", "align": "center", "font": "Instrument Sans",
    "blur": 8, "tint": 8, "radius": 20, "width": 520, "refraction": True, "bg_image": "",
    "hide_branding": False, "custom_css": "", "show_views": False, "seo_title": "", "seo_desc": "", "share_image": "",
    "bio_effect": "none", "confetti": False, "reactions": True, "name_effect": "plain", "ring": "none", "hover": "lift", "entrance": "rise", "cursor": "none", "card": "liquid",
}
BLOCK_TYPES = ["link", "heading", "text", "image", "youtube", "spotify", "social", "divider", "countdown",
               "project", "gallery", "faq", "quote", "skills", "contact",
               "poll", "schedule", "stats", "timeline", "ticker", "tip", "subscribe", "ask", "guestbook"]
PREMIUM_BLOCKS = {"tip", "subscribe"}
UPI_ID = re.compile(r"[\w.\-]{2,60}@[a-zA-Z]{2,30}")
FAKE_TICKS = re.compile("[\u2713\u2714\u2705\u2611\U0001F5F8]")


def no_ticks(value):
    """The blue badge is given by admins only, so look-alike characters are removed from names."""
    return FAKE_TICKS.sub("", value).strip()
HIGHLIGHTS = ["none", "pulse", "shine", "shake"]
DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
# one-click starting points: (theme changes, [(block type, title, text)])
TEMPLATES = {
    "YouTuber": ({"preset": "sunset"}, [("youtube", "Latest video", ""), ("link", "Subscribe", "New videos every week"),
                 ("countdown", "Next upload", ""), ("social", "", ""), ("contact", "Business enquiries", "")]),
    "Developer": ({"preset": "lagoon", "font": "JetBrains Mono", "background": "grid"},
                  [("heading", "Projects", ""), ("project", "My best project", "What it does and the stack used"),
                   ("skills", "Skills", "Python: 90\nJavaScript: 80\nSQL: 70"), ("link", "GitHub", ""), ("contact", "Hire me", "")]),
    "Instagrammer": ({"preset": "candy", "background": "bubbles"}, [("gallery", "Moments", ""), ("link", "Follow on Instagram", ""),
                     ("link", "Collab with me", ""), ("quote", "Your name", "A line that sounds like you")]),
    "Musician": ({"preset": "aurora", "background": "waves"}, [("spotify", "", ""), ("countdown", "Release day", ""),
                 ("link", "Book a show", ""), ("social", "", "")]),
    "Business": ({"preset": "mono", "background": "gradient", "motion": "still"}, [("text", "", "What you sell, in two lines."),
                 ("link", "WhatsApp us", ""), ("faq", "What are your hours?", "10 am to 8 pm, Monday to Saturday."),
                 ("contact", "Send a message", "")]),
}
SOCIALS = ["instagram", "youtube", "telegram", "github", "x", "linkedin", "discord", "whatsapp",
           "snapchat", "twitch", "facebook", "website", "email"]


def safe_url(value, schemes=("http", "https", "mailto", "tel")):
    value = str(value or "").strip()[:500]
    if not value or any(ord(c) < 33 for c in value):
        return ""
    if "://" not in value and not value.lower().startswith(("mailto:", "tel:")):
        if ":" in value.split("/")[0]:
            return ""
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme.lower() not in schemes:
        return ""
    if parsed.scheme.lower() in ("http", "https") and ("." not in parsed.netloc or "@" in parsed.netloc):
        return ""
    return value


UPLOADED = re.compile(r"/uploads/[a-f0-9]{32}\.webp")


def image_url(value):
    """An image uploaded here, or an https address."""
    value = str(value or "").strip()
    return value if UPLOADED.fullmatch(value) else safe_url(value, ("https",))


def youtube_id(url):
    p = urlparse(url)
    host = p.netloc.lower().removeprefix("www.").removeprefix("m.")
    vid = ""
    if host == "youtu.be":
        vid = p.path.strip("/")
    elif host == "youtube.com":
        vid = parse_qs(p.query).get("v", [""])[0] or p.path.rstrip("/").split("/")[-1]
    return vid if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else ""


def spotify_path(url):
    p = urlparse(url)
    m = re.fullmatch(r"/(?:intl-[a-z]+/)?(track|album|playlist|artist|episode|show)/([A-Za-z0-9]+)/?", p.path)
    return f"{m[1]}/{m[2]}" if p.netloc.lower() == "open.spotify.com" and m else ""


def clean_css(css):
    """Decorative CSS only: no markup, no remote loading, no full-page overlays."""
    css = str(css or "")[:4000]
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    if re.search(r"(?<![-\w])content\s*:", css, re.I):
        return ""  # generated text could draw a fake verification badge
    if re.search(r"[<\\]|@import|url\s*\(|image-set|expression|javascript:|position\s*:\s*(fixed|sticky)", css, re.I):
        return ""
    return css


def clean_theme(data, plan):
    rank = {"free": 0, "pro": 1, "partner": 2}
    data = data if isinstance(data, dict) else {}
    t = dict(DEFAULT_THEME)
    preset = data.get("preset")
    if preset in PRESETS and rank[plan] >= rank[PRESETS[preset][4]]:
        t["preset"] = preset
    for key in ("c1", "c2", "c3", "page", "text", "accent"):
        if HEX.match(str(data.get(key, ""))):
            t[key] = data[key]
    for key, allowed in CHOICES.items():
        if data.get(key) in allowed:
            t[key] = data[key]
    for key, (low, high, default) in NUMBERS.items():
        try:
            t[key] = max(low, min(high, int(data.get(key, default))))
        except (TypeError, ValueError):
            pass
    t["refraction"] = bool(data.get("refraction", True))
    t["show_views"] = bool(data.get("show_views"))
    t["reactions"] = bool(data.get("reactions", True))
    t["confetti"] = bool(data.get("confetti")) and plan != "free"
    if plan == "free":
        t["bio_effect"] = "none"
    if plan == "free" and t["cursor"] == "sparkle":
        t["cursor"] = "none"
    if plan != "partner" and t["card"] == "holographic":
        t["card"] = "liquid"
    image = str(data.get("bg_image", ""))
    if re.fullmatch(r"/uploads/[a-f0-9]{32}\.webp", image):
        t["bg_image"] = image
    else:
        url = safe_url(image, ("https",))
        t["bg_image"] = url if url and not re.search(r"[\"'()\\<>]", url) else ""
    if plan != "free":
        t["hide_branding"] = bool(data.get("hide_branding"))
        t["custom_css"] = clean_css(data.get("custom_css"))
        t["seo_title"] = str(data.get("seo_title", ""))[:60]
        t["seo_desc"] = str(data.get("seo_desc", ""))[:160]
        t["share_image"] = image_url(data.get("share_image"))
    elif t["background"] == "image":
        t["background"] = "mesh"
    return t


def clean_blocks(items, limit, plan="free"):
    out, seen = [], set()
    for raw in (items if isinstance(items, list) else [])[:limit]:
        if not isinstance(raw, dict) or raw.get("type") not in BLOCK_TYPES:
            continue
        kind = raw["type"]
        bid = str(raw.get("id", ""))
        if not re.fullmatch(r"[a-z0-9]{4,16}", bid) or bid in seen:
            bid = f"b{len(out):03d}{len(seen):02d}"
        seen.add(bid)
        b = {"id": bid, "type": kind, "title": str(raw.get("title", ""))[:100],
             "text": str(raw.get("text", ""))[:1000], "url": "", "on": bool(raw.get("on", True))}
        url = str(raw.get("url", ""))
        if kind == "social":
            b["icon"] = raw.get("icon") if raw.get("icon") in SOCIALS else "website"
            if b["icon"] == "email" and "@" in url and not url.startswith("mailto:"):
                url = "mailto:" + url
        b["emoji"] = str(raw.get("emoji", ""))[:8]
        b["highlight"] = raw.get("highlight") if raw.get("highlight") in HIGHLIGHTS else "none"
        b["image"] = image_url(raw.get("image", ""))
        for key in ("start", "end"):  # scheduling is a paid feature
            value = str(raw.get(key, ""))
            b[key] = value if plan != "free" and DATETIME.fullmatch(value) else ""
        if kind == "gallery":
            b["text"] = "\n".join(u for u in map(image_url, b["text"].split()) if u)
        if kind in PREMIUM_BLOCKS and plan == "free":
            continue
        if kind == "tip":
            b["url"] = url.strip() if UPI_ID.fullmatch(url.strip()) else ""
        elif kind == "countdown":
            b["url"] = url if DATETIME.fullmatch(url) else ""
        elif kind == "image":
            b["url"] = image_url(url)
        else:
            b["url"] = safe_url(url)
        out.append(b)
    return out
