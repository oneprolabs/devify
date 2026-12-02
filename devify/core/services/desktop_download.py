import re
from urllib.parse import quote, unquote

import requests
from django.core.cache import cache

RELEASES_URL = "https://github.com/oneprolabs/devify-desktop-releases/releases"
ASSETS_URL = f"{RELEASES_URL}/download"
FALLBACK = {"version": None, "download_url": RELEASES_URL}
CACHE_KEY = "desktop-download:alpha:current"
LAST_GOOD_KEY = "desktop-download:alpha:last-good"
REFRESH_SECONDS = 300
RETRY_SECONDS = 60
TIMEOUT = (2, 3)


def _fetch_desktop_download():
    response = requests.get(f"{ASSETS_URL}/alpha/latest.json", timeout=TIMEOUT)
    response.raise_for_status()
    manifest = response.json()
    version = manifest["version"]
    if not isinstance(version, str) or not re.fullmatch(
        r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?(?:\+[a-zA-Z0-9.-]+)?",
        version,
        flags=re.ASCII,
    ):
        raise ValueError("Invalid desktop version")

    archive_url = manifest["platforms"]["darwin-aarch64"]["url"]
    if not isinstance(archive_url, str) or not archive_url.startswith(
        f"{ASSETS_URL}/"
    ):
        raise ValueError("Unexpected desktop updater URL")
    asset_path = archive_url.removeprefix(f"{ASSETS_URL}/")
    tag, _, archive = asset_path.rpartition("/")
    if (
        not re.fullmatch(r"[\w-][\w.-]*(?:/[\w-][\w.-]*)*", tag, re.ASCII)
        or unquote(archive) != f"AIMyChats_{version}_aarch64.app.tar.gz"
    ):
        raise ValueError("Unexpected desktop updater asset")

    installer = quote(f"AIMyChats_{version}_aarch64.dmg")
    download_url = f"{ASSETS_URL}/{tag}/{installer}"
    # An anonymous asset request cannot resolve a draft or missing installer.
    response = requests.head(
        download_url, allow_redirects=True, timeout=TIMEOUT
    )
    media_type = response.headers.get("Content-Type", "").split(";", 1)[0]
    if response.status_code != 200 or media_type not in {
        "application/octet-stream",
        "application/x-apple-diskimage",
    }:
        raise ValueError("Desktop installer is not publicly downloadable")
    return {"version": version, "download_url": download_url}


def get_desktop_download():
    download = cache.get(CACHE_KEY)
    if download is not None:
        return download

    try:
        download = _fetch_desktop_download()
    except (requests.RequestException, KeyError, TypeError, ValueError):
        download = cache.get(LAST_GOOD_KEY, FALLBACK)
        cache.set(CACHE_KEY, download, RETRY_SECONDS)
    else:
        cache.set(LAST_GOOD_KEY, download, timeout=None)
        cache.set(CACHE_KEY, download, REFRESH_SECONDS)
    return download
