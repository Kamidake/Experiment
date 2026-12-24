import concurrent.futures
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.dom import minidom

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8").resolve()
EPG_FILE = Path("epg.xml").resolve()

USER_AGENT = "ExoPlayerLib/2.19.1 (Linux; Android 14) ExoPlayerLib/2.19.1"
# Set to a non-empty string to override USER_AGENT when fetching SOURCE_URL
FETCH_USER_AGENT: str | None = None

# Set True to filter + probe + print stats without writing output.m3u8 or epg.xml
DRY_RUN = False
LOG_FAILED_PROBES = True
LOG_WINNING_PROBES = True

# Customize your filters (case-insensitive).
# Leave INCLUDE_KEYWORDS empty to keep everything not excluded.
INCLUDE_KEYWORDS: list[str] = ["nba", "ufc", "boxing", "wwe", "aew", "tna"]
EXCLUDE_KEYWORDS: list[str] = []  # e.g., ["NFL", "NHL", "MLB"]

# Starting number for sequential tvg-id values on kept entries (formatted as live-<n>)
TVG_ID_START = 1

# Set True to also strip dates/times from the display name after the comma in #EXTINF
STRIP_DISPLAY_NAME_SCHEDULE = True

# Stream liveness / playability check settings
CHECK_STREAMS = True
STREAM_TIMEOUT_SECONDS = 8
STREAM_CHECK_WORKERS = 8
MAX_PLAYLIST_BYTES = 2 * 1024 * 1024  # 2 MB cap when inspecting nested M3U8 manifests

# Set True to inject #EXTVLCOPT lines from the winning probe (or fallback USER_AGENT)
INJECT_VLC_UA_OPT = True
INJECT_VLC_REFERER_OPT = True
VLC_USER_AGENT: str | None = None  # None -> use winning probe UA (or USER_AGENT if unchecked)

USER_AGENT_CANDIDATES: list[str] = [
    USER_AGENT,
    # IPTV & media engines
    "IPTVSmartersPro",
    "VLC/3.0.21 LibVLC/3.0.21",
    "TiviMate/4.7.0",
    "ExoPlayerLib/2.19.1 (Linux; Android 14)",
    "Lavf/61.1.100",
    "GSE/7.6",
    "curl/8.10.1",
    # Desktop browsers
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:145.0) Gecko/20100101 Firefox/145.0",
    # Mobile & TV clients
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/160.0.8195.43 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Web0S; Linux/SmartTV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 WebAppManager",
]

# Static Referer/Origin profiles (tuple: referer_or_None, origin_or_None)
HEADER_PROFILES: list[tuple[str | None, str | None]] = [
    (None, None),
    ("{scheme}://{host}/", "{scheme}://{host}"),
    ("{scheme}://{host}/", None),
    ("https://ppv.atone77721.workers.dev/", "https://ppv.atone77721.workers.dev"),
    ("https://sportswebcast.com/", "https://sportswebcast.com"),
    ("https://www.google.com/", None),
]

# Rolling placeholder EPG window (hours per programme block)
EPG_BLOCK_HOURS = 3
EPG_BLOCKS_PER_CHANNEL = 8

GROUP_TITLE_ATTR_RE = re.compile(r"""\s*group-title=(["']).*?\1""", re.IGNORECASE)
TVG_ID_RE = re.compile(r"""tvg-id=(["']).*?\1""", re.IGNORECASE)
TVG_LOGO_RE = re.compile(r"""tvg-logo=(["'])(.*?)\1""", re.IGNORECASE)
TVG_NAME_RE = re.compile(r"""tvg-name=(["'])(.*?)\1""", re.IGNORECASE)
EXTINF_PREFIX_RE = re.compile(r"^(#EXTINF:[^,\s]*)")
CHANNEL_NAME_RE = re.compile(r",(.*)$")
XML_INVALID_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
VLC_UA_OPT_RE = re.compile(r"^#EXTVLCOPT:http-user-agent=", re.IGNORECASE)
VLC_REF_OPT_RE = re.compile(r"^#EXTVLCOPT:http-referrer=", re.IGNORECASE)

