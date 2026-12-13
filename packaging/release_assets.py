"""Stage installers directly in Releases, without metered Actions artifact storage."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def api(method: str, path: str, body: dict | None = None):
    command = ["gh", "api", "--method", method, path]
    payload = None
    if body is not None:
        command += ["--input", "-"]
        payload = json.dumps(body)
    result = subprocess.run(command, input=payload, text=True, capture_output=True, check=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


def expected_installers(platforms: str) -> set[str]:
    names = {"ZHERON-macos-arm64.dmg", "ZHERON-macos-x86_64.dmg"}
    if platforms != "macos":
        names.add("ZHERON-ShopSync-windows-x64-setup.exe")
        if "-beta." not in os.environ.get("VERSION", "-beta."):
            names.add("ZHERON-windows-x64-setup.exe")
    return names


def find_release(base: str, tag: str) -> dict | None:
    # /releases/tags/{tag} only returns published releases. Draft builds must
    # resolve through the authenticated list, before a tag has been created.
    for page in range(1, 11):
        batch = api("GET", base + f"/releases?per_page=100&page={page}")
        found = next((item for item in batch if item["tag_name"] == tag), None)
        if found is not None:
            return found
        if len(batch) < 100:
            return None
    raise RuntimeError("Release lookup exceeded its pagination limit")


def verify_assets(release: dict, platforms: str) -> None:
    assets = {item["name"]: item for item in release["assets"]}
    expected = expected_installers(platforms)
    if not expected.issubset(assets):
        raise RuntimeError(f"Missing installers: {sorted(expected - assets.keys())}")
    for name in expected:
        item = assets[name]
        if item.get("state") != "uploaded" or item.get("size", 0) <= 0:
            raise RuntimeError(f"Incomplete installer: {name}")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", item.get("digest", "")):
            raise RuntimeError(f"Missing GitHub checksum: {name}")
        if name + ".sha256" not in assets:
            raise RuntimeError(f"Missing published checksum: {name}")


def main() -> None:
    action = sys.argv[1]
    tag = os.environ["VERSION"]
    repo = os.environ["GITHUB_REPOSITORY"]
    commit = os.environ["GITHUB_SHA"]
    if not re.fullmatch(r"v?\d+\.\d+\.\d+(?:-beta\.\d+)?", tag):
        raise RuntimeError("Expected a semantic version or a numbered beta release")
    base = f"repos/{repo}"
    if action == "prepare":
        if api("GET", base).get("visibility") != "public":
            raise RuntimeError("Free build guard: release builds must run in a public repository")
        release = find_release(base, tag)
        if release is None:
            notes = (Path(__file__).parent / "RELEASE_NOTES.md").read_text(encoding="utf-8")
            release = api("POST", base + "/releases", {
                "tag_name": tag, "target_commitish": commit, "name": f"知鹭 ZHERON {tag}",
                "body": notes, "draft": True, "prerelease": "-beta." in tag,
            })
        if not release["draft"] or release["target_commitish"] != commit:
            raise RuntimeError("Refusing to overwrite a published release or a different source commit")
        print(f"Prepared draft {tag}; installers stay unpublished until all build checks pass")
        return
    release = find_release(base, tag)
    if release is None:
        raise RuntimeError("Prepared draft release was not found")
    if not release["draft"] or release["target_commitish"] != commit:
        raise RuntimeError("Release/source guard failed")
    if action == "upload":
        names = expected_installers(os.environ.get("PLATFORMS", "all"))
        files = [p for p in Path("packaging/out").glob("ZHERON-*")
                 if p.name in names or p.suffix in {".deb", ".AppImage"}]
        if not files:
            raise RuntimeError("No installer from this platform runner")
        for path in files:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            checksum = path.with_name(path.name + ".sha256")
            checksum.write_text(f"{digest}  {path.name}\n", encoding="ascii")
            subprocess.run(["gh", "release", "upload", tag, str(path), str(checksum), "--repo", repo], check=True)
            current = api("GET", base + "/releases/" + str(release["id"]))
            asset = next(a for a in current["assets"] if a["name"] == path.name)
            if asset.get("digest") != "sha256:" + digest or asset["size"] != path.stat().st_size:
                raise RuntimeError("Uploaded installer checksum differs from the checked build")
            print(f"Verified uploaded installer: {path.name}")
    elif action == "finalize":
        verify_assets(release, os.environ.get("PLATFORMS", "all"))
        api("PATCH", base + "/releases/" + str(release["id"]), {"draft": False, "prerelease": "-beta." in tag, "make_latest": "false" if "-beta." in tag else "true"})
        print("Published " + release["html_url"])
    else:
        raise RuntimeError("Unknown release action")


if __name__ == "__main__":
    main()
