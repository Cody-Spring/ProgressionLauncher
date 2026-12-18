"""Steam Web API calls, Progression collection fetching and collection_cache.json."""
from __future__ import annotations

import concurrent.futures
import datetime as _dt
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import APP_ID, COLLECTION_DETAILS_URL, PUBLISHED_FILE_DETAILS_URL
from .system import CACHE_PATH, STEAM_API_SEMAPHORE


def fetch_url(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 ProgressionLauncher/0.1",
            "Accept-Language": "en-US,en;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def post_steam_api(url: str, params: dict[str, str]) -> dict:
    data = urllib.parse.urlencode(params).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": "Mozilla/5.0 ProgressionLauncher/0.2",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    with STEAM_API_SEMAPHORE:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))


def fetch_remote_update_times(
    item_ids: list[str],
    progress,
    progress_count=None,
    unavailable_out: set[str] | None = None,
    sizes_out: dict[str, int] | None = None,
) -> dict[str, int]:
    """Each mod's Workshop update time. With sizes_out, also each mod's download size in bytes."""
    update_times: dict[str, int] = {}
    unavailable_ids = unavailable_out if unavailable_out is not None else set()
    requested_ids = list(dict.fromkeys(item_ids))
    requested = set(requested_ids)
    total = len(requested_ids)

    def report_count() -> None:
        checked = len(set(update_times) | unavailable_ids)
        remaining = max(total - checked, 0)
        progress(f"Steam metadata: {checked}/{total} checked, {remaining} left.")
        if progress_count is not None:
            progress_count(checked, total)

    def fetch_batch(batch: list[str]) -> dict | urllib.error.URLError:
        params = {"itemcount": str(len(batch))}
        for index, item_id in enumerate(batch):
            params[f"publishedfileids[{index}]"] = item_id
        try:
            return post_steam_api(PUBLISHED_FILE_DETAILS_URL, params)
        except urllib.error.URLError as exc:
            return exc

    def record_batch(published_response: dict | urllib.error.URLError) -> None:
            if isinstance(published_response, urllib.error.URLError):
                progress(f"Steam metadata request failed for this batch: {published_response}")
                return
            file_details = published_response.get("response", {}).get("publishedfiledetails", [])
            for detail in file_details:
                item_id = str(detail.get("publishedfileid", ""))
                if item_id not in requested:
                    continue
                if int(detail.get("result", 0)) != 1:
                    unavailable_ids.add(item_id)
                    continue
                if sizes_out is not None:
                    try:
                        sizes_out[item_id] = int(detail.get("file_size") or 0)
                    except (TypeError, ValueError):
                        pass
                raw_time = detail.get("time_updated") or detail.get("timeupdated") or 0
                try:
                    update_times[item_id] = int(raw_time)
                except (TypeError, ValueError):
                    continue
            report_count()

    report_count()
    if requested_ids:
        progress(f"Checking Steam metadata for {total} mod(s).")
        batches = [requested_ids[i:i + 100] for i in range(0, total, 100)]
        if len(batches) == 1:
            record_batch(fetch_batch(batches[0]))
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
                futures = [executor.submit(fetch_batch, batch) for batch in batches]
                for future in concurrent.futures.as_completed(futures):
                    record_batch(future.result())
    for retry_number, batch_size in enumerate((25, 10), start=1):
        missing_ids = [
            item_id
            for item_id in requested_ids
            if item_id not in update_times and item_id not in unavailable_ids
        ]
        if not missing_ids:
            break
        progress(
            f"Steam omitted metadata for {len(missing_ids)} mod(s); "
            f"retrying in batches of {batch_size}."
        )
        time.sleep(0.8 * retry_number)
        for index in range(0, len(missing_ids), batch_size):
            if index:
                time.sleep(0.2)
            record_batch(fetch_batch(missing_ids[index:index + batch_size]))
    report_count()
    return update_times


def html_unescape(text: str) -> str:
    replacements = {
        "&amp;": "&",
        "&quot;": '"',
        "&#39;": "'",
        "&lt;": "<",
        "&gt;": ">",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def confirm_collection_changes(cached, fresh, refetch, progress):
    """Require matching missing IDs for multi-mod removals. A full recovery is safe too."""
    missing = cached.keys() - fresh.keys()
    if len(missing) < 2:
        return fresh
    progress(f"Rechecking {len(missing)} possible removals with Steam...")
    confirmed = refetch()
    still_missing = cached.keys() - confirmed.keys()
    if still_missing and still_missing != missing:
        raise RuntimeError("Steam returned inconsistent collection lists. Please check again later.")
    return confirmed


_membership_lock = threading.Lock()
_membership_reads: dict[str, concurrent.futures.Future] = {}


def collection_membership(collection_id: str) -> dict:
    """Share only overlapping reads. Confirmation must always get a fresh response.
    Title refresh, offline fallback and saving remain separate for each caller."""
    with _membership_lock:
        future = _membership_reads.get(collection_id)
        owner = future is None
        if owner:
            future = _membership_reads[collection_id] = concurrent.futures.Future()
    if not owner:
        return future.result()
    try:
        response = post_steam_api(COLLECTION_DETAILS_URL, {"collectioncount": "1", "publishedfileids[0]": collection_id})
    except Exception as exc:
        future.set_exception(exc)
        raise
    finally:
        with _membership_lock:
            del _membership_reads[collection_id]
    future.set_result(response)
    return response


def fetch_collection_items_api(
    collection_name: str,
    collection_id: str,
    cached_items: dict[str, WorkshopItem] | None = None,
    *,
    refresh_titles: bool = True,
) -> list[WorkshopItem]:
    collection_response = collection_membership(collection_id)
    details = collection_response.get("response", {}).get("collectiondetails", [])
    if not details or int(details[0].get("result", 1)) != 1:
        raise RuntimeError(f"Steam returned no collection details for {collection_name}.")
    children = details[0].get("children", [])
    child_ids = [
        str(child.get("publishedfileid", "")).strip()
        for child in children
        if str(child.get("publishedfileid", "")).strip().isdigit() and int(child.get("filetype", 0)) == 0
    ]
    if not child_ids:
        raise RuntimeError(f"Steam returned no Workshop children for {collection_name}.")

    items: list[WorkshopItem] = []
    cached_items = cached_items or {}
    titles: dict[str, str] = {}
    deleted: set[str] = set()
    checked: set[str] = set()
    title_ids = child_ids if refresh_titles else [
        item_id for item_id in child_ids if item_id not in cached_items or not cached_items[item_id].title
    ]
    batches = [title_ids[index : index + 100] for index in range(0, len(title_ids), 100)]

    def fetch_title_batch(batch: list[str]) -> tuple[dict[str, str], set[str], set[str]]:
        params = {"itemcount": str(len(batch))}
        for batch_index, item_id in enumerate(batch):
            params[f"publishedfileids[{batch_index}]"] = item_id
        published_response = post_steam_api(PUBLISHED_FILE_DETAILS_URL, params)
        file_details = published_response.get("response", {}).get("publishedfiledetails", [])
        batch_titles: dict[str, str] = {}
        batch_deleted: set[str] = set()
        batch_checked: set[str] = set()
        for detail in file_details:
            item_id = str(detail.get("publishedfileid", ""))
            result_code = int(detail.get("result", 0))
            batch_checked.add(item_id)
            if result_code == 1 and int(detail.get("consumer_app_id", 0)) == int(APP_ID):
                batch_titles[item_id] = str(detail.get("title", "")).strip()
            elif result_code == 9:
                # 9 = file not found: the upload was deleted or hidden by its author.
                batch_deleted.add(item_id)
        return batch_titles, batch_deleted, batch_checked

    if batches:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(fetch_title_batch, batch) for batch in batches]
            for future in concurrent.futures.as_completed(futures):
                try:
                    batch_titles, batch_deleted, batch_checked = future.result()
                    titles.update(batch_titles)
                    deleted.update(batch_deleted)
                    checked.update(batch_checked)
                except urllib.error.URLError:
                    # Collection membership is already known. Titles are display metadata.
                    pass

    for item_id in child_ids:
        title = titles.get(item_id, "")
        if not title and item_id in cached_items:
            title = cached_items[item_id].title
        cached = cached_items.get(item_id)
        is_deleted = item_id in deleted if item_id in checked else bool(cached and cached.deleted)
        items.append(WorkshopItem(collection_name, item_id, title, is_deleted))
    return items


def parse_collection_items(collection_name: str, collection_id: str, html: str) -> list[WorkshopItem]:
    items: list[WorkshopItem] = []
    seen: set[str] = set()
    pattern = re.compile(
        r'id="sharedfile_(?P<id>\d+)".*?<div class="workshopItemTitle">(?P<title>.*?)</div>',
        re.DOTALL,
    )
    for match in pattern.finditer(html):
        item_id = match.group("id")
        if item_id in seen:
            continue
        title = re.sub(r"\s+", " ", match.group("title")).strip()
        title = html_unescape(re.sub(r"<.*?>", "", title))
        items.append(WorkshopItem(collection_name, item_id, title))
        seen.add(item_id)
    return items


def load_collection_cache() -> dict[str, WorkshopItem]:
    """The saved Progression pack list. Empty until the first fetch from Steam saves one."""
    if not CACHE_PATH.exists():
        return {}
    try:
        cached = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    items: dict[str, WorkshopItem] = {}
    for entry in cached.get("items", []):
        item_id = str(entry.get("item_id", ""))
        if item_id.isdigit():
            items[item_id] = WorkshopItem(
                str(entry.get("collection", "")),
                item_id,
                str(entry.get("title", "")),
                entry.get("deleted") is True,
            )
    return items


def save_collection_cache(items: dict[str, WorkshopItem]) -> None:
    payload = {
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "items": [
            {"collection": item.collection, "item_id": item.item_id, "title": item.title,
             **({"deleted": True} if item.deleted else {})}
            for item in items.values()
        ],
    }
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# Imported last: these modules import this one too.
from .models import WorkshopItem
