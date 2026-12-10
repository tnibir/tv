#!/usr/bin/env python3
"""Build tv.m3u: a categorized playlist holding only streams that really play.

  python build.py              test from this PC (best: same network as your TV)
  python build.py --remote     test from a server abroad (used by GitHub Actions)
  python build.py --no-check   no testing, best candidate per channel

Python 3.9+, standard library only.
"""
import argparse, collections, concurrent.futures as cf, csv, datetime, io, json, os, re, socket, sys
import time, urllib.error, urllib.parse, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT, REPORT, HOME = (os.path.join(HERE, f) for f in ("tv.m3u", "report.csv", "home_results.json"))
UA = "Mozilla/5.0 (Linux; Android 12; Google TV) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
ZIPS = {
    "iptv": "https://codeload.github.com/iptv-org/iptv/zip/refs/heads/master",
    "db": "https://codeload.github.com/iptv-org/database/zip/refs/heads/master",
}
FREETV = "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8"
# Only the Bangladeshi channels are taken from these.
BD_LISTS = {
    "bdix-iptv": "https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/IPTV-Playlist.m3u",
    "rokon-iptv": "https://raw.githubusercontent.com/time2shine/Rokon-IPTV/main/playlist.m3u",
    "naz-iptv": "https://raw.githubusercontent.com/justjibon/NAZ-IPTV/main/playlist.m3u",
    "bdiptv": "https://raw.githubusercontent.com/Shadmanislam/bdiptv/master/BD%20IPTV.m3u",  # abandoned 2022
}

GROUPS = ["Bangladeshi", "Kolkata Bangla", "Indian", "Indian News", "News", "Cartoon",
          "Documentary", "English Movies", "Sports", "Music", "Islamic"]

# ---- what is allowed in -------------------------------------------------------
# Broadcasters' own CDNs and free ad-supported platforms. English channels must be on one.
OFFICIAL = re.compile(r"""(^|\.)(amagi\.tv|wurl\.com|wurl\.tv|samsungtv\.plus|pluto\.tv|akamaized\.net|
 akamaihd\.net|cloudfront\.net|amazonaws\.com|getaj\.net|brightcove\.com|jwp\.services|ottera\.tv|
 getpublica\.com|sinclairstoryline\.com|roku\.com|tubi\.io|tubi\.video|xumo\.com|rakuten\.tv|sofast\.tv|
 france24\.com|trt\.com\.tr|medya\.trt\.com\.tr|cgtn\.com|nhkworld\.jp|nhk\.or\.jp|bloomberg\.com|
 rt\.com|rttv\.com|redbull\.com|redbull\.tv|nasa\.gov|uplynk\.com|cbsnews\.com|cbsnstream\.cbsnews\.com|
 cbsaavideo\.com|go\.com|foxweather\.com|euronews\.com|arirang\.com|presstv\.ir|presstv\.com|mediacorp\.sg|
 skynews\.com|wns\.live|pbskids\.org|frequency\.stream|transmit\.live|thewosgroup\.com|jmp2\.uk|
 thehlive\.com|skycdp\.com|distro\.tv|jsrdn\.com|edgenextcdn\.net|runn\.tv)$""", re.X)
# Subscription channels: accepted only from a free platform that carries them officially.
FAST = re.compile(r"(^|\.)(amagi\.tv|wurl\.com|samsungtv\.plus|pluto\.tv|rakuten\.tv|runn\.tv|jmp2\.uk)$")
PAY = re.compile(r"""^(star\s|sony\s|colors|zee\s(?!news|24|bihar|business|punjab|rajasthan|madhya|delhi|uttar|salaam)|
 &|jalsha|nick|disney|cartoon\snetwork|cartoonito|boomerang|pogo|hungama|hbo|cinemax|axn|syfy|showtime|starz|
 amc\b|tcm|warner|paramount\snet|usa\snetwork|universal|movies\snow|mnx|mn\+|romedy|history|nat(ional)?\s?geo|
 discovery|animal\splanet|investigation|tlc|bbc\s(earth|four|one|two|three)|cbeebies|cbbc|espn|sky\ssports|
 tnt|bein|willow|ten\s|eurosport|super\ssport|fox\s(movies|sports\s\d)|mtv\b|vh1|comedy\scentral|babytv|
 tooncast|cine(canal|\ssony)|dreamworks|jimjam|teennick|american\sheroes|military\shistory|ifc|adult\sswim)""",
                 re.X | re.I)
BAD_HOST = re.compile(r"(workers\.dev|onrender\.com|neocities\.org|duckdns\.org|dpdns\.org|"
                      r"raw\.githubusercontent\.com|youtube\.com|youtu\.be|twitch\.tv|dailymotion\.com)$")
