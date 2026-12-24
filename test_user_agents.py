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
FUTURE_WAIT_SECONDS = TIMEOUT_SECONDS * 3 + 5

# Set to None to test all User-Agent x Header combos on every stream (slower, more thorough),
# or set to a small int (e.g., 4) to test top UAs across all header combos first.
MAX_UAS_PER_STREAM = None

RAW_USER_AGENTS: list[tuple[str, str]] = [
    ("IPTVSmartersPro", "IPTVSmartersPro"),
    ("VLC", "VLC/3.0.20 LibVLC/3.0.20"),
    ("VLC_3021", "VLC/3.0.21 LibVLC/3.0.21"),
    ("TiviMate", "TiviMate/4.7.0"),
    ("ExoPlayer", "ExoPlayerLib/2.19.1 (Linux; Android 13)"),
    ("ExoPlayer_A14", "ExoPlayerLib/2.19.1 (Linux; Android 14) ExoPlayerLib/2.19.1"),
    ("FFmpeg", "Lavf/60.16.100"),
    ("FFmpeg_61", "Lavf/61.1.100"),
    ("GSE", "GSE/7.6"),
    ("curl", "curl/8.10.1"),
    ("LivePlaylist", "Mozilla/5.0 (compatible; LivePlaylist/1.0)"),
    (
        "Googlebot",
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    ),
    (
        "Bingbot",
        "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
    ),
    (
        "ChromeWin",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    ),
    (
        "ChromeWin_159",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
    ),
    (
        "EdgeWin",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
    ),
    (
        "EdgeWin_159",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.4402.55",
    ),
    (
        "SafariMac",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    ),
    (
        "ChromeMac_159",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
    ),
    (
        "FirefoxMac_145",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:145.0) Gecko/20100101 Firefox/145.0",
    ),
    (
        "ChromeLinux_159",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
    ),
    (
        "FirefoxLinux_145",
        "Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0",
    ),
    (
        "ChromeAndroid",
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    ),
    (
        "ChromeAndroid_159",
        "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.8154.109 Mobile Safari/537.36",
    ),
    (
        "SafariIOS",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
    ),
    (
        "CriOS_160",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/160.0.8195.43 Mobile/15E148 Safari/604.1",
    ),
    (
        "SafariIOS_18_7",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7 Mobile/15E148 Safari/604.1",
    ),
    (
        "WebOS_TV",
        "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 WebAppManager",
    ),
]


def deduplicate_user_agents(
    agents: list[tuple[str, str]],
) -> list[tuple[str, str]]:
    seen_values: set[str] = set()
    unique: list[tuple[str, str]] = []
    for label, ua in agents:
        if ua in seen_values:
            continue
        seen_values.add(ua)
        unique.append((label, ua))
    return unique


USER_AGENTS: list[tuple[str, str]] = deduplicate_user_agents(RAW_USER_AGENTS)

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


