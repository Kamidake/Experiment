import hashlib
import re
import urllib.request
from pathlib import Path

SOURCE_URL = "https://ppv.atone77721.workers.dev/SportsWebcast.m3u8"
OUTPUT_FILE = Path("output.m3u8")

# Filter tuning
ALLOW_NBA_REFERRER = True
EXTRA_INCLUDE_KEYWORDS: list[str] = []   # Optional extra #EXTINF matches, e.g. ["NBA Finals"]
EXCLUDE_KEYWORDS: list[str] = []         # Drop if matched in #EXTINF or referrer

# Optional metadata overrides
FORCE_GROUP_TITLE: str | None = None     # e.g. "NBA" or None to keep original
DEDUPLICATE = True
REQUEST_TIMEOUT = 30

REFERRER_PATTERNS = (
    re.compile(r"(?i)#EXTVLCOPT:http-referrer=([^\r\n]+)"),
    re.compile(r"(?i)\bhttp-referrer\s*=\s*['\"]?([^'\"\r\n|]+)"),
    re.compile(r"(?i)\breferrer\s*=\s*['\"]?([^'\"\r\n|]+)"),
    re.compile(r"(?i)\|(?:referer|http-referrer)=([^&\r\n|]+)"),
)

NBA_WORD_RE = re.compile(r"(?i)(?:^|[^a-z0-9])nba(?:$|[^a-z0-9])")


def fetch_playlist(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_entries(m3u_text: str):
    entries = []
    meta_lines: list[str] = []

    for raw_line in m3u_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#EXTM3U"):
            continue
        if line.startswith("#EXTINF"):
            meta_lines = [line]
        elif line.startswith("#"):
            if meta_lines:
                meta_lines.append(line)
        else:
            if meta_lines:
                entries.append((meta_lines, line))
                meta_lines = []

    return entries


def extract_referrer(meta_lines: list[str], stream_url: str) -> str:
    haystack = "\n".join((*meta_lines, stream_url))
    matches: list[str] = []
    for pattern in REFERRER_PATTERNS:
        for match in pattern.findall(haystack):
            cleaned = match.strip()
            if cleaned and cleaned not in matches:
                matches.append(cleaned)
    return " | ".join(matches)


def is_excluded(extinf: str, referrer: str) -> bool:
    if not EXCLUDE_KEYWORDS:
        return False
    combined = f"{extinf}\n{referrer}".lower()
    return any(kw.lower() in combined for kw in EXCLUDE_KEYWORDS)


def is_allowed(extinf: str, referrer: str) -> bool:
    if is_excluded(extinf, referrer):
        return False

    nba_hit = ALLOW_NBA_REFERRER and bool(NBA_WORD_RE.search(referrer))
    extra_hit = bool(EXTRA_INCLUDE_KEYWORDS) and any(
        kw.lower() in extinf.lower() for kw in EXTRA_INCLUDE_KEYWORDS
    )

    if ALLOW_NBA_REFERRER or EXTRA_INCLUDE_KEYWORDS:
        return nba_hit or extra_hit

    return True


def apply_group_title(extinf: str, group_title: str | None) -> str:
    if not group_title:
        return extinf
    safe_title = group_title.replace('"', "")
    if 'group-title="' in extinf:
        return re.sub(r'group-title="[^"]*"', f'group-title="{safe_title}"', extinf, count=1)
    if "," in extinf:
        prefix, rest = extinf.split(",", 1)
        return f'{prefix} group-title="{safe_title}",{rest}'
    return f'{extinf} group-title="{safe_title}"'


def main() -> None:
    raw_text = fetch_playlist(SOURCE_URL)
    entries = parse_entries(raw_text)

    seen_keys: set[str] = set()
    output_lines = ["#EXTM3U"]
    kept = 0
    skipped_dupes = 0

    for meta_lines, stream_url in entries:
        extinf = meta_lines[0]
        referrer = extract_referrer(meta_lines, stream_url)

        if not is_allowed(extinf, referrer):
            continue

        dedupe_key = f"{referrer.lower()}||{stream_url.strip()}"
        if DEDUPLICATE and dedupe_key in seen_keys:
            skipped_dupes += 1
            continue
        seen_keys.add(dedupe_key)

        output_lines.append(apply_group_title(extinf, FORCE_GROUP_TITLE))
        output_lines.extend(meta_lines[1:])
        output_lines.append(stream_url)
        kept += 1

    new_content = "\n".join(output_lines) + "\n"
    new_hash = hashlib.sha256(new_content.encode("utf-8")).hexdigest()

    old_hash = None
    if OUTPUT_FILE.exists():
        old_hash = hashlib.sha256(OUTPUT_FILE.read_bytes()).hexdigest()

    if new_hash != old_hash:
        tmp_file = OUTPUT_FILE.with_suffix(".m3u8.tmp")
        tmp_file.write_text(new_content, encoding="utf-8")
        tmp_file.replace(OUTPUT_FILE)
        print(f"Updated {OUTPUT_FILE}: {kept}/{len(entries)} kept (deduped={skipped_dupes})")
    else:
        print(f"No changes in {OUTPUT_FILE}: {kept}/{len(entries)} kept (deduped={skipped_dupes})")


if __name__ == "__main__":
    main()
