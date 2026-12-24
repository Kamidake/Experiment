import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.dom import minidom

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8").resolve()
EPG_FILE = Path("epg.xml").resolve()
USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.8154.109 Mobile Safari/537.36"
)
# Set to a non-empty string to override USER_AGENT when fetching SOURCE_URL
FETCH_USER_AGENT: str | None = None

# Optional request header when fetching SOURCE_URL (leave None to omit)
HTTP_REFERER: str | None = None

# Retry settings for transient SOURCE_URL fetch failures
FETCH_RETRIES = 3
FETCH_RETRY_DELAY_SECONDS = 3

# Set True to inject #EXTVLCOPT:http-user-agent and #EXTVLCOPT:http-referrer on kept entries
INJECT_VLC_UA_OPT = True
INJECT_VLC_REFERER_OPT = True
# Override the #EXTVLCOPT:http-user-agent value; leave None to use USER_AGENT
VLC_USER_AGENT: str | None = None
# Value for #EXTVLCOPT:http-referrer on generated M3U8; falls back to HTTP_REFERER if None
VLC_HTTP_REFERRER: str | None = "https://ppv.to/"

# Set True to filter + print stats without writing output.m3u8 or epg.xml
DRY_RUN = False

# Customize your filters (case-insensitive).
# Leave INCLUDE_KEYWORDS empty to keep everything not excluded.
INCLUDE_KEYWORDS: list[str] = ["nba", "ufc", "boxing", "wwe", "aew", "tna"]
EXCLUDE_KEYWORDS: list[str] = []  # e.g., ["NFL", "NHL", "MLB"]

# Starting number for sequential tvg-id values on kept entries (formatted as live-<n>)
TVG_ID_START = 1

# Set True to also strip dates/times from the display name after the comma in #EXTINF
STRIP_DISPLAY_NAME_SCHEDULE = True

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
VLC_REFERER_OPT_RE = re.compile(r"^#EXTVLCOPT:http-referrer=", re.IGNORECASE)
VLC_ORIGIN_OPT_RE = re.compile(r"^#EXTVLCOPT:http-origin=", re.IGNORECASE)
URL_ORIGIN_SUFFIX_RE = re.compile(r"\|(?:http-)?origin=[^|]*", re.IGNORECASE)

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


def fetch_text(
    url: str,
    timeout: int = 30,
    user_agent: str | None = None,
    referer: str | None = None,
    retries: int = FETCH_RETRIES,
    retry_delay: float = FETCH_RETRY_DELAY_SECONDS,
) -> str:
    effective_ua = (user_agent or "").strip() or USER_AGENT
    headers = {"User-Agent": effective_ua}
    if referer and referer.strip():
        headers["Referer"] = referer.strip()

    last_exc: Exception | None = None
    attempts = max(1, retries)
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < attempts:
                sleep_for = retry_delay * attempt
                print(
                    f"Warning: fetch attempt {attempt}/{attempts} failed ({exc}); "
                    f"retrying in {sleep_for:.1f}s..."
                )
                time.sleep(sleep_for)

    raise RuntimeError(f"Failed to fetch {url} after {attempts} attempts: {last_exc}") from last_exc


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
    extinf_line = re.sub(r"[ \t]{2,}", " ", extinf_line).strip()
    if "," in extinf_line:
        prefix, display_name = extinf_line.split(",", 1)
        extinf_line = f"{prefix.rstrip()},{display_name.lstrip()}"

    return extinf_line, channel_id


def sanitize_stream_url(stream_url: str) -> str:
    cleaned = URL_ORIGIN_SUFFIX_RE.sub("", stream_url)
    return cleaned.rstrip("|")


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
    raw_text = fetch_text(
        SOURCE_URL,
        timeout=30,
        user_agent=FETCH_USER_AGENT,
        referer=HTTP_REFERER,
    )
    header, entries = parse_entries(raw_text)

    if "#EXTINF" not in raw_text:
        print("Warning: source response did not contain any #EXTINF lines.")

    filtered_entries = [
        (meta_lines, stream_url)
        for meta_lines, stream_url in entries
        if matches_filters(meta_lines[0], meta_lines[1:], stream_url)
    ]
    print(f"Filter summary: {len(filtered_entries)}/{len(entries)} entries matched filters.")

    if not filtered_entries:
        print("Warning: no entries matched filters; skipping output overwrite.")
        return

    if DRY_RUN:
        print(f"Dry run complete: {len(filtered_entries)} entries would be written.")
        return

    out_lines = [header]
    channels: list[dict] = []
    kept = 0
    vlc_ua = (VLC_USER_AGENT or "").strip() or USER_AGENT
    referer_val = (
        VLC_HTTP_REFERRER if VLC_HTTP_REFERRER is not None else HTTP_REFERER or ""
    ).strip()

    for meta_lines, stream_url in filtered_entries:
        extinf = meta_lines[0]
        extras = [
            line
            for line in meta_lines[1:]
            if not VLC_UA_OPT_RE.match(line)
            and not VLC_REFERER_OPT_RE.match(line)
            and not VLC_ORIGIN_OPT_RE.match(line)
        ]

        tvg_number = TVG_ID_START + kept
        updated_extinf, channel_id = transform_extinf(extinf, tvg_number)
        out_lines.append(updated_extinf)
        if INJECT_VLC_UA_OPT:
            extras.append(f"#EXTVLCOPT:http-user-agent={vlc_ua}")
        if INJECT_VLC_REFERER_OPT and referer_val:
            extras.append(f"#EXTVLCOPT:http-referrer={referer_val}")
        out_lines.extend(extras)
        out_lines.append(sanitize_stream_url(stream_url))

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
