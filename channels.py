"""Builds web/channels.json: the same channels and sections as the TV app, keeping only the secure ones an iPhone can play right now."""
import json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "channels.json")
LISTS = [("sports", "categories/sports"), ("spa", "languages/spa"), ("eng", "languages/eng")]
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1"
WORDS = {
    "football": r"football|soccer|futbol|fútbol|futebol|fifa|uefa|goal|gol",
    "motor": r"motor\w*|racing|racer|speed\w*|nascar|rally|f1|moto\w*|auto",
    "combat": r"fight\w*|box|boxing|boxeo|knockout|mma|ufc|wrestling|combat\w*|glory|pfl|bellator|kick\w*",
    "outdoor": r"outdoor\w*|surf\w*|ski|snow|extreme|fishing|hunt\w*|red bull|sail\w*|adventure",
}
KNOWN = ("amagi.tv jmp2.uk wurl.tv wurl.com frequency.stream stingray.com roku.com cbsnews.com bloomberg.com "
         "otteravision.com mdstrm.com rtve.es tubi.io sofast.tv pbs.org").split()
NOT_MEXICAN = "iptvperu onnethn omxx aynascope onlymex ddns alwaysdata".split()
CHRISTIAN = ["Dove Channel", "CBN Family", "3ABN Kids", "Positiv TV", "ABN Bible Movies Channel", "Christian Youth Channel CYC",
             "Harmony Gospel Music TV", "3ABN Praise Him Music Network", "TBN UK", "Daystar TV", "theDove TV", "CBN Espanol", "Daystar TV Espanol"]
HOME = ["HGTV", "This Old House", "Homes Under Hammer", "Tiny House Nation", "Home.Made.Nation", "NBC LX Home", "The Design Network"]
GROUPS = [(("Kids", "Animation"), "kids"), (("News", "Weather", "Business"), "news"), (("Movies",), "movies"), (("Music",), "music"),
          (("Documentary", "Travel", "Cooking", "Lifestyle", "Outdoor", "Auto", "Science"), "discover"),
          (("Series", "Comedy", "Entertainment", "Classic", "Family", "Culture"), "shows")]
TAGS = re.compile(r"\s*(\((\d+[pi])\)|\[([^]]+)])")


def sections(src, name, title, group, country, url):
    if src == "sports":
        out = ["sports"] + [k for k, w in WORDS.items() if re.search(rf"(?<!\w)({w})(?!\w)", name, re.I)]
        return out + (["mexico"] if name.lower() == "bein sports xtra en espanol" else [])
    host = urllib.parse.urlsplit(url).hostname or ""
    if "Geo-blocked" in title or re.fullmatch(r"[\d.]+", host):
        return []
    out = []
    if name in CHRISTIAN and country in ("us", "uk"):
        out.append("christian")
    if name in HOME and country in ("us", "nz"):
        out.append("home")
    if country == "mx" and not any(x in host for x in NOT_MEXICAN):
        out.append("mexico")
    if country in ("us", "uk", "ca", "es", "mx") and any(host == k or host.endswith("." + k) for k in KNOWN) \
            and not any(g in group for g in ("Religious", "Shop", "Legislative")):
        out += next(([s] for gs, s in GROUPS if any(g in group for g in gs)), [])
    return out


def read():
    found = {}
    for src, path in LISTS:
        text = fetch(f"https://iptv-org.github.io/iptv/{path}.m3u", 30)[1].decode("utf8", "ignore")
        info = None
        for line in map(str.strip, text.splitlines()):
            if line.startswith("#EXTINF"):
                info = line
            elif line and line[0] != "#" and info:
                at = dict(re.findall(r'([\w-]+)="([^"]*)"', info))
                title = info[info.rfind('",') + 1:].split(",", 1)[-1].strip()
                name = TAGS.sub("", title).strip() or title
                secs = sections(src, name, title, at.get("group-title", ""), at.get("tvg-id", "").split("@")[0].rsplit(".", 1)[-1], line)
                if secs and ".m3u8" in line and line.startswith("https:"):  # phones refuse unsecured video on a secure site
                    if line in found:
                        found[line]["s"] = list(dict.fromkeys(found[line]["s"] + secs))
                    else:
                        q = re.search(r"\((\d+[pi])\)", title)
                        found[line] = {"n": name, "u": line, "l": at.get("tvg-logo", ""), "q": q[1] if q else "", "s": secs}
                info = None
    return list(found.values())


def fetch(url, timeout, limit=4_000_000, piece=False):
    h = {"User-Agent": UA, **({"Range": "bytes=0-1023"} if piece else {})}
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.geturl(), r.read(limit)


def after(text, tag):
    lines = iter(map(str.strip, text.splitlines()))
    for x in lines:
        if x.startswith(tag):
            return next(y for y in lines if y and y[0] != "#")
    raise ValueError(tag)


def live(c):
    """Follows the channel down to a real piece of video."""
    for timeout in (5, 9):
        try:
            base, t = fetch(c["u"], timeout)
            t = t.decode("utf8", "ignore")
            if "#EXT-X-STREAM-INF" in t:
                base, t = fetch(urllib.parse.urljoin(base, after(t, "#EXT-X-STREAM-INF")), timeout)
                t = t.decode("utf8", "ignore")
            return bool(fetch(urllib.parse.urljoin(base, after(t, "#EXTINF")), timeout, 1024, True)[1])
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404, 410, 451):
                return False
        except Exception:
            pass
    return False


def build():
    t = time.time()
    all_ = read()
    with ThreadPoolExecutor(40) as pool:
        good = [c for c, ok in zip(all_, pool.map(live, all_)) if ok]
    print(f"{len(good)} of {len(all_)} channels live, {time.time() - t:.0f} s", flush=True)
    if len(good) < len(all_) / 10:  # our own connection dropped, not the channels: keep the last list
        return
    good.sort(key=lambda c: CHRISTIAN.index(c["n"]) if c["n"] in CHRISTIAN else HOME.index(c["n"]) if c["n"] in HOME else 99)
    with open(OUT + ".new", "w", encoding="utf8") as f:
        json.dump({"at": int(time.time()), "channels": good}, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(OUT + ".new", OUT)


if __name__ == "__main__":
    build()
