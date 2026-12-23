import re
import urllib.request
from pathlib import Path

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8")

# Case-insensitive filters
INCLUDE_KEYWORDS = []          # e.g., ["UFC", "BOXING"] — leave empty if relying on NBA_REFERRER_ONLY
EXCLUDE_KEYWORDS = []          # e.g., ["NFL", "NHL", "MLB"]
REQUIRE_NBA_REFERRER = True    # True = allow streams whose http-referrer contains "nba"

# Optional: override the group-title for all kept entries (set to None to keep original)
FORCE_GROUP_TITLE = None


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
            current_meta = [line]
        elif line.startswith("#"):
            if current_meta:
                current_meta.append(line)
        else:
            if current_meta:
                entries.append((current_meta, line))
                current_meta = []

    return entries


def extract_http_referrer(meta_lines: list[str], stream_url: str) -> str:
    """Extracts http-referrer from #EXTVLCOPT, #EXTINF attributes, or URL params."""
    blob = "\n".join(meta_lines + [stream_url])

    # Matches #EXTVLCOPT:http-referrer=... or http-referrer="..." or referrer=...
    patterns = [
        r"http-referrer\s*=\s*['\"]?([^'\"\r\n|]+)",
        r"referrer\s*=\s*['\"]?([^'\"\r\n|]+)",
    ]
    found = []
    for pat in patterns:
        found.extend(re.findall(pat, blob, flags=re.IGNORECASE))

    return " ".join(found).lower()


def matches_filters(meta_lines: list[str], stream_url: str) -> bool:
    extinf = meta_lines[0].lower()
    referrer = extract_http_referrer(meta_lines, stream_url)

    # 1. Exclude keywords (checked against metadata + referrer)
    if EXCLUDE_KEYWORDS:
        combined = f"{extinf}\n{referrer}"
        if any(k.lower() in combined for k in EXCLUDE_KEYWORDS):
            return False

    # 2. Allow if http-referrer contains "nba"
    has_nba_referrer = bool(re.search(r"\bnba\b", referrer)) or ("nba" in referrer)
    if REQUIRE_NBA_REFERRER and has_nba_referrer:
        return True

    # 3. Otherwise fall back to INCLUDE_KEYWORDS (if any)
    if INCLUDE_KEYWORDS:
        return any(k.lower() in extinf for k in INCLUDE_KEYWORDS)

    # If REQUIRE_NBA_REFERRER is True and INCLUDE_KEYWORDS is empty, only NBA referrers pass
    return not REQUIRE_NBA_REFERRER


def transform_extinf(extinf_line: str) -> str:
    if FORCE_GROUP_TITLE:
        if 'group-title="' in extinf_line:
            extinf_line = re.sub(
                r'group-title="[^"]*"',
                f'group-title="{FORCE_GROUP_TITLE}"',
                extinf_line,
            )
        else:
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
        if not matches_filters(meta_lines, stream_url):
            continue

        out_lines.append(transform_extinf(meta_lines[0]))
        for extra in meta_lines[1:]:
            out_lines.append(extra)
        out_lines.append(stream_url)
        kept += 1

    OUTPUT_FILE.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"Saved {kept} entries (out of {len(entries)}) to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
