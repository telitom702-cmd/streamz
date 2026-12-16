import re


_SEASON_EPISODE_RE = re.compile(
    r"\bS(?:eason)?\s*0*(\d{1,2})[\s._-]*E(?:p(?:isode)?)?\s*0*(\d{1,3})"
    r"(?:\s*(?:-|to)\s*E?(?:p(?:isode)?)?\s*0*(\d{1,3}))?\b",
    re.IGNORECASE,
)
_SEASON_X_EPISODE_RE = re.compile(
    r"\b0*(\d{1,2})\s*x\s*0*(\d{1,3})(?:\s*(?:-|to)\s*0*(\d{1,3}))?\b",
    re.IGNORECASE,
)
_EPISODE_ONLY_RE = re.compile(
    r"\b(?:EP(?:ISODE)?|E)\s*0*(\d{1,3})"
    r"(?:\s*(?:-|to)\s*(?:E(?:P(?:ISODE)?)?\s*)?0*(\d{1,3}))?\b",
    re.IGNORECASE,
)
_EPISODE_QUERY_RE = re.compile(
    r"\b(?:S\s*0*\d{1,2}|SEASON\s*0*\d{1,2}|"
    r"EP(?:ISODE)?\s*0*\d{1,3}|\d{1,2}\s*X\s*\d{1,3})\b",
    re.IGNORECASE,
)

# Bengali markers. \d also matches Bengali digits (০-৯) in Python str patterns.
# \b is avoided next to Bengali text because vowel signs are not word characters.
_BN_SEASON = r"(?:সিরিজ|সিজন|সীজন|সিজ)"
_BN_EPISODE = r"(?:পর্বে|পর্ব|এপিসোড|এপি)"
_BN_RANGE_SEP = r"(?:-|থেকে|to)"

_BN_SEASON_EPISODE_RE = re.compile(
    rf"{_BN_SEASON}\s*0*(\d{{1,2}})\s*{_BN_EPISODE}\s*0*(\d{{1,3}})"
    rf"(?:\s*{_BN_RANGE_SEP}\s*{_BN_EPISODE}?\s*0*(\d{{1,3}}))?"
)
_BN_EPISODE_ONLY_RE = re.compile(
    rf"{_BN_EPISODE}\s*0*(\d{{1,3}})"
    rf"(?:\s*{_BN_RANGE_SEP}\s*{_BN_EPISODE}?\s*0*(\d{{1,3}}))?"
)
_BN_EPISODE_QUERY_RE = re.compile(
    rf"(?:{_BN_SEASON}|{_BN_EPISODE})\s*\d"
)


def episode_sort_key(file):
    """Sort media by numeric season and episode, with unknown names last."""
    filename = getattr(file, "file_name", "") or ""
    caption = getattr(file, "caption", "") or ""
    text = f"{filename}\n{caption}"

    for pattern in (_BN_SEASON_EPISODE_RE, _SEASON_EPISODE_RE, _SEASON_X_EPISODE_RE):
        match = pattern.search(text)
        if match:
            season, episode = int(match.group(1)), int(match.group(2))
            episode_end = int(match.group(3) or episode)
            return (0, season, episode, episode_end, filename.casefold())

    for pattern in (_BN_EPISODE_ONLY_RE, _EPISODE_ONLY_RE):
        match = pattern.search(text)
        if match:
            episode = int(match.group(1))
            episode_end = int(match.group(2) or episode)
            return (0, 1, episode, episode_end, filename.casefold())

    return (1, 0, 0, 0, filename.casefold())


def is_episode_query(query):
    """Identify explicit season/episode searches that need global page order."""
    text = " ".join(query) if isinstance(query, list) else str(query or "")
    return bool(_EPISODE_QUERY_RE.search(text) or _BN_EPISODE_QUERY_RE.search(text))


def dedupe_media_files(files):
    """Remove repeated records while preserving same-name files with different sizes."""
    unique_files = []
    seen_keys = set()

    for file in files:
        file_id = str(getattr(file, "file_id", "") or "").strip()
        file_name = " ".join(
            (getattr(file, "file_name", "") or "").split()
        ).casefold()
        file_size = getattr(file, "file_size", None)

        keys = []
        if file_id:
            keys.append(("file_id", file_id))
        if file_name:
            keys.append(("file_name_and_size", file_name, file_size))

        if any(key in seen_keys for key in keys):
            continue

        unique_files.append(file)
        seen_keys.update(keys)

    return unique_files


def order_episode_page(files, offset, page_size):
    """Deduplicate and sort the complete result set, then return one stable page."""
    ordered = sorted(dedupe_media_files(files), key=episode_sort_key)
    page_offset = max(0, int(offset or 0))
    page = ordered[page_offset:page_offset + page_size]
    next_offset = (
        page_offset + len(page)
        if page_offset + len(page) < len(ordered)
        else ""
    )
    return page, next_offset, len(ordered)


# ---------------------------------------------------------
# Episode panel helpers
# ---------------------------------------------------------

def episode_info(file):
    """Return (season, episode) from file name or caption. Season is None when absent."""
    filename = getattr(file, "file_name", "") or ""
    caption = getattr(file, "caption", "") or ""
    text = f"{filename}\n{caption}"

    for pattern in (_BN_SEASON_EPISODE_RE, _SEASON_EPISODE_RE, _SEASON_X_EPISODE_RE):
        match = pattern.search(text)
        if match:
            return int(match.group(1)), int(match.group(2))

    for pattern in (_BN_EPISODE_ONLY_RE, _EPISODE_ONLY_RE):
        match = pattern.search(text)
        if match:
            return None, int(match.group(1))

    return None, None


def build_episode_index(files):
    """Group files as {season_or_None: {episode: [files]}}. Files without an episode number are skipped."""
    index = {}
    for file in dedupe_media_files(files):
        season, episode = episode_info(file)
        if episode is None:
            continue
        index.setdefault(season, {}).setdefault(episode, []).append(file)
    return index


def page_slice(items, page, page_size):
    """Return (items_on_page, total_pages, safe_page_number)."""
    total_pages = max(1, (len(items) + page_size - 1) // page_size)
    page = min(max(1, int(page)), total_pages)
    start = (page - 1) * page_size
    return items[start:start + page_size], total_pages, page
