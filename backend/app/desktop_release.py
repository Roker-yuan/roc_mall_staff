from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from packaging.version import InvalidVersion, Version

from app.paths import is_frozen, resource_dir
from app.branding import RELEASE_METADATA

REPOSITORY = "Roker-yuan/roc_staff_downloads"
RELEASES_URL = f"https://api.github.com/repos/{REPOSITORY}/releases"
ASSET_ROOT = f"https://github.com/{REPOSITORY}/releases/download"
GITCODE_REPO = "Roker_966/roc_mall_staff"
GITCODE_ROOT = f"https://gitcode.com/{GITCODE_REPO}/releases/download"
PROJECT_REPO = "Roker-yuan/roc_mall_staff"
PROJECT_ROOT = f"https://github.com/{PROJECT_REPO}/releases/download"
CHANNELS = (
    (f"https://api.gitcode.com/api/v5/repos/{GITCODE_REPO}/releases", GITCODE_ROOT),
    (f"https://api.github.com/repos/{PROJECT_REPO}/releases", PROJECT_ROOT),
    (RELEASES_URL, ASSET_ROOT),
)
DOWNLOAD_HOSTS = {"gitcode.com", "file-cdn.gitcode.com", "file.gitcode.com",
                  "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
MAX_INSTALLER_BYTES = 1024**3


class UpdateError(RuntimeError):
    pass


@dataclass(frozen=True)
class DesktopBuild:
    version: str
    edition: str

    @property
    def version_key(self) -> Version:
        return Version(self.version.replace("-local.", "+local."))

    @property
    def asset_name(self) -> str | None:
        if self.edition == "macos":
            arch = {"arm64": "arm64", "x86_64": "x86_64"}.get(platform.machine().lower())
            return f"ZHERON-macos-{arch}.dmg" if arch else None
        if self.edition == "windows-shop-sync":
            return "ZHERON-ShopSync-windows-x64-setup.exe"
        if self.edition == "windows":
            return "ZHERON-windows-x64-setup.exe"
        return None


@dataclass(frozen=True)
class ReleaseAsset:
    tag: str
    version: Version
    name: str
    url: str
    size: int
    sha256: str
    published_at: str | None
    prerelease: bool
    mirrors: tuple[str, ...] = ()


@lru_cache(maxsize=1)
def desktop_build() -> DesktopBuild:
    if is_frozen():
        try:
            metadata_file = resource_dir() / RELEASE_METADATA
            if not metadata_file.is_file():
                metadata_file = resource_dir() / "staffdeck-release.json"
            metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
            edition = str(metadata["edition"])
            allowed = {"darwin": {"macos"}, "win32": {"windows", "windows-shop-sync", "windows-portable"}}
            if edition not in allowed.get(sys.platform, set()):
                edition = "unsupported"
            build = DesktopBuild(metadata["version"], edition)
            if not isinstance(build.version, str):
                raise TypeError("expected a version string")
            _ = build.version_key
            return build
        except (OSError, ValueError, TypeError, KeyError):
            return DesktopBuild("", "unknown")
    return DesktopBuild("", "development")


def _release_asset(release: dict, asset_name: str, root: str = ASSET_ROOT) -> ReleaseAsset | None:
    gitcode = root == GITCODE_ROOT
    if gitcode:
        if release.get("release_status") not in ("pre", "release") or release.get("draft"):
            return None
    elif release.get("draft") is not False:
        return None
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"[vV]?\d[0-9A-Za-z.+-]{0,62}", tag):
        return None
    try:
        version = Version(tag)
    except InvalidVersion:
        return None
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    url = f"{root}/{tag}/{asset_name}"
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("name") != asset_name:
            continue
        if not (asset.get("type") == "attach" if gitcode else asset.get("state") == "uploaded"):
            continue
        digest, size = asset.get("digest"), asset.get("size")
        if (asset.get("browser_download_url") != url or type(size) is not int or not 0 < size <= MAX_INSTALLER_BYTES
                or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
            continue
        published = release.get("published_at") or release.get("created_at")
        return ReleaseAsset(tag, version, asset_name, url, size, digest[7:],
                            published if isinstance(published, str) else None, bool(release.get("prerelease")))
    return None


def _channel_latest(channel: tuple[str, str], asset_name: str) -> ReleaseAsset | None:
    endpoint, root = channel
    response = httpx.get(endpoint, params={"per_page": 100}, timeout=5,
                         headers={"Accept": "application/json", "User-Agent": "ZHERON-Updater"})
    response.raise_for_status()
    releases = response.json()
    if not isinstance(releases, list):
        raise ValueError("Invalid releases response")
    names = [asset_name]
    if asset_name.startswith("ZHERON-"):
        names.append("StaffDeck-" + asset_name.removeprefix("ZHERON-"))
    candidates = (_release_asset(release, name, root) for release in releases
                  if isinstance(release, dict) for name in names)
    return max((item for item in candidates if item is not None),
               key=lambda asset: (asset.version, asset.name == asset_name), default=None)


def latest_release(asset_name: str) -> ReleaseAsset | None:
    candidates = []
    failures = 0
    # Resolve in priority order, independent of network timing or feed order.
    with ThreadPoolExecutor(max_workers=len(CHANNELS)) as pool:
        checks = [pool.submit(_channel_latest, channel, asset_name) for channel in CHANNELS]
        for check in checks:
            try:
                item = check.result()
            except (httpx.HTTPError, ValueError, TypeError):
                failures += 1
                continue
            if item:
                candidates.append(item)
    if not candidates:
        if failures:
            raise UpdateError("暂时无法获取发布信息，请检查网络后重试。")
        return None
    best = max(candidates, key=lambda item: (item.version, item.name == asset_name))
    peers = [item for item in candidates if item.version == best.version and item.name == best.name]
    if any((item.size, item.sha256) != (best.size, best.sha256) for item in peers):
        raise UpdateError("不同发布渠道的安装包校验信息不一致，已暂停更新。")
    return replace(best, mirrors=tuple(item.url for item in peers if item.url != best.url))


def verified_installer(path: Path, asset: ReleaseAsset) -> bool:
    try:
        if path.is_symlink() or path.stat().st_size != asset.size:
            return False
        with path.open("rb") as installer:
            return hashlib.file_digest(installer, "sha256").hexdigest() == asset.sha256
    except OSError:
        return False


def _trusted_download_url(url: str) -> bool:
    target = urlsplit(url)
    return (target.scheme == "https" and target.hostname in DOWNLOAD_HOSTS and target.port in (None, 443)
            and target.username is None and target.password is None)


@contextmanager
def _asset_response(client: httpx.Client, url: str, offset: int) -> Iterator[httpx.Response]:
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    for _ in range(5):
        if not _trusted_download_url(url):
            raise UpdateError("安装包下载地址校验失败。")
        with client.stream("GET", url, headers=headers, follow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            yield response
            return
    raise UpdateError("安装包下载发生过多次跳转，请重试。")


def download_installer(asset: ReleaseAsset, destination: Path, progress: Callable[[int], None]) -> None:
    urls = (asset.url, *asset.mirrors)
    for index, url in enumerate(urls):
        last = index == len(urls) - 1
        try:
            _download_from(url, asset, destination, progress, last=last)
            return
        except UpdateError:
            if last:
                raise
            progress(0)


def _download_from(url: str, asset: ReleaseAsset, destination: Path,
                   progress: Callable[[int], None], *, last: bool) -> None:
    partial = destination.with_suffix(".part")
    try:
        if verified_installer(destination, asset):
            progress(asset.size)
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial.unlink(missing_ok=True)
        received = 0
        digest = hashlib.sha256()
        headers = {"User-Agent": "ZHERON-Updater", "Accept-Encoding": "identity"}
        with httpx.Client(timeout=30, headers=headers) as client, partial.open("xb") as output:
            for attempt in range(4):
                try:
                    with _asset_response(client, url, received) as response:
                        if received and response.status_code == 200:
                            output.seek(0)
                            output.truncate()
                            received = 0
                            digest = hashlib.sha256()
                            progress(received)
                        if response.status_code == 206:
                            expected_range = f"bytes {received}-{asset.size - 1}/{asset.size}"
                            if response.headers.get("content-range") != expected_range:
                                raise UpdateError("安装包校验失败，请重新下载。")
                        for chunk in response.iter_bytes(256 * 1024):
                            received += len(chunk)
                            if received > asset.size:
                                raise UpdateError("安装包超过预期大小，请重试。")
                            output.write(chunk)
                            digest.update(chunk)
                            progress(received)
                except httpx.TransportError:
                    if received == asset.size:
                        break
                    if attempt == 3 or (not received and not last):
                        raise
                else:
                    break
        if received != asset.size or digest.hexdigest() != asset.sha256:
            raise UpdateError("安装包校验失败，请重新下载。")
        partial.replace(destination)
    except httpx.HTTPError as exc:
        raise UpdateError("安装包下载中断，请检查网络后重试。") from exc
    except (OSError, ValueError) as exc:
        raise UpdateError("无法保存安装包，请检查本机剩余空间后重试。") from exc
    finally:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass


def open_installer(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path), arguments="/CLOSEAPPLICATIONS /NORESTART")
    elif sys.platform == "darwin":
        subprocess.run(["/usr/bin/open", str(path)], check=True, timeout=15)
    else:
        raise UpdateError("当前系统不支持打开桌面安装包。")
