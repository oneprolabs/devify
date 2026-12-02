from http import HTTPStatus
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests
from django.urls import reverse

from core.services import desktop_download

RELEASES = "https://github.com/oneprolabs/devify-desktop-releases/releases"
MANIFEST = f"{RELEASES}/download/alpha/latest.json"
HOME_ORIGIN = "https://aimychats.com"


def manifest(version, tag=None):
    return {
        "version": version,
        "platforms": {
            "darwin-aarch64": {
                "url": (
                    f"{RELEASES}/download/{tag or f'v{version}'}/"
                    f"AIMyChats_{version}_aarch64.app.tar.gz"
                )
            }
        },
    }


def download_url(version, tag=None):
    return (
        f"{RELEASES}/download/{tag or f'v{version}'}/"
        f"AIMyChats_{version}_aarch64.dmg"
    )


@pytest.fixture
def github(monkeypatch):
    api = Mock()
    api.head.return_value = SimpleNamespace(
        status_code=200,
        headers={"Content-Type": "application/octet-stream"},
    )
    monkeypatch.setattr(desktop_download.requests, "get", api.get)
    monkeypatch.setattr(desktop_download.requests, "head", api.head)
    return api


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1000)
    fake_time = SimpleNamespace(time=lambda: clock.now)
    monkeypatch.setattr("django.core.cache.backends.base.time", fake_time)
    monkeypatch.setattr("django.core.cache.backends.locmem.time", fake_time)
    return clock


def test_public_metadata_and_redirect_track_the_same_release(
    client, settings, github, clock
):
    settings.CORS_ALLOWED_ORIGINS = [HOME_ORIGIN]
    metadata = reverse("desktop-download")
    redirect = reverse("desktop-download-redirect")
    github.get.return_value.json.return_value = manifest("0.1.38")

    response = client.get(metadata, HTTP_ORIGIN=HOME_ORIGIN)
    assert response.status_code == HTTPStatus.OK
    assert response.headers["access-control-allow-origin"] == HOME_ORIGIN
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {
        "version": "0.1.38",
        "download_url": download_url("0.1.38"),
    }
    response = client.get(redirect)
    assert response.status_code == HTTPStatus.FOUND
    assert response.headers["Cache-Control"] == "no-store"
    assert response.url == download_url("0.1.38")
    github.get.assert_called_once_with(MANIFEST, timeout=(2, 3))
    github.head.assert_called_once_with(
        download_url("0.1.38"), allow_redirects=True, timeout=(2, 3)
    )

    github.get.return_value.json.return_value = manifest("0.1.39", "beta/39")
    clock.now += 299
    assert client.get(redirect).url == download_url("0.1.38")
    clock.now += 1
    assert client.get(metadata).json() == {
        "version": "0.1.39",
        "download_url": download_url("0.1.39", "beta/39"),
    }
    assert client.get(redirect).url == download_url("0.1.39", "beta/39")


@pytest.mark.parametrize("unavailable", ["timeout", "not-public", "html"])
def test_unavailable_release_keeps_last_download_and_retries(
    client, github, clock, unavailable
):
    metadata = reverse("desktop-download")
    redirect = reverse("desktop-download-redirect")
    github.get.return_value.json.return_value = manifest("0.1.38")
    assert client.get(redirect).url == download_url("0.1.38")

    clock.now += 300
    github.get.return_value.json.return_value = manifest("0.1.39")
    if unavailable == "timeout":
        github.get.side_effect = requests.Timeout
    elif unavailable == "not-public":
        github.head.return_value.status_code = 404
    else:
        github.head.return_value.headers["Content-Type"] = "text/html"

    assert client.get(metadata).json()["version"] == "0.1.38"
    assert client.get(redirect).url == download_url("0.1.38")
    assert github.get.call_count == 2

    github.get.side_effect = None
    github.head.return_value.status_code = 200
    github.head.return_value.headers["Content-Type"] = (
        "application/octet-stream"
    )
    clock.now += 60
    assert client.get(redirect).url == download_url("0.1.39")


@pytest.mark.parametrize(
    "archive_url",
    [
        "https://example.com/AIMyChats_0.1.38_aarch64.app.tar.gz",
        f"{RELEASES}/download/../AIMyChats_0.1.38_aarch64.app.tar.gz",
        f"{RELEASES}/download/v0.1.39/AIMyChats_0.1.39_aarch64.app.tar.gz",
    ],
)
def test_invalid_manifest_falls_back_without_probing(
    client, github, archive_url
):
    entry = manifest("0.1.38")
    entry["platforms"]["darwin-aarch64"]["url"] = archive_url
    github.get.return_value.json.return_value = entry

    assert client.get(reverse("desktop-download")).json() == {
        "version": None,
        "download_url": RELEASES,
    }
    assert client.get(reverse("desktop-download-redirect")).url == RELEASES
    github.head.assert_not_called()
