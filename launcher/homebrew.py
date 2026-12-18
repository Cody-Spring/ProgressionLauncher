"""Homebrew Packs (linked Steam collections) and pack change detection."""
from __future__ import annotations

import datetime as _dt
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import APP_ID, COLLECTION_DETAILS_URL, PUBLISHED_FILE_DETAILS_URL
from .system import SETTINGS_PATH


HOMEBREW_MODES = {
    "replace": "Replace Progression",
    "add": "Add to Progression",
    "remove": "Remove from Progression",
}
HOMEBREW_MODE_HELP = {
    "replace": "Load this collection instead of Progression.",
    "add": "Load its mods on top of Progression.",
    "remove": "Take its mods out of your lists.",
}


@dataclass
class HomebrewPack:
    """A Steam collection linked in Settings > Homebrew Packs. items is the applied snapshot: like
    collection_cache.json for Progression, it only changes when you link the pack or apply an update."""
    collection_id: str
    title: str
    mode: str = "add"
    enabled: bool = True
    items: dict[str, WorkshopItem] = field(default_factory=dict)
    checked_at: str = ""

    @property
    def live_ids(self) -> list[str]:
        return [item_id for item_id, item in self.items.items() if not item.deleted]


def homebrew_packs_path() -> Path:
    """Kept beside settings.json, so anything that moves the settings moves this too."""
    return SETTINGS_PATH.with_name("homebrew_packs.json")