# Links carrying somebody's login or session.
PERSONAL = re.compile(r"[?&](token|username|password)=|/live/[^/]+/[^/]+/\d+(\.ts|\.m3u8)?$|/get\.php", re.I)
SKIP = re.compile(r"^(south park|abc news live \d|cbs news (?!24)|sky news extra|arirang un|peace tv|pbs kids (?!hawaii)|"
                  r"mcn6|nickelodeon en esp|tortues|cnbc awaaz|m3u world)| radio\b|en francais", re.I)
WORLD_NEWS = re.compile(r"""^(al\sjazeera\senglish|al\sjazeera$|bbc\snews|cnn\b|dw$|france\s24$|trt\sworld|cna\b|
 nhk\sworld|euronews\senglish|euronews$|sky\snews|abc\snews|cbs\snews|nbc\snews|bloomberg|cgtn$|cgtn\sdoc|wion|
 arirang|africanews|africa\snews|reuters|i24news\senglish|press\stv|livenow|newsmax|scripps|cheddar|cnbc|
 yahoo\sfinance|rt\snews|rt\sinternational|tvp\sworld|ukraine|global\snews|usa\stoday|voa|un\sweb|tagesschau24\senglish|gb\snews|talktv|fox\sweather)""", re.X | re.I)
ISLAMIC = re.compile(r"(makkah|mecca|madinah|medina|quran|sunnah|peace\stv|iqra|islam|huda\stv|deen|azan|madani)", re.I)
GEO_LABEL = re.compile(r"geo-?blocked|Ⓖ", re.I)

Cand = collections.namedtuple("Cand", "key name group logo url ua ref res geo partial source")


def get(url, ua=UA, ref=None, timeout=12, limit=None):
    h = {"User-Agent": ua or UA, "Accept": "*/*"}
    if ref:
        h["Referer"] = ref
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.geturl(), r.headers.get("Content-Type", ""), r.read(limit) if limit else r.read()


def host(u):
    return (urllib.parse.urlsplit(u).hostname or "").lower()


def is_ip(h):
    return bool(re.fullmatch(r"[\d.]+", h)) or ":" in h


