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

GROUP_TITLE_RE = re.compile(r"""group-title=(["']).*?\1""", re.IGNORECASE)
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


def transform_extinf(extinf_line: str) -> str:
    if not FORCE_GROUP_TITLE:
        return extinf_line

    safe_group = FORCE_GROUP_TITLE.replace('"', "'")
    replacement = f'group-title="{safe_group}"'

    if GROUP_TITLE_RE.search(extinf_line):
        return GROUP_TITLE_RE.sub(replacement, extinf_line, count=1)

    if EXTINF_PREFIX_RE.match(extinf_line):
        return EXTINF_PREFIX_RE.sub(rf"\1 {replacement}", extinf_line, count=1)

    return f"{extinf_line} {replacement}"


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

        out_lines.append(transform_extinf(extinf))
        out_lines.extend(extras)
        out_lines.append(stream_url)
        kept += 1

    OUTPUT_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"Saved {kept} entries (out of {len(entries)}) to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