def load_homebrew_packs() -> list[HomebrewPack]:
    try:
        payload = json.loads(homebrew_packs_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    packs: list[HomebrewPack] = []
    seen: set[str] = set()
    for entry in payload.get("packs", []) if isinstance(payload, dict) else []:
        if not isinstance(entry, dict):
            continue
        collection_id = str(entry.get("collection_id", ""))
        if not collection_id.isdigit() or collection_id in seen:
            continue
        seen.add(collection_id)
        title = str(entry.get("title", "")) or f"Collection {collection_id}"
        items: dict[str, WorkshopItem] = {}
        for raw in entry.get("items", []) if isinstance(entry.get("items"), list) else []:
            item_id = str(raw.get("item_id", "")) if isinstance(raw, dict) else ""
            if item_id.isdigit():
                items[item_id] = WorkshopItem(title, item_id, str(raw.get("title", "")), raw.get("deleted") is True, collection_id)
        mode = entry.get("mode") if entry.get("mode") in HOMEBREW_MODES else "add"
        packs.append(HomebrewPack(collection_id, title, mode, entry.get("enabled") is not False, items,
                                  str(entry.get("checked_at", ""))))
    return packs


def save_homebrew_packs(packs: list[HomebrewPack]) -> None:
    payload = {"packs": [
        {"collection_id": pack.collection_id, "title": pack.title, "mode": pack.mode, "enabled": pack.enabled,
         "checked_at": pack.checked_at,
         "items": [{"item_id": item.item_id, "title": item.title, **({"deleted": True} if item.deleted else {})}
                   for item in pack.items.values()]}
        for pack in packs]}
    path = homebrew_packs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def parse_collection_id(text: str) -> str | None:
    """A Steam collection link or a bare ID -> the ID."""
    text = text.strip()
    if text.isdigit():
        return text
    match = re.search(r"[?&]id=(\d+)", text) or re.search(r"/filedetails/(\d+)", text)
    return match.group(1) if match else None


def checked_homebrew_collection(pack: HomebrewPack, progress) -> tuple[str, dict[str, WorkshopItem]]:
    title, items = fetch_homebrew_collection(pack.collection_id, pack.items)

    def refetch():
        nonlocal title
        title, confirmed = fetch_homebrew_collection(pack.collection_id, pack.items)
        return confirmed

    items = confirm_collection_changes(pack.items, items, refetch, progress)
    return title, items


def fetch_homebrew_collection(collection_id: str, cached: dict[str, WorkshopItem] | None = None) -> tuple[str, dict[str, WorkshopItem]]:
    """(title, items) of a RimWorld Workshop collection. Collections inside it are followed one level deep."""
    response = post_steam_api(COLLECTION_DETAILS_URL, {"collectioncount": "1", "publishedfileids[0]": collection_id})
    details = response.get("response", {}).get("collectiondetails", [])
    if not details or int(details[0].get("result", 0)) != 1 or not details[0].get("children"):
        raise RuntimeError("Steam doesn't list that as a Workshop collection. Check the link, and that the collection is public.")
    mod_ids: list[str] = []
    sub_collections: list[str] = []
    for child in details[0]["children"]:
        child_id = str(child.get("publishedfileid", "")).strip()
        if not child_id.isdigit():
            continue
        if int(child.get("filetype", 0)) == 2:
            sub_collections.append(child_id)
        elif int(child.get("filetype", 0)) == 0:
            mod_ids.append(child_id)
    if sub_collections:
        params = {"collectioncount": str(len(sub_collections))}
        for index, sub_id in enumerate(sub_collections):
            params[f"publishedfileids[{index}]"] = sub_id
        nested = post_steam_api(COLLECTION_DETAILS_URL, params).get("response", {}).get("collectiondetails", [])
        received = {str(entry.get("publishedfileid")) for entry in nested if int(entry.get("result", 0)) == 1}
        if received != set(sub_collections):
            raise RuntimeError("Steam did not return all nested Workshop collections.")
        for entry in nested:
            for child in entry.get("children", []) or []:
                child_id = str(child.get("publishedfileid", "")).strip()
                if child_id.isdigit() and int(child.get("filetype", 0)) == 0:
                    mod_ids.append(child_id)
    mod_ids = list(dict.fromkeys(mod_ids))
    titles, deleted, checked, apps = fetch_workshop_details([collection_id, *mod_ids])
    if collection_id in apps and apps[collection_id] != int(APP_ID):
        raise RuntimeError("That collection isn't for RimWorld.")
    if not mod_ids:
        raise RuntimeError("That collection has no mods in it.")
    title = titles.get(collection_id) or f"Collection {collection_id}"
    cached = cached or {}
    items: dict[str, WorkshopItem] = {}
    for item_id in mod_ids:
        old = cached.get(item_id)
        is_deleted = item_id in deleted if item_id in checked else bool(old and old.deleted)
        items[item_id] = WorkshopItem(title, item_id, titles.get(item_id) or (old.title if old else ""), is_deleted, collection_id)
    return title, items


def fetch_workshop_details(item_ids: list[str]) -> tuple[dict[str, str], set[str], set[str], dict[str, int]]:
    """Titles, deleted IDs, IDs Steam answered for, and each item's app ID, 100 items per request."""
    titles: dict[str, str] = {}
    deleted: set[str] = set()
    checked: set[str] = set()
    apps: dict[str, int] = {}
    for start in range(0, len(item_ids), 100):
        batch = item_ids[start:start + 100]
        params = {"itemcount": str(len(batch))}
        for index, item_id in enumerate(batch):
            params[f"publishedfileids[{index}]"] = item_id
        try:
            details = post_steam_api(PUBLISHED_FILE_DETAILS_URL, params).get("response", {}).get("publishedfiledetails", [])
        except urllib.error.URLError:
            continue  # Titles are display data; membership is already known.
        for detail in details:
            item_id = str(detail.get("publishedfileid", ""))
            checked.add(item_id)
            result_code = int(detail.get("result", 0))
            if result_code == 1:
                apps[item_id] = int(detail.get("consumer_app_id", 0) or 0)
                if apps[item_id] == int(APP_ID):
                    titles[item_id] = str(detail.get("title", "")).strip()
            elif result_code == 9:
                deleted.add(item_id)
    return titles, deleted, checked, apps


def active_homebrew_packs(packs: list[HomebrewPack] | None) -> list[HomebrewPack]:
    return [pack for pack in packs or [] if pack.enabled]


def compose_pack(progression: dict[str, WorkshopItem], packs: list[HomebrewPack] | None) -> tuple[dict[str, WorkshopItem], dict[str, str]]:
    """The mod list your launcher follows: Progression (or your Replace packs instead), plus Add packs,
    minus Remove packs. Returns (items, removed) where removed maps item ID -> the Remove pack that
    took it out. Composing an already composed list gives the same list."""
    active = active_homebrew_packs(packs)
    replace = [pack for pack in active if pack.mode == "replace"]
    if replace:
        required: dict[str, WorkshopItem] = {}
        for pack in replace:
            for item_id, item in pack.items.items():
                required.setdefault(item_id, item)
        # A composed list passed back in keeps its Add-pack mods; Progression's own are dropped.
        for item_id, item in progression.items():
            if item.homebrew and any(item.homebrew == pack.collection_id for pack in active if pack.mode == "add"):
                required.setdefault(item_id, item)
    else:
        required = dict(progression)
    for pack in active:
        if pack.mode == "add":
            for item_id, item in pack.items.items():
                if item_id not in required or (required[item_id].deleted and not item.deleted):
                    required[item_id] = item
    # Every mod a Remove pack lists is marked, whether or not the list had it, so a composed list
    # passed back in still knows why those mods are out.
    removed: dict[str, str] = {}
    for pack in active:
        if pack.mode == "remove":
            for item_id in pack.live_ids:
                required.pop(item_id, None)
                removed.setdefault(item_id, pack.collection_id)
    return required, removed


def updated_homebrew_packs(packs: list[HomebrewPack], fresh: dict[str, tuple[str, dict[str, WorkshopItem]]]) -> list[HomebrewPack]:
    """Copies of your packs, as they are set up now, holding the freshly fetched contents."""
    now = _dt.datetime.now().isoformat(timespec="seconds")
    updated = []
    for pack in packs:
        if pack.collection_id in fresh:
            title, items = fresh[pack.collection_id]
            items = {item_id: WorkshopItem(title, item_id, item.title, item.deleted, pack.collection_id)
                     for item_id, item in items.items()}
            updated.append(HomebrewPack(pack.collection_id, title or pack.title, pack.mode, pack.enabled, items, now))
        else:
            updated.append(pack)
    return updated


def homebrew_group_titles(packs: list[HomebrewPack]) -> dict[str, str]:
    return {pack.collection_id: f"HOMEBREW · {pack.title.upper()} · {HOMEBREW_MODES[pack.mode].upper()}" for pack in packs}


def homebrew_pack_name(packs: list[HomebrewPack] | None) -> str:
    """How status text names what you play: "Progression", "Progression + homebrew", or your Replace pack."""
    active = active_homebrew_packs(packs)
    replace = [pack for pack in active if pack.mode == "replace"]
    if replace:
        return replace[0].title if len(replace) == 1 else "your homebrew packs"
    return "Progression + homebrew" if active else "Progression"


def annotate_homebrew(result: "ScanResult", removed: dict[str, str], packs: list[HomebrewPack] | None) -> "ScanResult":
    result.homebrew_removed = dict(removed)
    result.homebrew_titles = {pack.collection_id: pack.title for pack in packs or []}
    result.pack_name = homebrew_pack_name(packs)
    return result


def effective_pack_changes(
    old_progression: dict[str, WorkshopItem],
    new_progression: dict[str, WorkshopItem],
    old_packs: list[HomebrewPack] | None,
    new_packs: list[HomebrewPack] | None,
) -> tuple[list[WorkshopItem], list[WorkshopItem], dict[str, str]]:
    """What actually changes in your mod list, and why: (added, removed, source) where source maps each
    item ID to "progression" or the homebrew collection whose change caused it."""
    old_list, _ = compose_pack(old_progression, old_packs)
    new_list, _ = compose_pack(new_progression, new_packs)
    added, removed = pack_changes(old_list, new_list)
    old_by_id = {pack.collection_id: pack for pack in old_packs or []}
    new_by_id = {pack.collection_id: pack for pack in new_packs or []}

    def in_pack(pack: HomebrewPack | None, item_id: str) -> bool:
        if pack is None or not pack.enabled:
            return False
        item = pack.items.get(item_id)
        return item is not None and not item.deleted

    def source(item_id: str) -> str:
        for collection_id in [*new_by_id, *(key for key in old_by_id if key not in new_by_id)]:
            old, new = old_by_id.get(collection_id), new_by_id.get(collection_id)
            mode_changed = old is not None and new is not None and (old.mode != new.mode or old.enabled != new.enabled)
            if in_pack(old, item_id) != in_pack(new, item_id) or (mode_changed and (in_pack(old, item_id) or in_pack(new, item_id))):
                return collection_id
        for collection_id, new in new_by_id.items():
            old = old_by_id.get(collection_id)
            if new.mode == "replace" and (old is None or old.mode != "replace" or old.enabled != new.enabled):
                return collection_id
        for collection_id, old in old_by_id.items():
            new = new_by_id.get(collection_id)
            if old.mode == "replace" and old.enabled and (new is None or new.mode != "replace" or not new.enabled):
                return collection_id
        return "progression"

    sources = {item.item_id: source(item.item_id) for item in (*added, *removed)}
    return added, removed, sources


def pack_changes(
    old: dict[str, WorkshopItem],
    new: dict[str, WorkshopItem],
) -> tuple[list[WorkshopItem], list[WorkshopItem]]:
    """Compare membership by ID. Unavailable entries cannot trigger actions or change membership."""
    old_live = {item_id: item for item_id, item in old.items() if not item.deleted}
    new_live = {item_id: item for item_id, item in new.items() if not item.deleted}

    def sort_key(item: WorkshopItem) -> tuple[str, str]:
        return ((item.title or "").casefold() or "~", item.item_id)

    added = sorted((item for item_id, item in new_live.items() if item_id not in old), key=sort_key)
    removed = sorted((item for item_id, item in old_live.items() if item_id not in new), key=sort_key)
    return added, removed


# Imported last: these modules import this one too.
from .models import ScanResult, WorkshopItem
from .workshop_api import confirm_collection_changes, post_steam_api
