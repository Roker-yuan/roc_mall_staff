"""Mirror a verified public release without storing personal tokens in the repo."""
import argparse
import hashlib
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

SOURCE = "https://api.github.com/repos/Roker-yuan/roc_mall_staff"
DEST = "https://api.github.com/repos/Roker-yuan/roc_staff_downloads"
GITCODE = "https://api.gitcode.com/api/v5/repos/Roker_966/roc_mall_staff"


def auth(host, key):
    token = os.environ.get(key)
    if not token:
        result = subprocess.check_output(
            ["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n",
            text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        token = dict(line.split("=", 1) for line in result.splitlines())["password"]
    return {"Authorization": "Bearer " + token}


def call(method, url, **kwargs):
    return httpx.request(method, url, timeout=90, **kwargs).raise_for_status().json()


def digest(path):
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(source, folder):
    assets = {a["name"]: a for a in source["assets"]}
    names = {name for name in assets if re.fullmatch(
        r"ZHERON-(?:macos-(?:arm64|x86_64)\.dmg|(?:ShopSync-)?windows-x64-setup\.exe)", name)}
    if source["draft"] or not names or source["prerelease"] != ("-beta." in source["tag_name"]):
        raise ValueError("Missing published desktop packages")
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in sorted(names | {name + ".sha256" for name in names}):
        asset = assets[name]
        path = folder / name
        if not path.exists():
            # Close the downloaded file before verifying and linking it on Windows.
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                downloaded = Path(temp) / name
                with downloaded.open("wb") as out, httpx.stream("GET", asset["browser_download_url"], follow_redirects=True, timeout=90) as r:
                    r.raise_for_status()
                    for block in r.iter_bytes():
                        out.write(block)
                if digest(downloaded) != asset["digest"]:
                    raise ValueError("Invalid downloaded file: " + name)
                os.link(downloaded, path)
        if path.stat().st_size != asset["size"] or digest(path) != asset["digest"]:
            raise ValueError("Invalid source file: " + name)
        files[name] = (path, asset["digest"])
    for name in names:
        if files[name + ".sha256"][0].read_text().split() != [files[name][1][7:], name]:
            raise ValueError("Checksum file mismatch: " + name)
    return files


def matches(asset, path, expected):
    return asset.get("size") == path.stat().st_size and asset.get("digest") == expected


def upload(method, url, headers, path):
    with path.open("rb") as stream:
        response = httpx.request(method, url, headers={
            "Content-Length": str(path.stat().st_size), "Content-Type": "application/octet-stream", **headers,
        }, content=stream, timeout=300)
    if not response.is_success:
        raise RuntimeError(f"Upload failed for {path.name}: HTTP {response.status_code}")


def sync_legacy(source, files):
    headers = auth("github.com", "DOWNLOADS_TOKEN")
    tag = source["tag_name"]
    base = DEST + "/releases"
    entries = call("GET", base + "?per_page=100", headers=headers)
    release = next((x for x in entries if x["tag_name"] == tag), None)
    if release and release["prerelease"] != source["prerelease"]:
        raise ValueError("Conflicting legacy release type")
    if not release:
        release = call("POST", base, headers=headers, json={
            "tag_name": tag, "name": source["name"], "body": source["body"],
            "draft": True, "prerelease": source["prerelease"], "target_commitish": "main",
        })
    endpoint = base + "/" + str(release["id"])
    files = dict(files)
    files.update({name.replace("ZHERON-", "StaffDeck-"): data for name, data in files.items()
                  if not name.endswith(".sha256")})
    for name, (path, expected) in files.items():
        existing = next((a for a in release["assets"] if a["name"] == name), None)
        if existing:
            if not matches(existing, path, expected):
                raise ValueError("Conflicting asset: " + name)
            continue
        if not release["draft"]:
            raise ValueError("Refusing to change published release")
        print("Uploading", name, flush=True)
        url = f"https://uploads.github.com/repos/Roker-yuan/roc_staff_downloads/releases/{release['id']}/assets?name={name}"
        upload("POST", url, headers, path)
    current = call("GET", endpoint, headers=headers)
    assets = {a["name"]: a for a in current["assets"] if a["state"] == "uploaded"}
    if not all(matches(assets[name], *pair) for name, pair in files.items()):
        raise ValueError("Download channel verification failed")
    if current["draft"]:
        call("PATCH", endpoint, headers=headers, json={"draft": False, "prerelease": source["prerelease"]})
    print("Verified downloads", tag, flush=True)


def gitcode_commit(tag, headers):
    response = httpx.get(GITCODE + "/commits/" + tag, headers=headers, timeout=30)
    if response.status_code == 404:
        return None
    return response.raise_for_status().json()["sha"]


def sync_gitcode(source, files):
    headers = auth("gitcode.com", "GITCODE_TOKEN")
    tag = source["tag_name"]
    commit = source["target_commitish"]
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Expected the release's exact source commit")
    sha = gitcode_commit(tag, headers)
    if not sha:
        call("POST", GITCODE + "/sync_remote_mirror", headers=headers, json={})
        for _ in range(30):
            time.sleep(5)
            sha = gitcode_commit(tag, headers)
            if sha:
                break
    if sha != commit:
        raise ValueError("GitCode tag does not match the source commit")
    endpoint = GITCODE + "/releases/tags/" + tag
    response = httpx.get(endpoint, headers=headers, timeout=30)
    if response.status_code == 404:
        call("POST", GITCODE + "/releases", headers=headers, json={
            "tag_name": tag, "target_commitish": commit, "name": source["name"],
            "body": source["body"], "prerelease": source["prerelease"],
            "release_status": "pre" if source["prerelease"] else "latest",
        })
    else:
        response.raise_for_status()
    release = call("GET", endpoint, headers=headers)
    if release["target_commitish"] != commit or release["prerelease"] != source["prerelease"]:
        raise ValueError("Conflicting GitCode release")
    assets = {a["name"]: a for a in release["assets"]}
    expected_files = dict(files)
    for name, (path, expected) in files.items():
        if name in assets:
            if matches(assets[name], path, expected):
                continue
            # Older GitCode checksum files used LF even for Windows builds.
            if name.endswith(".sha256"):
                lf = path.read_bytes().replace(b"\r\n", b"\n")
                normalized = "sha256:" + hashlib.sha256(lf).hexdigest()
                if assets[name]["size"] == len(lf) and assets[name]["digest"] == normalized:
                    expected_files.pop(name)
                    continue
            raise ValueError("Conflicting GitCode asset: " + name)
        signed = call("GET", GITCODE + f"/releases/{tag}/upload_url",
                      params={"file_name": name}, headers=headers)
        url = httpx.URL(signed["url"])
        if url.scheme != "https" or url.host != "file.gitcode.com" or url.userinfo or url.port:
            raise ValueError("Unexpected upload URL")
        upload("PUT", url, signed["headers"], path)
    public = call("GET", endpoint)
    assets = {a["name"]: a for a in public["assets"]}
    if not all(matches(assets[name], *pair) for name, pair in expected_files.items()):
        raise ValueError("GitCode verification failed")
    print("Verified GitCode", tag, flush=True)


def publish(tag):
    # Keep cross-repository credentials in the local keychain.
    commit = subprocess.check_output(["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}"],
                                     text=True).strip()
    subprocess.run(["git", "push", "origin", "refs/tags/" + tag], check=True)
    deadline = time.monotonic() + 5400
    while time.monotonic() < deadline:
        try:
            response = httpx.get(SOURCE + "/releases/tags/" + tag, timeout=30)
        except httpx.TransportError:
            time.sleep(75)
            continue
        if response.status_code == 200:
            if response.json()["target_commitish"] != commit:
                raise ValueError("Published release differs from local tag")
            return response.json()
        if response.status_code not in (404, 502, 503, 504):
            response.raise_for_status()
        time.sleep(75)
    raise TimeoutError("Release was not published within 90 minutes")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--push", action="store_true", help="Push an existing tag and wait for GitHub builds")
    parser.add_argument("--legacy-only", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"v?\d+\.\d+\.\d+(?:-beta\.\d+)?", args.tag):
        parser.error("Expected a release tag")
    source = publish(args.tag) if args.push else call("GET", SOURCE + "/releases/tags/" + args.tag)
    if source["tag_name"] != args.tag:
        raise ValueError("Incorrect release tag")
    with tempfile.TemporaryDirectory() as tmp:
        files = prepare(source, args.cache or Path(tmp))
        sync_legacy(source, files)
        if not args.legacy_only:
            sync_gitcode(source, files)


if __name__ == "__main__":
    main()
