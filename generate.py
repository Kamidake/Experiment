import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.dom import minidom
from zoneinfo import ZoneInfo

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8").resolve()
EPG_FILE = Path("epg.xml").resolve()

# Customize your filters (case-insensitive).
# Leave INCLUDE_KEYWORDS empty to keep everything not excluded.
INCLUDE_KEYWORDS: list[str] = ["nba", "ufc", "boxing", "wwe", "aew", "tna"]
EXCLUDE_KEYWORDS: list[str] = []  # e.g., ["NFL", "NHL", "MLB"]

# Optional: override the group-title for all kept entries (set to None to keep original)
FORCE_GROUP_TITLE: str | None = None  # e.g., "Live Sports"

# Starting number for sequential tvg-id values on kept entries (formatted as live-<n>)
TVG_ID_START = 1

# Timezone used when parsing dates/times from tvg-name before converting to UTC
EPG_SOURCE_TZ = "Asia/Manila"

# Rolling placeholder EPG window (hours per programme block)
EPG_BLOCK_HOURS = 3
EPG_BLOCKS_PER_CHANNEL = 8

GROUP_TITLE_RE = re.compile(r"""group-title=(["']).*?\1""", re.IGNORECASE)
TVG_ID_RE = re.compile(r"""tvg-id=(["']).*?\1""", re.IGNORECASE)
TVG_LOGO_RE = re.compile(r"""tvg-logo=(["'])(.*?)\1""", re.IGNORECASE)
TVG_NAME_RE = re.compile(r"""tvg-name=(["'])(.*?)\1""", re.IGNORECASE)
EXTINF_PREFIX_RE = re.compile(r"^(#EXTINF:[^,\s]*)")
CHANNEL_NAME_RE = re.compile(r",(.*)$")
XML_INVALID_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

DATE_PATTERNS = [
    re.compile(r"\b(\d{4}-\d{1,2}-\d{1,2}(?:[T\s]\d{1,2}:\d{2}(?::\d{2})?)?)\b"),
    re.compile(r"\b(\d{1,2}/\d{1,2}/\d{4}(?:\s+\d{1,2}:\d{2}(?:\s*[AP]M)?)?)\b", re.IGNORECASE),
    re.compile(
        r"\b([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}(?:\s+\d{1,2}:\d{2}(?:\s*[AP]M)?)?)\b",
        re.IGNORECASE,
    ),
]

DATE_FORMATS = [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%m/%d/%Y %I:%M %p",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
    "%d/%m/%Y %I:%M %p",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%b %d %Y %I:%M %p",
    "%b %d, %Y %I:%M %p",
    "%B %d %Y %I:%M %p",
    "%B %d, %Y %I:%M %p",
    "%b %d %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%B %d, %Y",
]


def fetch_playlist(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; PlaylistGenerator/1.0)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to fetch playlist from {url}: {exc}") from exc


def parse_entries(m3u_text: str):
    """Extracts optional #EXTM3U header and groups (#EXTINF + extra tags, url)."""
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


def extract_tvg_name(extinf_line: str, fallback_name: str) -> str:
    match = TVG_NAME_RE.search(extinf_line)
    if match and match.group(2).strip():
        return match.group(2).strip()
    return fallback_name


def parse_schedule_from_tvg_name(tvg_name: str, tz_name: str = EPG_SOURCE_TZ) -> datetime | None:
    tz = ZoneInfo(tz_name)
    for pattern in DATE_PATTERNS:
        match = pattern.search(tvg_name)
        if not match:
            continue
        candidate = re.sub(r"\s+", " ", match.group(1).replace("T", " ").strip())
        for fmt in DATE_FORMATS:
            try:
                parsed = datetime.strptime(candidate, fmt)
                return parsed.replace(tzinfo=tz).astimezone(timezone.utc)
            except ValueError:
                continue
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

    if FORCE_GROUP_TITLE:
        safe_group = FORCE_GROUP_TITLE.replace('"', "'")
        replacement = f'group-title="{safe_group}"'

        if GROUP_TITLE_RE.search(extinf_line):
            extinf_line = GROUP_TITLE_RE.sub(replacement, extinf_line, count=1)
        elif EXTINF_PREFIX_RE.match(extinf_line):
            extinf_line = EXTINF_PREFIX_RE.sub(rf"\1 {replacement}", extinf_line, count=1)
        else:
            extinf_line = f"{extinf_line} {replacement}"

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
        tvg_name = sanitize_xml_text(ch["tvg_name"])
        scheduled_start = ch.get("scheduled_start")

        if scheduled_start:
            stop = scheduled_start + timedelta(hours=EPG_BLOCK_HOURS)
            prog = ET.SubElement(
                tv,
                "programme",
                {
                    "start": format_xmltv_time(scheduled_start),
                    "stop": format_xmltv_time(stop),
                    "channel": ch_id,
                },
            )
            title = ET.SubElement(prog, "title", {"lang": "en"})
            title.text = ch_name
            desc = ET.SubElement(prog, "desc", {"lang": "en"})
            desc.text = f"Scheduled from tvg-name: {tvg_name}"
        else:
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
        return minidom.parseString(raw_xml).toprettyxml(indent="  ")
    except Exception as exc:
        print(f"Warning: pretty-print failed ({exc}); writing raw XML instead.")
        return raw_xml.decode("utf-8", errors="replace")


def main() -> None:
    raw_text = fetch_playlist(SOURCE_URL)
    header, entries = parse_entries(raw_text)

    if "#EXTINF" not in raw_text:
        print("Warning: source response did not contain any #EXTINF lines.")

    out_lines = [header]
    channels: list[dict] = []
    kept = 0

    for meta_lines, stream_url in entries:
        extinf = meta_lines[0]
        extras = meta_lines[1:]
        if not matches_filters(extinf, extras, stream_url):
            continue

        tvg_number = TVG_ID_START + kept
        updated_extinf, channel_id = transform_extinf(extinf, tvg_number)
        out_lines.append(updated_extinf)
        out_lines.extend(extras)
        out_lines.append(stream_url)

        channel_name = extract_channel_name(updated_extinf, channel_id)
        tvg_name = extract_tvg_name(updated_extinf, channel_name)
        scheduled_start = parse_schedule_from_tvg_name(tvg_name)

        channels.append(
            {
                "id": channel_id,
                "name": channel_name,
                "tvg_name": tvg_name,
                "logo": extract_logo(updated_extinf),
                "scheduled_start": scheduled_start,
            }
        )
        kept += 1

    OUTPUT_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")

    try:
        xml_content = build_xmltv(channels)
        EPG_FILE.write_text(xml_content, encoding="utf-8")
    except Exception as exc:
        raise RuntimeError(f"Failed to write EPG to {EPG_FILE}: {exc}") from exc

    parsed_dates = sum(1 for c in channels if c["scheduled_start"] is not None)
    print(
        f"Saved {kept}/{len(entries)} entries to {OUTPUT_FILE} "
        f"and EPG ({parsed_dates} dated from tvg-name) to {EPG_FILE}"
    )


if __name__ == "__main__":
    main()
