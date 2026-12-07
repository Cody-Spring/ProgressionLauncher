"""Plain-language messages for unexpected errors shown outside the activity log."""
from __future__ import annotations

import errno
import socket
import urllib.error


def steam_result_explanation(entry: dict) -> str:
    """Steam sometimes returns only a numeric status, which doesn't help users fix it."""
    return entry.get('error') or "Steam didn't explain why. Make sure Steam is open and try again"


def user_error_message(error: BaseException) -> str:
    """Keep actionable, deliberately written messages; explain common system failures."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return "The requested page or download could not be found. It may have been moved or removed; try again later."
        if error.code in (401, 403):
            return "Access to the requested page or download was denied. Check that it is public and try again."
        return "The online service couldn't complete the request. Check your connection and try again later."
    if isinstance(error, urllib.error.URLError):
        return "Couldn't connect to the online service. Check your internet connection and try again."
    if isinstance(error, (TimeoutError, socket.timeout)):
        return "The request took too long. Check your connection and try again."
    if isinstance(error, PermissionError):
        path = getattr(error, 'filename', None)
        location = f"\n\nLocation: {path}" if path else ''
        return "The launcher doesn't have permission to access a file or folder. Check its permissions and try again." + location
    if isinstance(error, FileNotFoundError):
        path = getattr(error, 'filename', None)
        location = f"\n\nLocation: {path}" if path else ''
        return "A file or folder the launcher needs is missing. Check your file locations in Settings and try again." + location
    if isinstance(error, OSError):
        if error.errno == errno.ENOSPC:
            return "There isn't enough free disk space. Free some space and try again."
        if error.errno in (errno.EBUSY, errno.ETXTBSY) or getattr(error, 'winerror', None) in (32, 33):
            return "A file is in use by another program. Close RimWorld or any program using the file, then try again."
        path = getattr(error, 'filename', None)
        detail = f"\n\nLocation: {path}" if path else ''
        return "The launcher couldn't access a file or folder. Check the location and try again." + detail + "\n\nSee the Activity log for technical details."
    return str(error).strip() or "Something went wrong. Try again and check the Activity log for details."
