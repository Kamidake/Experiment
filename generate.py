import os
import re
import urllib.request
from pathlib import Path

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8")

# Customize your filters (case-insensitive).
# Leave INCLUDE_KEYWORDS empty to keep everything not excluded.
INCLUDE_KEYWORDS = []  # e.g., ["NBA", "UFC", "BOXING", "WWE"]
EXCLUDE_KEYWORDS = []  # e.g., ["NFL", "NHL", "MLB"]

# Optional: override the group-title for all kept entries (set to None to keep original)
FORCE_GROUP_TITLE = None  # e.g., "Live Sports"


def fetch_playlist(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; PlaylistGenerator/1.0)",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_entries(m3u_text: str):
    """Groups #EXTINF blocks with any attached options and their stream URL."""
    lines = [line.strip() for line in m3u_text.splitlines() if line.strip()]
    entries = []
    current_meta = []

    for line in lines:
        if line.startswith("#EXTM3U"):
            continue
        elif line.startswith("#EXTINF"):
            if current_meta:
                current_meta = []
            current_meta.append(line)
        elif line.startswith("#"):
            if current_meta:
                current_meta.append(line)
        else:
            # Stream URL line
            if current_meta:
                entries.append((current_meta, line))
                current_meta = []

    return entries


def matches_filters(extinf_line: str) -> bool:
    text = extinf_line.lower()
    if EXCLUDE_KEYWORDS and any(k.lower() in text for k in EXCLUDE_KEYWORDS):
        return False
    if INCLUDE_KEYWORDS and not any(k.lower() in text for k in INCLUDE_KEYWORDS):
        return False
    return True


def transform_extinf(extinf_line: str) -> str:
    if FORCE_GROUP_TITLE:
        if 'group-title="' in extinf_line:
            extinf_line = re.sub(
                r'group-title="[^"]*"',
                f'group-title="{FORCE_GROUP_TITLE}"',
                extinf_line,
            )
        else:
            # Insert group-title right after #EXTINF:-1
            extinf_line = extinf_line.replace(
                "#EXTINF:-1",
                f'#EXTINF:-1 group-title="{FORCE_GROUP_TITLE}"',
                1,
            )
    return extinf_line


def main():
    raw_text = fetch_playlist(SOURCE_URL)
    entries = parse_entries(raw_text)

    out_lines = ["#EXTM3U"]
    kept = 0

    for meta_lines, stream_url in entries:
        extinf = meta_lines[0]
        if not matches_filters(extinf):
            continue

        out_lines.append(transform_extinf(extinf))
        # Keep any extra tags like #EXTVLCOPT
        for extra in meta_lines[1:]:
            out_lines.append(extra)
        out_lines.append(stream_url)
        kept += 1

    OUTPUT_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"Saved {kept} entries (out of {len(entries)}) to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