def _extract_uris(m3u8_body: str) -> list[str]:
    return [
        line.strip()
        for line in m3u8_body.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _fetch_variant_playlist(
    variant_url: str,
    ua_value: str,
    referer: str | None,
    origin: str | None,
) -> tuple[bool, str, str]:
    headers = {"User-Agent": ua_value, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin

    req = urllib.request.Request(variant_url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            final_url = resp.geturl() or variant_url
            body = resp.read(65536).decode("utf-8", errors="ignore")
            if status is not None and status >= 400:
                return False, "", f"var={status}"
            uris = _extract_uris(body)
            if not uris:
                return False, "", f"var={status}:empty"
            return True, urllib.parse.urljoin(final_url, uris[0]), f"var={status}"
    except urllib.error.HTTPError as exc:
        return False, "", f"var={exc.code}"
    except Exception as exc:
        return False, "", f"var={type(exc).__name__}"


def _probe_segment(
    seg_url: str,
    ua_value: str,
    referer: str | None,
    origin: str | None,
) -> tuple[bool, str]:
    base_headers = {"User-Agent": ua_value, "Accept": "*/*"}
    if referer:
        base_headers["Referer"] = referer
    if origin:
        base_headers["Origin"] = origin

    last_detail = "err"
    for use_range in (True, False):
        headers = dict(base_headers)
        if use_range:
            headers["Range"] = "bytes=0-4095"
        req = urllib.request.Request(seg_url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as seg_resp:
                seg_status = getattr(seg_resp, "status", None) or seg_resp.getcode()
                if seg_status is not None and seg_status < 400:
                    return True, f"seg={seg_status}"
                last_detail = f"seg={seg_status}"
        except urllib.error.HTTPError as exc:
            if exc.code == 416:
                return True, "seg=416"
            last_detail = f"seg={exc.code}"
            if exc.code in (400, 403, 405, 416) and use_range:
                continue
            return False, last_detail
        except Exception as exc:
            last_detail = f"seg={type(exc).__name__}"
            if use_range:
                continue
            return False, last_detail
    return False, last_detail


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
                uris = _extract_uris(body)
                if not uris:
                    return ua_name, profile_label, "EMPTY_M3U8", f"{status}"

                candidate_url = urllib.parse.urljoin(final_url, uris[0])
                var_detail = ""
                if "#EXT-X-STREAM-INF" in body or candidate_url.lower().split("?", 1)[0].endswith(".m3u8"):
                    ok_var, seg_url, var_detail = _fetch_variant_playlist(
                        candidate_url, ua_value, referer, origin
                    )
                    if not ok_var:
                        return ua_name, profile_label, "VAR_FAIL", f"{status}->{var_detail}"
                else:
                    seg_url = candidate_url

                ok, seg_detail = _probe_segment(seg_url, ua_value, referer, origin)
                prefix = f"{status}->{var_detail}->" if var_detail else f"{status}->"
                if ok:
                    return ua_name, profile_label, "OK_HLS", f"{prefix}{seg_detail}"
                return ua_name, profile_label, "SEG_FAIL", f"{prefix}{seg_detail}"

            if status is not None and status < 400:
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
    per_stream_ok: dict[tuple[str, str], list[str]] = collections.defaultdict(list)

    future_to_meta: dict[concurrent.futures.Future, tuple[tuple[str, str], str, str]] = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS)
    timed_out = False
    try:
        for name, url in streams:
            profiles = build_stream_header_profiles(url)
            stream_key = (name, url)
            for ua_name, ua_val in ua_pool:
                for p_label, ref, orig in profiles:
                    fut = pool.submit(probe_one, ua_name, ua_val, p_label, ref, orig, url)
                    future_to_meta[fut] = (stream_key, ua_name, p_label)

        print(f"Running {len(future_to_meta)} header/UA probes across {len(streams)} streams...\n")

        completed: set[concurrent.futures.Future] = set()
        try:
            for fut in concurrent.futures.as_completed(future_to_meta, timeout=FUTURE_WAIT_SECONDS):
                completed.add(fut)
                stream_key, fallback_ua, fallback_label = future_to_meta[fut]
                try:
                    ua_name, p_label, state, detail = fut.result()
                except Exception as exc:
                    ua_name, p_label, state, detail = fallback_ua, fallback_label, "FUT_ERR", type(exc).__name__

                ua_totals[ua_name] += 1
                profile_totals[p_label] += 1
                if state.startswith("OK_"):
                    ua_wins[ua_name] += 1
                    profile_wins[p_label] += 1
                    combo_wins[f"{ua_name} + {p_label}"] += 1
                    per_stream_ok[stream_key].append(f"{ua_name}/{p_label}")
                else:
                    reasons[f"{ua_name}/{p_label}:{state}({detail})"] += 1
        except TimeoutError:
            timed_out = True
            pending = len(future_to_meta) - len(completed)
            print(f"Warning: timed out waiting on {pending} hung probes after {FUTURE_WAIT_SECONDS}s.")
            for fut, (stream_key, ua_name, p_label) in future_to_meta.items():
                if fut not in completed:
                    ua_totals[ua_name] += 1
                    profile_totals[p_label] += 1
                    reasons[f"{ua_name}/{p_label}:TIMEOUT(guard)"] += 1
    finally:
        pool.shutdown(wait=not timed_out, cancel_futures=True)

    print("=== User-Agent Leaderboard ===")
    for ua_name, _ in ua_pool:
        print(f"{ua_name:16s}: {ua_wins[ua_name]:3d}/{ua_totals[ua_name]:3d} playable")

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
    sample_keys = list(per_stream_ok.keys())[:8] or streams[:8]
    for key in sample_keys:
        name, url = key
        ok_list = per_stream_ok.get(key, [])
        sample_ok = ", ".join(ok_list[:4]) + ("..." if len(ok_list) > 4 else "")
        print(f"{name} | {url[:60]} -> OK: {sample_ok or 'NONE'}")


if __name__ == "__main__":
    main()
