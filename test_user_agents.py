import collections
import concurrent.futures
import re
import urllib.error
import urllib.parse
import urllib.request

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
INCLUDE_KEYWORDS = ["nba", "ufc", "boxing", "wwe", "aew", "tna"]
MAX_STREAMS_TO_TEST = 20
TIMEOUT_SECONDS = 8
WORKERS = 8

# Set to None to test all User-Agent x Header combos on every stream (slower, more thorough),
# or set to a small int (e.g., 4) to test top UAs across all header combos first.
MAX_UAS_PER_STREAM = None

USER_AGENTS = [
    ("IPTVSmartersPro", "IPTVSmartersPro"),
    ("VLC", "VLC/3.0.20 LibVLC/3.0.20"),
    ("TiviMate", "TiviMate/4.7.0"),
    ("ExoPlayer", "ExoPlayerLib/2.19.1 (Linux; Android 13)"),
    ("FFmpeg", "Lavf/60.16.100"),
    ("GSE", "GSE/7.6"),
    ("ChromeWin", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    ("EdgeWin", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"),
    ("SafariMac", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15"),
    ("ChromeAndroid", "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"),
    ("SafariIOS", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"),
    ("WebOS_TV", "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 WebAppManager"),
    Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36',
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.8154.109 Mobile Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.4402.55',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:145.0) Gecko/20100101 Firefox/145.0',
    'Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0',
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/160.0.8195.43 Mobile/15E148 Safari/604.1',
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7 Mobile/15E148 Safari/604.1',
    'VLC/3.0.21 LibVLC/3.0.21',
    'Lavf/61.1.100',
    'ExoPlayerLib/2.19.1 (Linux; Android 14) ExoPlayerLib/2.19.1',
    'curl/8.10.1',
    'Mozilla/5.0 (compatible; LivePlaylist/1.0)',
]

# Static fallback Referer/Origin profiles (tuple: label, referer_or_None, origin_or_None)
HEADER_PROFILES: list[tuple[str, str | None, str | None]] = [
    ("none", None, None),
    ("self-origin", "{scheme}://{host}/", "{scheme}://{host}"),
    ("self-ref-only", "{scheme}://{host}/", None),
    ("ppv-worker", "https://ppv.atone77721.workers.dev/", "https://ppv.atone77721.workers.dev"),
    ("sportswebcast", "https://sportswebcast.com/", "https://sportswebcast.com"),
    ("google-ref", "https://www.google.com/", None),
]

TVG_NAME_RE = re.compile(r"""tvg-name=(["'])(.*?)\1""", re.IGNORECASE)


def fetch_filtered_streams(url: str) -> list[tuple[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        text = resp.read().decode("utf-8", errors="replace")

    items: list[tuple[str, str]] = []
    current_name = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            m = TVG_NAME_RE.search(line)
            if m:
                current_name = m.group(2)
            elif "," in line:
                current_name = line.split(",", 1)[1].strip()
            else:
                current_name = line
        elif not line.startswith("#"):
            hay = f"{current_name} {line}".lower()
            if not INCLUDE_KEYWORDS or any(k in hay for k in INCLUDE_KEYWORDS):
                items.append((current_name or "stream", line))
            current_name = ""
    return items[:MAX_STREAMS_TO_TEST]


def build_stream_header_profiles(stream_url: str) -> list[tuple[str, str | None, str | None]]:
    parsed = urllib.parse.urlparse(stream_url)
    scheme = parsed.scheme or "https"
    host = parsed.netloc
    seen: set[tuple[str | None, str | None]] = set()
    profiles: list[tuple[str, str | None, str | None]] = []

    for label, ref_tpl, orig_tpl in HEADER_PROFILES:
        if not host and ("{host}" in (ref_tpl or "") or "{host}" in (orig_tpl or "")):
            continue
        ref = ref_tpl.format(scheme=scheme, host=host) if ref_tpl else None
        orig = orig_tpl.format(scheme=scheme, host=host) if orig_tpl else None
        key = (ref, orig)
        if key in seen:
            continue
        seen.add(key)
        profiles.append((label, ref, orig))

    return profiles


def probe_one(
    ua_name: str,
    ua_value: str,
    profile_label: str,
    referer: str | None,
    origin: str | None,
    url: str,
) -> tuple[str, str, str, str]:
    headers = {"User-Agent": ua_value, "Accept": "*/*", "Range": "bytes=0-16383"}
    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            final_url = resp.geturl() or url
            body = resp.read(65536).decode("utf-8", errors="ignore")

            lowered = body.lstrip().lower()
            if "html" in ctype and (lowered.startswith("<!doctype html") or lowered.startswith("<html")):
                return ua_name, profile_label, "HTML_BLOCK", f"{status}"

            if "#EXTM3U" in body or "mpegurl" in ctype or final_url.lower().endswith(".m3u8"):
                uris = [l.strip() for l in body.splitlines() if l.strip() and not l.strip().startswith("#")]
                if not uris:
                    return ua_name, profile_label, "EMPTY_M3U8", f"{status}"
                seg_url = urllib.parse.urljoin(final_url, uris[0])
                seg_headers = {"User-Agent": ua_value, "Range": "bytes=0-4095"}
                if referer:
                    seg_headers["Referer"] = referer
                if origin:
                    seg_headers["Origin"] = origin
                seg_req = urllib.request.Request(seg_url, headers=seg_headers)
                with urllib.request.urlopen(seg_req, timeout=TIMEOUT_SECONDS) as seg_resp:
                    seg_status = getattr(seg_resp, "status", None) or seg_resp.getcode()
                    if seg_status and seg_status < 400:
                        return ua_name, profile_label, "OK_HLS", f"{status}->{seg_status}"
                    return ua_name, profile_label, "SEG_FAIL", f"{status}->{seg_status}"

            if status and status < 400:
                return ua_name, profile_label, "OK_DIRECT", f"{status}"
            return ua_name, profile_label, "HTTP_ERR", f"{status}"
    except urllib.error.HTTPError as exc:
        if exc.code == 416:
            return ua_name, profile_label, "OK_RANGE", "416"
        return ua_name, profile_label, "HTTP_ERR", f"{exc.code}"
    except Exception as exc:
        return ua_name, profile_label, "NET_ERR", type(exc).__name__


def main() -> None:
    streams = fetch_filtered_streams(SOURCE_URL)
    ua_pool = USER_AGENTS[:MAX_UAS_PER_STREAM] if MAX_UAS_PER_STREAM else USER_AGENTS

    ua_wins = collections.Counter()
    ua_totals = collections.Counter()
    profile_wins = collections.Counter()
    profile_totals = collections.Counter()
    combo_wins = collections.Counter()
    reasons = collections.Counter()
    per_stream_ok: dict[str, list[str]] = collections.defaultdict(list)

    futures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for name, url in streams:
            profiles = build_stream_header_profiles(url)
            stream_key = f"{name} | {url[:60]}"
            for ua_name, ua_val in ua_pool:
                for p_label, ref, orig in profiles:
                    fut = pool.submit(probe_one, ua_name, ua_val, p_label, ref, orig, url)
                    futures.append((stream_key, fut))

        print(f"Running {len(futures)} header/UA probes across {len(streams)} streams...\n")

        for stream_key, fut in futures:
            ua_name, p_label, state, detail = fut.result()
            ua_totals[ua_name] += 1
            profile_totals[p_label] += 1
            if state.startswith("OK_"):
                ua_wins[ua_name] += 1
                profile_wins[p_label] += 1
                combo_wins[f"{ua_name} + {p_label}"] += 1
                per_stream_ok[stream_key].append(f"{ua_name}/{p_label}")
            else:
                reasons[f"{ua_name}/{p_label}:{state}({detail})"] += 1

    print("=== User-Agent Leaderboard ===")
    for ua_name, _ in ua_pool:
        print(f"{ua_name:14s}: {ua_wins[ua_name]:3d}/{ua_totals[ua_name]:3d} playable")

    print("\n=== Referer/Origin Profile Leaderboard ===")
    for p_label, count in profile_wins.most_common():
        print(f"{p_label:16s}: {count:3d}/{profile_totals[p_label]:3d} playable")

    print("\n=== Top Winning (UA + Referer/Origin) Combos ===")
    for combo, count in combo_wins.most_common(12):
        print(f"  {count:3d}x {combo}")

    print("\n=== Top Failure Reasons ===")
    for k, v in reasons.most_common(12):
        print(f"  {v:3d}x {k}")

    print("\n=== Sample Stream Results ===")
    for key in list(per_stream_ok.keys())[:8] or [f"{n} | {u[:60]}" for n, u in streams[:8]]:
        ok_list = per_stream_ok.get(key, [])
        sample_ok = ", ".join(ok_list[:4]) + ("..." if len(ok_list) > 4 else "")
        print(f"{key} -> OK: {sample_ok or 'NONE'}")


if __name__ == "__main__":
    main()
