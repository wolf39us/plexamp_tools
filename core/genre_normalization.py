"""Conservative, context-specific simplifications for genre labels."""

# These are output labels. Source labels remain available for matching Plex.
PRIMARY_ALIASES = {
    "electronica": "Electronic",
}

# Move a generic subgenre to its existing primary category.
PRIMARY_PAIRS = {
    ("rock", "punk rock"): "Punk",
    ("soul", "funk"): "Funk",
}

SUBGENRE_ALIASES = {
    "country": {"& country": None},
    "electronic": {
        "big room house": "Big Room",
        "chillout": "Chill",
        "glitch hop edm": "Glitch Hop",
    },
    "latin": {"latin music": None, "pop latino": "Latin Pop"},
    "punk": {
        "dance-punk revival": "Dance-Punk",
        "emocore": "Emo",
        "post-punk revival": "Post-Punk",
        "punk rock": None,
    },
    "r&b": {"rnb": None},
    "reggae": {"jamaican ska": "Ska"},
    "rock": {
        "garage rock revival": "Garage Rock",
        "glam rock": "Glam",
        "gothic rock": "Gothic",
        "progressive rock": "Progressive",
        "psychedelic rock": "Psychedelic",
        "space rock revival": "Space Rock",
    },
}


def simplify_targets(targets):
    """Normalize known aliases while preserving order and unrelated styles."""
    if not targets:
        return []
    primary = PRIMARY_ALIASES.get(targets[0].strip().casefold(), targets[0].strip())
    secondary = [value.strip() for value in targets[1:]]
    if secondary:
        replacement = PRIMARY_PAIRS.get((primary.casefold(), secondary[0].casefold()))
        if replacement:
            primary = replacement
            secondary = secondary[1:]
    result = [primary]
    seen = {primary.casefold()}
    aliases = SUBGENRE_ALIASES.get(primary.casefold(), {})
    for value in secondary:
        key = value.casefold()
        if key == "general":
            continue
        value = aliases.get(key, value)
        if value and value.casefold() not in seen:
            result.append(value)
            seen.add(value.casefold())
    return result