def parse_m3u(text):
    info, opts = None, {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            info, opts = line, {}
        elif line.startswith("#EXTVLCOPT:") and "=" in line:
            k, v = line[11:].split("=", 1)
            opts[k.lower()] = v
        elif line and line[0] != "#" and info:
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', info))
            name = re.sub(r'^#EXTINF:\s*-?\d+(\s+[\w-]+="[^"]*")*\s*,', "", info).strip()
            yield attrs, name, line, opts.get("http-user-agent"), opts.get("http-referrer")
            info = None


def clean(name):
    return re.sub(r"\s+", " ", re.sub(r"\s*(\([^)]*\d+[pi]\)|\[[^\]]*\]|[ⓈⓉⒼⓎ])", "", name)).strip()


def norm(name):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(hd|sd|fhd|tv|television|bd)\b", "", clean(name).lower()))


def classify(name, country, cats, langs):
    """Pick one group for a channel, or None to leave it out."""
    if SKIP.search(name) or cats & {"shop", "xxx", "legislative"}:
        return None
    if country == "BD":
        return "Islamic" if ISLAMIC.search(name) else "Bangladeshi"
    if "religious" in cats:
        return "Islamic" if ISLAMIC.search(name) and langs & {"ben", "eng", "ara"} else None
    if country == "IN":
        if not langs & {"ben", "hin", "eng"}:
            return None
        if cats & {"kids", "animation"}:
            return "Cartoon"
        if "documentary" in cats:
            return "Documentary"
        if "ben" in langs and len(langs) <= 2:
            return "Kolkata Bangla"
        if "news" in cats or "business" in cats:
            return "News" if WORLD_NEWS.match(name) else "Indian News"
        if "sports" in cats:
            return "Sports"
        return "Indian" if cats & {"movies", "entertainment", "general", "music", "comedy",
                                   "classic", "family", "series", "culture"} else None
    if "ben" in langs and len(langs) <= 2:
        return "Bangladeshi"
    if WORLD_NEWS.match(name) and ("eng" in langs or not langs):
        return "News"
    if langs != {"eng"}:
        return None
    if cats & {"kids", "animation"}:
        return "Cartoon"
    if "documentary" in cats or "science" in cats:
        return "Documentary"
    if "movies" in cats:
        return "English Movies"
    if "sports" in cats:
        return "Sports"
    if "music" in cats:
        return "Music"
    return None


def allowed(name, group, url):
    h = host(url)
    if not url.startswith(("http://", "https://")) or BAD_HOST.search(h) or PERSONAL.search(url) or ".mpd" in url:
        return False
    if PAY.match(name) and not FAST.search(h):
        return False
    if group == "Bangladeshi":
        return True
    if group in ("Kolkata Bangla", "Indian", "Indian News", "Islamic"):
        return not is_ip(h)
    return bool(OFFICIAL.search(h)) or (group in ("Cartoon", "Sports") and h.endswith((".ektv.in", ".pishow.tv")))


def load(zips=None):
    z = {}
    for k, u in ZIPS.items():
        if zips:
            z[k] = zipfile.ZipFile(os.path.join(zips, k + ".zip"))
            continue
        print("fetching", u)
        z[k] = zipfile.ZipFile(io.BytesIO(get(u, timeout=90)[2]))

    def rows(n):
        p = next(x for x in z["db"].namelist() if x.endswith("/data/%s.csv" % n))
        return csv.DictReader(io.StringIO(z["db"].read(p).decode("utf8")))

    chans = {r["id"]: r for r in rows("channels")}
    blocked = {r["channel"] for r in rows("blocklist")}
    langs, feeds, logos = collections.defaultdict(set), {}, {}
    for r in rows("feeds"):
        feeds[r["channel"], r["id"]] = set(filter(None, r["languages"].split(";")))
        langs[r["channel"]] |= feeds[r["channel"], r["id"]]
    for r in rows("logos"):
        if r["format"] != "SVG":
            logos.setdefault(r["channel"], r["url"])
    names, local = {}, {}
    for i, r in chans.items():
        if not r["closed"]:
            for n in [r["name"]] + r["alt_names"].split(";"):
                # Bangladeshi channels win when a name is shared
                local.setdefault((r["country"], norm(n)), i)
                if norm(n) and (r["country"] == "BD" or norm(n) not in names):
                    names[norm(n)] = i
    out, seen = [], set()

    def add(cid, raw, url, ua, ref, source, logo="", feed=""):
        r = chans.get(cid)
        if not r or cid in blocked or r["is_nsfw"] == "TRUE" or r["closed"] or url in seen:
            return
        # iptv-org lists some regional feeds under one id; keep the stream's own name for the PAY test
        name = r["name"]
        g = classify(name, r["country"], set(r["categories"].split(";")), feeds.get((cid, feed)) or langs[cid])
        if not g or not allowed(name, g, url) or not allowed(clean(raw), g, url):
            return
        seen.add(url)
        m = re.search(r"(\d{3,4})[pi]\)", raw)
        out.append(Cand(cid, name, g, logos.get(cid) or logo, url, ua, ref, int(m.group(1)) if m else 0,
                        bool(GEO_LABEL.search(raw)), "not 24/7" in raw.lower(), source))

    for p in z["iptv"].namelist():
        if "/streams/" in p and p.endswith(".m3u"):
            for a, n, u, ua, ref in parse_m3u(z["iptv"].read(p).decode("utf8")):
                cid, _, feed = a.get("tvg-id", "").partition("@")
                add(cid, n, u, ua, ref, "iptv-org", feed=feed)
    for a, n, u, ua, ref in parse_m3u(get(FREETV, timeout=60)[2].decode("utf8")):
        cid = a.get("tvg-id", "").split("@")[0]
        cc = a.get("tvg-country", "").upper().replace("GB", "UK")
        # Unrelated channels share names across countries ("Channel 24"), so match within the country.
        add(cid if cid in chans else local.get((cc, norm(n))), n, u, ua, ref, "free-tv", a.get("tvg-logo", ""))
    for src, link in BD_LISTS.items():
        try:
            text = get(link, timeout=60)[2].decode("utf8", "replace")
        except Exception as e:
            print("skipping", src, e)
            continue
        for a, n, u, ua, ref in parse_m3u(text):
            cid = a.get("tvg-id", "").split("@")[0]
            cid = cid if cid in chans else names.get(norm(n))
            if cid and chans[cid]["country"] == "BD":
                add(cid, n, u, ua, ref, src)
    return out


# ---- stream test --------------------------------------------------------------
def playlist(url, c):
    final, _, body = get(url, c.ua, c.ref, limit=2_000_000)
    text = body.decode("utf8", "replace").lstrip("﻿ \r\n")
    if not text.startswith("#EXTM3U"):
        raise ValueError("not a playlist")
    return final, text


def uris(text):
    return [l.strip() for l in text.splitlines() if l.strip() and l.strip()[0] != "#"]


def test(c):
    """Returns (verdict, detail); verdict is ok, dead or unsure."""
    try:
        base, text = playlist(c.url, c)
        if "#EXT-X-STREAM-INF" in text:
            base, text = playlist(urllib.parse.urljoin(base, uris(text)[0]), c)
        if re.search(r"METHOD=SAMPLE-AES|widevine|playready|edef8ba9", text, re.I):
            return "dead", "DRM"
        if "#EXT-X-ENDLIST" in text:
            return "dead", "recording, not live"
        segs = uris(text)
        if not segs:
            return "dead", "empty playlist"
        _, ctype, data = get(urllib.parse.urljoin(base, segs[-1]), c.ua, c.ref, limit=20000)
        encrypted = "METHOD=AES-128" in text
        if len(data) < 2000 or "html" in ctype.lower() or data.lstrip()[:1] == b"<":
            return "dead", "no video data"
        if not encrypted and not (data[:1] == b"G" or b"G" in data[:376] and data[188:189] == b"G"
                                  or data[4:8] in (b"ftyp", b"styp", b"moof", b"sidx", b"emsg", b"prft")):
            if b"G@" not in data[:4000]:
                return "dead", "not video"
        # A frozen stream still serves its old playlist, so make sure new video keeps arriving.
        m = re.search(r"#EXT-X-TARGETDURATION:\s*(\d+)", text)
        step = min(int(m.group(1)) if m else 6, 12)
        for _ in range(3):
            time.sleep(step + 1)
            if uris(playlist(base, c)[1])[-1] != segs[-1]:
                return "ok", ""
        return "dead", "frozen"
    except urllib.error.HTTPError as e:
        return ("dead" if e.code in (404, 410) else "unsure"), "HTTP %d" % e.code
    except urllib.error.URLError as e:
        return ("dead" if isinstance(e.reason, socket.gaierror) else "unsure"), str(e.reason)[:80]
    except Exception as e:
        return "unsure", (type(e).__name__ + " " + str(e))[:80]


def rank(c):
    return (c.geo, c.partial, c.source == "bdiptv", is_ip(host(c.url)), bool(c.ua or c.ref),
            host(c.url) == "jmp2.uk", not OFFICIAL.search(host(c.url)), -c.res)


def write(picks):
    picks.sort(key=lambda c: (GROUPS.index(c.group), c.name.lower()))
    q = lambda s: (s or "").replace('"', "'")
    lines = ["#EXTM3U"]
    for c in picks:
        lines.append('#EXTINF:-1 tvg-id="%s" tvg-logo="%s" group-title="%s",%s'
                     % (q(c.key), q(c.logo), c.group, c.name.replace(",", " ")))
        if c.ref:
            lines.append("#EXTVLCOPT:http-referrer=" + c.ref)
        if c.ua:
            lines.append("#EXTVLCOPT:http-user-agent=" + c.ua)
        lines.append(c.url)
    with open(OUT, "w", encoding="utf8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    n = collections.Counter(c.group for c in picks)
    for g in GROUPS:
        print("%-16s %d" % (g, n[g]))
    print("%-16s %d" % ("TOTAL", len(picks)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--remote", action="store_true")
    ap.add_argument("--no-check", action="store_true")
    ap.add_argument("--workers", type=int, default=40)
    ap.add_argument("--zips", help="folder with iptv.zip and db.zip, instead of downloading them")
    a = ap.parse_args()
    cands = load(a.zips)
    by = collections.defaultdict(list)
    for c in sorted(cands, key=rank):
        by[c.key].append(c)
    print("%d streams for %d channels" % (len(cands), len(by)))
    if a.no_check:
        write([v[0] for v in by.values() if not v[0].geo and v[0].source != "bdiptv"])
        return

    today = datetime.date.today()
    home = {}
    if a.remote and os.path.exists(HOME):
        saved = json.load(open(HOME, encoding="utf8"))
        if (today - datetime.date.fromisoformat(saved["date"])).days <= 30:
            home = saved["results"]
    # A test from your own network beats one from abroad: skip what failed at home.
    todo = [c for c in cands if home.get(c.url) is not False]
    res = {}
    with cf.ThreadPoolExecutor(a.workers) as ex:
        fut = {ex.submit(test, c): c for c in todo}
        for i, f in enumerate(cf.as_completed(fut), 1):
            res[fut[f].url] = f.result()
            if i % 50 == 0:
                print("tested %d/%d" % (i, len(todo)), flush=True)

    def good(c):
        v = res.get(c.url, ("dead", ""))[0]
        return v == "ok" or (v == "unsure" and home.get(c.url) is True)

    picks = [next(c for c in v if good(c)) for v in by.values() if any(map(good, v))]
    with open(REPORT, "w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["group", "channel", "verdict", "detail", "source", "url"])
        for c in sorted(cands, key=lambda c: (GROUPS.index(c.group), c.name)):
            w.writerow([c.group, c.name, *res.get(c.url, ("skipped", "failed at home")), c.source, c.url])
    if len(picks) < 20:
        sys.exit("Only %d streams worked: looks like a network problem, tv.m3u left as it was." % len(picks))
    if not a.remote:
        json.dump({"date": today.isoformat(), "results": {u: r[0] == "ok" for u, r in res.items()}},
                  open(HOME, "w", encoding="utf8"), indent=0)
    write(picks)


if __name__ == "__main__":
    main()
