#!/usr/bin/env python3
"""Build tv.m3u: a categorized playlist holding only streams that really play.

  python build.py              test from this PC
  python build.py --remote     (kept for compatibility; behavior identical now)

Python 3.9+, standard library only.
"""
import argparse, collections, concurrent.futures as cf, csv, datetime, io, json, os, re, socket, sys
import time, urllib.error, urllib.parse, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT, REPORT, HOME = (os.path.join(HERE, f) for f in ("tv.m3u", "report.csv", "home_results.json"))
UA = "Mozilla/5.0 (Linux; Android 12; Google TV) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
ZIPS = {
    "iptv": "https://codeload.github.com/iptv-org/iptv/zip/refs/heads/master",
    "db":   "https://codeload.github.com/iptv-org/database/zip/refs/heads/master",
}
FREETV = "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8"
BD_LISTS = {
    "bdix-iptv": "https://raw.githubusercontent.com/saeidrahmanbd/BDIX-IPTV/main/IPTV-Playlist.m3u",
    "rokon-iptv": "https://raw.githubusercontent.com/time2shine/Rokon-IPTV/main/playlist.m3u",
    "naz-iptv": "https://raw.githubusercontent.com/justjibon/NAZ-IPTV/main/playlist.m3u",
    "bdiptv": "https://raw.githubusercontent.com/Shadmanislam/bdiptv/master/BD%20IPTV.m3u",
}

GROUPS = ["Bangladeshi", "Kolkata Bangla", "Indian", "Indian News", "News", "Cartoon",
          "Documentary", "English Movies", "Sports", "Music", "Islamic"]

Cand = collections.namedtuple("Cand", "key name group logo url ua ref res source")


def get(url, ua=UA, ref=None, timeout=12, limit=None):
    h = {"User-Agent": ua or UA, "Accept": "*/*"}
    if ref:
        h["Referer"] = ref
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.geturl(), r.headers.get("Content-Type", ""), r.read(limit) if limit else r.read()


def host(u):
    return (urllib.parse.urlsplit(u).hostname or "").lower()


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


# --- minimal classifier: ONLY picks a group for the M3U, never rejects ---
def classify(name, country, cats, langs):
    if country == "BD":
        return "Islamic" if re.search(r"(makkah|mecca|madinah|medina|quran|sunnah|islam|azan)", name, re.I) else "Bangladeshi"
    if country == "IN":
        if cats & {"kids", "animation"}:
            return "Cartoon"
        if "documentary" in cats:
            return "Documentary"
        if "ben" in langs:
            return "Kolkata Bangla"
        if cats & {"news", "business"}:
            return "Indian News"
        if "sports" in cats:
            return "Sports"
        return "Indian"
    if "ben" in langs:
        return "Bangladeshi"
    if cats & {"news", "business"}:
        return "News"
    if cats & {"kids", "animation"}:
        return "Cartoon"
    if cats & {"documentary", "science"}:
        return "Documentary"
    if "movies" in cats:
        return "English Movies"
    if "sports" in cats:
        return "Sports"
    if "music" in cats:
        return "Music"
    if "religious" in cats:
        return "Islamic"
    return "News"  # fallback bucket so nothing is dropped for lack of a group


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
    langs, feeds, logos = collections.defaultdict(set), {}, {}
    for r in rows("feeds"):
        feeds[r["channel"], r["id"]] = set(filter(None, r["languages"].split(";")))
        langs[r["channel"]] |= feeds[r["channel"], r["id"]]
    for r in rows("logos"):
        if r["format"] != "SVG":
            logos.setdefault(r["channel"], r["url"])
    names, local = {}, {}
    for i, r in chans.items():
        for n in [r["name"]] + r["alt_names"].split(";"):
            local.setdefault((r["country"], norm(n)), i)
            if norm(n) and (r["country"] == "BD" or norm(n) not in names):
                names[norm(n)] = i
    out = []

    def add(cid, raw, url, ua, ref, source, logo="", feed=""):
        r = chans.get(cid)
        if not r:
            return
        name = r["name"]
        g = classify(name, r["country"], set(r["categories"].split(";")), feeds.get((cid, feed)) or langs[cid])
        m = re.search(r"(\d{3,4})[pi]\)", raw)
        out.append(Cand(cid, name, g, logos.get(cid) or logo, url, ua, ref,
                        int(m.group(1)) if m else 0, source))

    for p in z["iptv"].namelist():
        if "/streams/" in p and p.endswith(".m3u"):
            for a, n, u, ua, ref in parse_m3u(z["iptv"].read(p).decode("utf8")):
                cid, _, feed = a.get("tvg-id", "").partition("@")
                add(cid, n, u, ua, ref, "iptv-org", feed=feed)
    for a, n, u, ua, ref in parse_m3u(get(FREETV, timeout=60)[2].decode("utf8")):
        cid = a.get("tvg-id", "").split("@")[0]
        cc = a.get("tvg-country", "").upper().replace("GB", "UK")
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


# ---- stream test (THE ONLY FILTER) ----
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
    ap.add_argument("--remote", action="store_true", help="ignored; kept for compatibility")
    ap.add_argument("--workers", type=int, default=40)
    ap.add_argument("--zips", help="folder with iptv.zip and db.zip, instead of downloading them")
    a = ap.parse_args()

    cands = load(a.zips)
    print("%d candidate streams" % len(cands))

    res = {}
    with cf.ThreadPoolExecutor(a.workers) as ex:
        fut = {ex.submit(test, c): c for c in cands}
        for i, f in enumerate(cf.as_completed(fut), 1):
            res[fut[f].url] = f.result()
            if i % 50 == 0:
                print("tested %d/%d" % (i, len(cands)), flush=True)

    # THE ONLY FILTER: keep streams whose verdict is "ok".
    # (Loosen to `v in ("ok","unsure")` if you want to keep unverifiable ones too.)
    active = [c for c in cands if res.get(c.url, ("dead", ""))[0] == "ok"]

    with open(REPORT, "w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["group", "channel", "verdict", "detail", "source", "url"])
        for c in sorted(cands, key=lambda c: (GROUPS.index(c.group), c.name)):
            w.writerow([c.group, c.name, *res.get(c.url, ("skipped", "")), c.source, c.url])

    if len(active) < 20:
        print("WARNING: only %d streams played — writing anyway." % len(active))

    write(active)


if __name__ == "__main__":
    main()