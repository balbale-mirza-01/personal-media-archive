"""Trim full IMDb page dumps to only the parts imdb_data_map.json reads.

Developer tool, not used by the tests. Usage (from the backend folder):

    python media/fixtures_imdb/build_real_fixtures.py <dumps folder>

where the folder holds ``got/``, ``matrix/`` and ``chernobyl/`` as written by
``imdb_scraper.py --dump`` (title.json, parental_guide.json, episodes_N.json).
The output goes to ``media/fixtures_imdb/real/<name>_<page>.json``.
Dumps carry no token or cookie; they are public page data.
"""
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_MAP = HERE.parent / "imdb" / "imdb_data_map.json"
MISSING = object()


def prune_path(node, parts, leaf):
    if not parts:
        return leaf(node)
    part, rest = parts[0], parts[1:]
    iterate = part.endswith("[]")
    key = part[:-2] if iterate else part
    if not isinstance(node, dict) or key not in node:
        return MISSING
    value = node[key]
    if not iterate:
        sub = prune_path(value, rest, leaf)
        return MISSING if sub is MISSING else {key: sub}
    if not isinstance(value, list):
        return MISSING
    items = []
    for item in value:
        sub = prune_path(item, rest, leaf) if item is not None else MISSING
        items.append({} if sub is MISSING else sub)
    if all(i == {} for i in items) and not rest:
        items = copy.deepcopy(value)
    return {key: items}


def merge(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        for k, v in b.items():
            a[k] = merge(a[k], v) if k in a else v
        return a
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [merge(x, y) for x, y in zip(a, b)]
    return b


def prune_fields(data, fields):
    out = {}
    for spec in fields.values():
        paths, nested = (spec, None) if isinstance(spec, list) else (
            spec["paths"], spec.get("fields"))
        leaf = (lambda n, f=nested: prune_fields(n, f)) if nested else copy.deepcopy
        for path in paths:
            sub = prune_path(data, path.split("."), leaf)
            if sub is not MISSING:
                out = merge(out, sub)
    return out


def main(folder):
    data_map = json.loads(DATA_MAP.read_text(encoding="utf-8"))
    out_dir = HERE / "real"
    out_dir.mkdir(exist_ok=True)
    for path in sorted(Path(folder).glob("*/*.json")):
        page = path.stem.split("_")[0]
        page = {"title": "title", "parental": "parental_guide", "episodes": "episodes"}[page]
        trimmed = prune_fields(json.loads(path.read_text(encoding="utf-8")),
                               data_map[page]["fields"])
        target = out_dir / f"{path.parent.name}_{path.stem}.json"
        target.write_text(json.dumps(trimmed, ensure_ascii=False, indent=1),
                          encoding="utf-8")
        print(target.name, target.stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1])
