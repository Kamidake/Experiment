import re
import urllib.error
import urllib.request
from pathlib import Path

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8")

# Customize your filters (case-insensitive).
# Leave INCLUDE_KEYWORDS empty to keep everything not excluded.
INCLUDE_KEYWORDS: list[str] = ["nba", "ufc", "boxing", "wwe", "aew", "tna"]
EXCLUDE_KEYWORDS: list[str] = []  # e.g., ["NFL", "NHL", "MLB"]

# Optional: override the group-title for all kept entries (set to None to keep original)
FORCE_GROUP_TITLE: str | None = None  # e.g., "Live Sports"

# Starting number for sequential tvg-id values on kept entries (formatted as live-<n>)
TVG_ID_START = 1

GROUP_TITLE_RE = re.compile(r"""group-title=(["']).*?\1""", re.IGNORECASE)
TVG_ID_RE = re.compile(r"""tvg-id=(["']).*?\1""", re.IGNORECASE)
EXTINF_PREFIX_RE = re.compile(r"^(#EXTINF:[^,\s]*)")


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


def transform_extinf(extinf_line: str, tvg_number: int) -> str:
    id_attr = f'tvg-id="live-{tvg_number}"'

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

    return extinf_line


def main() -> None:
    raw_text = fetch_playlist(SOURCE_URL)
    header, entries = parse_entries(raw_text)

    out_lines = [header]
    kept = 0

    for meta_lines, stream_url in entries:
        extinf = meta_lines[0]
        extras = meta_lines[1:]
        if not matches_filters(extinf, extras, stream_url):
            continue

        tvg_number = TVG_ID_START + kept
        out_lines.append(transform_extinf(extinf, tvg_number))
        out_lines.extend(extras)
        out_lines.append(stream_url)
        kept += 1

    OUTPUT_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"Saved {kept} entries (out of {len(entries)}) to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
