"""The keys of a screen's --json data as paths, for the check that bigbird/JSON_FORMAT.md lists every key.

A path names a key inside its parents: "outings[].targets[].chance" is the "chance" of each target of each outing.
Objects whose keys depend on an outcome code (a verdict, a reason, a warning, a message, the week boundary) are one path
each ("cards[].verdict"), and so is a "next outing" ({week, stops}); JSON_FORMAT.md lists their keys separately.
"""

CODED = ["verdict", "reason", "warnings", "message", "week_boundary", "next_outing"]


def key_paths(value, prefix="", paths=None):
    """Every key path in value (a dict or list from a screen), added to the set paths."""
    if paths is None:
        paths = set()
    if isinstance(value, dict):
        for key, inner in value.items():
            path = key if prefix == "" else prefix + "." + key
            paths.add(path)
            if key not in CODED:
                key_paths(inner, path, paths)
    elif isinstance(value, list):
        for inner in value:
            key_paths(inner, prefix + "[]", paths)
    return paths


def documented_paths(text, screen):
    """The key paths JSON_FORMAT.md lists for one screen: its "- `path`: ..." lines under "## <screen>"."""
    paths = set()
    inside = False
    for line in text.split("\n"):
        if line.startswith("## "):
            inside = line.strip() == "## " + screen
            continue
        if inside and line.startswith("- `"):
            paths.add(line[3 : line.index("`", 3)])
    return paths
