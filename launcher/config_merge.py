"""Three-way review of mod settings. Paths address values, never line numbers."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

ABSENT = object()


def _xml_value(node):
    # RimWorld's Scribe dictionaries are parallel lists. Join before comparing
    # so that an insertion or reordering doesn't change every subsequent key.
    obj = {"@" + key: value for key, value in node.attrib.items()}
    if not len(node):
        return {**obj, "#": node.text or ""}
    if (node.text or "").strip() or any((child.tail or "").strip() for child in node):
        raise ValueError("Mixed XML content")
    if [n.tag for n in node] == ["keys", "values"] and all(not n.attrib for n in node):
        keys, values = node
        names = [k.text for k in keys]
        if (len(keys) == len(values) and all(names) and len(set(names)) == len(names)
                and all(not len(k) and not k.attrib for k in keys)
                and all(v.tag == "li" for v in [*keys, *values])):
            obj["$pairs"] = dict(zip(names, map(_xml_value, values)))
            return obj
    if all(n.tag == "li" for n in node):
        for key in ("key", "id", "def"):
            names = [n.findtext(key) for n in node]
            if all(names) and len(set(names)) == len(names):
                obj["$items"] = dict(zip(names, map(_xml_value, node)))
                return obj
    if any(n.tag == "li" for n in node) or len(set(n.tag for n in node)) < len(node):
        # Do not guess which unkeyed item moved or was removed.
        obj["$list"] = [(n.tag, _xml_value(n)) for n in node]
    else:
        obj.update((n.tag, _xml_value(n)) for n in node)
    return obj


def _element(tag, obj):
    node = ET.Element(tag)
    for key, value in obj.items():
        if key.startswith("@"):
            node.set(key[1:], value)
        elif key == "#":
            node.text = value
        elif key == "$pairs":
            keys, values = ET.SubElement(node, "keys"), ET.SubElement(node, "values")
            for name, item in value.items():
                ET.SubElement(keys, "li").text = name
                values.append(_element("li", item))
        elif key == "$items":
            node.extend(_element("li", item) for item in value.values())
        elif key == "$list":
            node.extend(_element(name, item) for name, item in value)
        else:
            node.append(_element(key, value))
    return node


def parse_xml(data):
    if b"<!DOCTYPE" in data.replace(b"\0", b"").upper():
        raise ValueError("Unsupported XML document type")
    return ET.fromstring(data)


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _decode(name, data):
    if data is None:
        return ABSENT
    if name.lower().endswith(".json"):
        return json.loads(data, object_pairs_hook=_unique_keys)
    root = parse_xml(data)
    return {root.tag: _xml_value(root)}


def _same(a, b):
    # JSON booleans must not compare equal to 0 or 1.
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def _aligned(old, mine, new):
    """Only match ordered slots if structure and order still look stable."""
    if not (len(old) == len(mine) == len(new)):
        return False
    prior = {}
    for index, value in enumerate(old):
        prior.setdefault(json.dumps(value, sort_keys=True), set()).add(index)
    for seq in (mine, new):
        for index, value in enumerate(seq):
            matches = prior.get(json.dumps(value, sort_keys=True))
            if matches and index not in matches:
                return False
            if isinstance(value, tuple) and value[0] != old[index][0]:
                return False
    return True


def display_value(value):
    if value is ABSENT:
        return "Missing"
    if isinstance(value, str):
        return value or "(empty)"
    if isinstance(value, dict) and list(value) == ["#"]:
        return display_value(value["#"])
    if isinstance(value, list) and value and all(isinstance(v, tuple) for v in value):
        return ", ".join(display_value(v) for _, v in value)
    return json.dumps(value, ensure_ascii=False)


@dataclass
class Change:
    path: tuple[str, ...]
    old: object
    mine: object
    new: object
    risk: str
    use_new: bool

    @property
    def label(self):
        parts = [p for p in self.path if p not in ("SettingsBlock", "ModSettings", "#", "$pairs", "$items", "$list")]
        return " › ".join(parts) or "Value"


class FileReview:
    def __init__(self, name, old, mine, new, known, *, shared_only=False):
        self.name, self.mine, self.new = name, mine, new
        self.changes = []
        self.known = known
        self.shared_only = shared_only
        self.xml = Path(name).suffix.lower() == ".xml"
        self.original = tuple(_decode(name, data) for data in (old, mine, new))
        self._merge((), *self.original, collect=True)

    def _merge(self, path, old, mine, new, collect=False):
        # Reconcile only values both configs define. Preserve missing branches
        # on output too, even when the user selects every visible difference.
        if self.shared_only and (mine is ABSENT or new is ABSENT):
            return mine
        if _same(old, new) or _same(mine, new):
            return mine
        if all(isinstance(v, list) for v in (old, mine, new)):
            if path == ("Dismissed",) and all(all(isinstance(x, str) for x in seq)
                                               and len(seq) == len(set(seq)) for seq in (old, mine, new)):
                # ModFeatures tracks a set of tutorial IDs. Don't un-dismiss
                # other tutorials when the pack adds a new one.
                sets = [dict.fromkeys(seq, True) for seq in (old, mine, new)]
                return list(self._merge(path, *sets, collect=collect))
            if _aligned(old, mine, new):
                result = []
                for i, row in enumerate(zip(old, mine, new), start=1):
                    if isinstance(row[0], tuple):
                        tag = row[0][0]
                        slot = path + (f"{tag} [{i}]",)
                        result.append((tag, self._merge(slot, *(v[1] for v in row), collect=collect)))
                    else:
                        result.append(self._merge(path + (f"[{i}]",), *row, collect=collect))
                return result
            if self.shared_only:
                # Unkeyed items cannot be paired safely after a move or insertion.
                return mine
        # Descend even for newly introduced dictionaries. Existing user
        # keys absent from both published versions are always left alone.
        objects = [v for v in (old, mine, new) if v is not ABSENT]
        if all(isinstance(v, dict) for v in objects):
            keys = dict.fromkeys(k for obj in (mine, new, old) if obj is not ABSENT for k in obj)
            shape_change = self.xml and any(k in keys for k in ("#", "$list", "$items", "$pairs")) and (
                sum(not k.startswith("@") for k in keys) > 1)
            if self.xml and not path and len(keys) > 1:
                if self.shared_only:
                    return mine
                raise ValueError("XML root changed")
            if keys and (not shape_change or self.shared_only) and (mine is not ABSENT or old is ABSENT):
                result = {}
                for k in keys:
                    args = [v.get(k, ABSENT) if v is not ABSENT else ABSENT for v in (old, mine, new)]
                    value = self._merge(path + (k,), *args, collect=collect)
                    if value is not ABSENT:
                        result[k] = value
                if not result and (mine is ABSENT or new is ABSENT):
                    return ABSENT
                return result
        if collect:
            risk = "" if _same(old, mine) else ("Conflict" if self.known else "Unknown")
            self.changes.append(Change(path, old, mine, new, risk, not risk))
            return mine
        return new if self._choices[path] else mine

    def output(self):
        if not any(change.use_new for change in self.changes):
            return self.mine
        self._choices = {c.path: c.use_new for c in self.changes}
        result = self._merge((), *self.original)
        if _same(result, self.original[2]):
            return self.new
        if not self.xml:
            return json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False).encode()
        (tag, value), = result.items()
        root = _element(tag, value)
        ET.indent(root, space="  ")
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)