SCHEDULE_STRIP_PATTERNS = [
    re.compile(
        r"\s*[\(\[][^)\]]*(?:\d{1,2}[:/.-]\d{1,2}|[A-Za-z]{3,9}\s+\d{1,2})[^)\]]*[\)\]]"
    ),
    re.compile(
        r"\s*[@|/-]?\s*\b\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?)?"
        r"(?:\s*(?:AM|PM|UTC|GMT|PHT|PST|EST))?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\s*[@|/-]?\s*\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\s*[@|/-]?\s*\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+"
        r"\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{2,4})?"
        r"(?:\s*[@T\s-]?\s*\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|UTC|GMT|PHT|PST|EST)?)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\s*[@|/-]?\s*\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|UTC|GMT|PHT|PST|EST)\b",
        re.IGNORECASE,
    ),
]


def fetch_text(url: str, timeout: int = 30, user_agent: str | None = None) -> str:
    effective_ua = (user_agent or "").strip() or USER_AGENT
    req = urllib.request.Request(
        url,
        headers={"User-Agent": effective_ua},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to fetch {url}: {exc}") from exc


def _resolve_manifest_url(base_url: str, uri: str) -> str:
    uri = uri.strip()
    if uri.lower().startswith(("http://", "https://")):
        return uri
    return urllib.parse.urljoin(base_url, uri)


def build_stream_header_profiles(stream_url: str) -> list[tuple[str | None, str | None]]:
    parsed = urllib.parse.urlparse(stream_url)
    scheme = parsed.scheme or "https"
    host = parsed.netloc
    seen: set[tuple[str | None, str | None]] = set()
    profiles: list[tuple[str | None, str | None]] = []

    for ref_tpl, orig_tpl in HEADER_PROFILES:
        if not host and ("{host}" in (ref_tpl or "") or "{host}" in (orig_tpl or "")):
            continue
        ref = ref_tpl.format(scheme=scheme, host=host) if ref_tpl else None
        orig = orig_tpl.format(scheme=scheme, host=host) if orig_tpl else None
        key = (ref, orig)
        if key not in seen:
            seen.add(key)
            profiles.append((ref, orig))

    return profiles


def _probe_segment(
    seg_url: str, ua: str, referer: str | None, origin: str | None, timeout: int
) -> tuple[bool, str]:
    headers = {"User-Agent": ua, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin

    last_reason = "unknown error"
    for use_range in (True, False):
        req_headers = dict(headers)
        if use_range:
            req_headers["Range"] = "bytes=0-4095"
        req = urllib.request.Request(seg_url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", None) or resp.getcode()
                if status is not None and status < 400:
                    return True, "ok"
                last_reason = f"segment HTTP {status}"
        except urllib.error.HTTPError as exc:
            if exc.code == 416:
                return True, "ok (416 range)"
            last_reason = f"segment HTTP {exc.code}"
            if exc.code in (400, 403, 405, 416) and use_range:
                continue
            return False, last_reason
        except Exception as exc:
            last_reason = f"segment error: {exc.__class__.__name__}"
            if use_range:
                continue
            return False, last_reason
    return False, last_reason


def _dedupe_user_agents(user_agents: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for ua in user_agents:
        cleaned = (ua or "").strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return ordered


def probe_stream_headers(
    url: str,
    user_agents: list[str] = USER_AGENT_CANDIDATES,
    timeout: int = STREAM_TIMEOUT_SECONDS,
) -> tuple[tuple[str, str | None, str | None] | None, str]:
    """Returns ((ua, referer, origin), reason) where match is None on failure."""
    if not url.lower().startswith(("http://", "https://")):
        return None, "non-http(s) scheme"

    candidates = _dedupe_user_agents(user_agents)
    header_profiles = build_stream_header_profiles(url)
    last_reason = "no profile matched"

    for referer, origin in header_profiles:
        for ua in candidates:
            headers = {
                "User-Agent": ua,
                "Accept": "*/*",
                "Range": "bytes=0-16383",
            }
            if referer:
                headers["Referer"] = referer
            if origin:
                headers["Origin"] = origin

            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", None) or resp.getcode()
                    if status is None or status >= 400:
                        last_reason = f"HTTP {status}"
                        continue

                    content_type = (resp.headers.get("Content-Type") or "").lower()
                    final_url = resp.geturl() or url
                    sample = resp.read(MAX_PLAYLIST_BYTES)
                    text_preview = sample.decode("utf-8", errors="ignore")

                    lowered = text_preview.lstrip().lower()
                    if "html" in content_type and (
                        lowered.startswith("<!doctype html") or lowered.startswith("<html")
                    ):
                        last_reason = "HTML error page"
                        continue

                    if (
                        "#EXTM3U" in text_preview
                        or "mpegurl" in content_type
                        or final_url.lower().endswith(".m3u8")
                    ):
                        seg_uris = [
                            line.strip()
                            for line in text_preview.splitlines()
                            if line.strip() and not line.strip().startswith("#")
                        ]
                        if not seg_uris:
                            last_reason = "empty M3U8 manifest"
                            continue
                        seg_url = _resolve_manifest_url(final_url, seg_uris[0])
                        ok, seg_reason = _probe_segment(seg_url, ua, referer, origin, timeout)
                        if not ok:
                            last_reason = seg_reason
                            continue

                    return (ua, referer, origin), "ok"
            except urllib.error.HTTPError as exc:
                if exc.code == 416:
                    return (ua, referer, origin), "ok (416 range)"
                last_reason = f"HTTP {exc.code}"
                continue
            except Exception as exc:
                last_reason = f"{exc.__class__.__name__}"
                continue

    return None, last_reason


def parse_entries(m3u_text: str):
    lines = [line.strip() for line in m3u_text.splitlines() if line.strip()]
    header = "#EXTM3U"
    entries = []
    current_meta: list[str] = []

    for line in lines:
        if line.startswith("#EXTM3U"):
            header = line
        elif line.startswith("#EXTINF"):
            current_meta = [line]
        elif line.startswith("#"):
            if current_meta:
                current_meta.append(line)
        else:
            if current_meta:
                entries.append((current_meta, line))
                current_meta = []

    return header, entries


def matches_filters(extinf_line: str, extra_lines: list[str], stream_url: str) -> bool:
    haystack = "\n".join([extinf_line, *extra_lines, stream_url]).lower()
    if EXCLUDE_KEYWORDS and any(k.lower() in haystack for k in EXCLUDE_KEYWORDS):
        return False
    if INCLUDE_KEYWORDS and not any(k.lower() in haystack for k in INCLUDE_KEYWORDS):
        return False
    return True


def sanitize_xml_text(value: str) -> str:
    return XML_INVALID_CHARS_RE.sub("", value)


def strip_schedule_from_name(value: str) -> str:
    cleaned = value
    for pattern in SCHEDULE_STRIP_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    cleaned = re.sub(r"\s*[-–—|@:/]+\s*$", "", cleaned)
    cleaned = re.sub(r"^\s*[-–—|@:/]+\s*", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned or value.strip()


def extract_channel_name(extinf_line: str, fallback_id: str) -> str:
    match = CHANNEL_NAME_RE.search(extinf_line)
    if match and match.group(1).strip():
        return match.group(1).strip()
    return fallback_id


def extract_logo(extinf_line: str) -> str | None:
    match = TVG_LOGO_RE.search(extinf_line)
    if match and match.group(2).strip():
        return match.group(2).strip()
    return None


def transform_extinf(extinf_line: str, tvg_number: int) -> tuple[str, str]:
    channel_id = f"live-{tvg_number}"
    id_attr = f'tvg-id="{channel_id}"'

    if TVG_ID_RE.search(extinf_line):
        extinf_line = TVG_ID_RE.sub(id_attr, extinf_line, count=1)
    elif EXTINF_PREFIX_RE.match(extinf_line):
        extinf_line = EXTINF_PREFIX_RE.sub(rf"\1 {id_attr}", extinf_line, count=1)
    else:
        extinf_line = f"{extinf_line} {id_attr}"

    name_match = TVG_NAME_RE.search(extinf_line)
    if name_match:
        cleaned_tvg_name = strip_schedule_from_name(name_match.group(2)).replace('"', "'")
        extinf_line = TVG_NAME_RE.sub(f'tvg-name="{cleaned_tvg_name}"', extinf_line, count=1)

    if STRIP_DISPLAY_NAME_SCHEDULE and "," in extinf_line:
        prefix, display_name = extinf_line.split(",", 1)
        cleaned_display = strip_schedule_from_name(display_name)
        extinf_line = f"{prefix},{cleaned_display}"

    extinf_line = GROUP_TITLE_ATTR_RE.sub("", extinf_line)
    extinf_line = re.sub(r"[ \t]{2,}", " ", extinf_line).replace(" ,", ",").strip()

    return extinf_line, channel_id


def format_xmltv_time(dt: datetime) -> str:
    return dt.strftime("%Y%m%d%H%M%S +0000")


def build_xmltv(channels: list[dict]) -> str:
    tv = ET.Element("tv", {"generator-info-name": "SportsWebcast-EPG"})
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    for ch in channels:
        ch_id = sanitize_xml_text(ch["id"])
        ch_name = sanitize_xml_text(ch["name"])
        ch_el = ET.SubElement(tv, "channel", {"id": ch_id})
        display = ET.SubElement(ch_el, "display-name")
        display.text = ch_name
        if ch["logo"]:
            ET.SubElement(ch_el, "icon", {"src": sanitize_xml_text(ch["logo"])})

    for ch in channels:
        ch_id = sanitize_xml_text(ch["id"])
        ch_name = sanitize_xml_text(ch["name"])

        for i in range(EPG_BLOCKS_PER_CHANNEL):
            start = now + timedelta(hours=i * EPG_BLOCK_HOURS)
            stop = start + timedelta(hours=EPG_BLOCK_HOURS)
            prog = ET.SubElement(
                tv,
                "programme",
                {
                    "start": format_xmltv_time(start),
                    "stop": format_xmltv_time(stop),
                    "channel": ch_id,
                },
            )
            title = ET.SubElement(prog, "title", {"lang": "en"})
            title.text = f"{ch_name} (Live Feed)"
            desc = ET.SubElement(prog, "desc", {"lang": "en"})
            desc.text = f"Placeholder EPG entry for {ch_id}."

    raw_xml = ET.tostring(tv, encoding="utf-8")
    try:
        parsed = minidom.parseString(raw_xml)
        pretty = parsed.toprettyxml(indent="  ")
        lines = [line for line in pretty.splitlines() if line.strip()]
        return "\n".join(lines) + "\n"
    except Exception as exc:
        print(f"Warning: pretty-print failed ({exc}); writing raw XML instead.")
        return raw_xml.decode("utf-8", errors="replace")


def main() -> None:
    raw_text = fetch_text(SOURCE_URL, timeout=30, user_agent=FETCH_USER_AGENT)
    header, entries = parse_entries(raw_text)

    if "#EXTINF" not in raw_text:
        print("Warning: source response did not contain any #EXTINF lines.")

    filtered_entries = [
        (meta_lines, stream_url)
        for meta_lines, stream_url in entries
        if matches_filters(meta_lines[0], meta_lines[1:], stream_url)
    ]
    print(f"Filter summary: {len(filtered_entries)}/{len(entries)} entries matched filters.")

    playable_items: list[tuple[list[str], str, tuple[str, str | None, str | None] | None]] = []

    if CHECK_STREAMS and filtered_entries:
        urls = [url for _, url in filtered_entries]
        with concurrent.futures.ThreadPoolExecutor(max_workers=STREAM_CHECK_WORKERS) as pool:
            probe_results = list(pool.map(probe_stream_headers, urls))

        fail_reasons: dict[str, int] = {}
        ua_wins: dict[str, int] = {}
        for (meta_lines, stream_url), (match, reason) in zip(filtered_entries, probe_results):
            if match is not None:
                playable_items.append((meta_lines, stream_url, match))
                win_ua, win_ref, _ = match
                ua_wins[win_ua] = ua_wins.get(win_ua, 0) + 1
                if LOG_WINNING_PROBES:
                    name = extract_channel_name(meta_lines[0], "unnamed")
                    print(f"  [OK]   {name} -> UA={win_ua!r} Referer={win_ref!r}")
            else:
                fail_reasons[reason] = fail_reasons.get(reason, 0) + 1
                if LOG_FAILED_PROBES:
                    name = extract_channel_name(meta_lines[0], "unnamed")
                    print(f"  [DROP] {name} -> {reason} ({stream_url})")

        dropped_dead = len(filtered_entries) - len(playable_items)
        print(
            f"Stream check: {len(playable_items)} playable, "
            f"{dropped_dead} removed (dead/unreachable across all UA & header profiles)."
        )
        if ua_wins:
            ua_summary = ", ".join(
                f"{ua}: {cnt}" for ua, cnt in sorted(ua_wins.items(), key=lambda x: -x[1])
            )
            print(f"Winning UAs: {ua_summary}")
        if fail_reasons:
            summary = ", ".join(f"{k}: {v}" for k, v in sorted(fail_reasons.items(), key=lambda x: -x[1]))
            print(f"Failure breakdown: {summary}")
    else:
        playable_items = [(meta, url, None) for meta, url in filtered_entries]

    if DRY_RUN:
        print(f"Dry run complete: {len(playable_items)} entries would be written.")
        return

    out_lines = [header]
    channels: list[dict] = []
    kept = 0

    for meta_lines, stream_url, winning_headers in playable_items:
        extinf = meta_lines[0]
        extras = [
            line
            for line in meta_lines[1:]
            if not VLC_UA_OPT_RE.match(line) and not VLC_REF_OPT_RE.match(line)
        ]

        tvg_number = TVG_ID_START + kept
        updated_extinf, channel_id = transform_extinf(extinf, tvg_number)
        out_lines.append(updated_extinf)

        win_ua, win_ref, _ = winning_headers or (None, None, None)
        vlc_ua = (VLC_USER_AGENT or "").strip() or win_ua or USER_AGENT
        if INJECT_VLC_UA_OPT:
            extras.append(f"#EXTVLCOPT:http-user-agent={vlc_ua}")
        if INJECT_VLC_REFERER_OPT and win_ref:
            extras.append(f"#EXTVLCOPT:http-referrer={win_ref}")

        out_lines.extend(extras)
        out_lines.append(stream_url)

        channel_name = extract_channel_name(updated_extinf, channel_id)
        channels.append(
            {
                "id": channel_id,
                "name": channel_name,
                "logo": extract_logo(updated_extinf),
            }
        )
        kept += 1

    OUTPUT_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

    try:
        xml_content = build_xmltv(channels)
        EPG_FILE.write_text(xml_content, encoding="utf-8")
    except Exception as exc:
        raise RuntimeError(f"Failed to write EPG to {EPG_FILE}: {exc}") from exc

    print(f"Saved {kept}/{len(entries)} entries to {OUTPUT_FILE} and EPG to {EPG_FILE}")


if __name__ == "__main__":
    main()
