#!/usr/bin/env python3
"""Collect selected firmware assets, verify an entire release or publish a prerelease."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from configure import ROOT, load_settings, names


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def revision(directory):
    return subprocess.check_output(["git", "-C", directory, "rev-parse", "HEAD"], text=True).strip()


def source_dirty():
    return bool(subprocess.check_output(["git", "-C", ROOT, "status", "--porcelain"]))


def patterns(target, spec):
    release = spec.get("release", {})
    if not isinstance(release, dict) or release.keys() - {"images", "files"}:
        raise ValueError(f"{target}: invalid release table")
    result = []
    for section in ("images", "files"):
        for item in names(release, section):
            path = Path(item)
            if path.is_absolute() or ".." in path.parts or not path.name:
                raise ValueError(f"Invalid release path: {item}")
            if section == "images":
                path = Path("bin/targets") / target / path
            result.append(path)
    if not result:
        raise ValueError(f"No release files configured for {target}")
    return result


def check_file(path, root):
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Invalid file or path outside {root}: {path}")
    if not 0 < path.stat().st_size < 2 * 1024**3:
        raise ValueError(f"Invalid release asset size: {path.name}")


def collect(target, spec):
    output = ROOT / "bin/targets" / target
    dest = ROOT / "output" / target
    info = dest / "build-info"
    info.mkdir(parents=True, exist_ok=True)
    receipt = info / "release-files.json"
    receipt.unlink(missing_ok=True)
    metadata = json.loads((output / "profiles.json").read_text())
    commit = revision(ROOT)
    if metadata.get("target") != target:
        raise ValueError(f"Expected {target} in profiles.json, got {metadata.get('target')}")
    if metadata.get("git_commit") != commit:
        raise ValueError(f"{target}: missing or mismatched source commit in profiles.json")
    images = {}
    for device in spec["devices"]:
        entries = metadata["profiles"].get(device, {}).get("images")
        if not entries:
            raise ValueError(f"No firmware images found for {device}")
        images.update({image["name"]: image["sha256"] for image in entries})
    checksums = {}
    for line in (output / "sha256sums").read_text().splitlines():
        if not line.strip():
            continue
        digest, filename = line.split(maxsplit=1)
        checksums[filename.removeprefix("*").removeprefix("./")] = digest

    receipts = []
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        staged = Path(temp) / "release"
        staged.mkdir()
        for pattern in patterns(target, spec):
            matches = list(ROOT.glob(str(pattern)))
            if len(matches) != 1:
                raise ValueError(f"Expected exactly one match for {pattern}, got {len(matches)}")
            source = matches[0]
            check_file(source, ROOT)
            asset = staged / source.name
            if asset.exists():
                raise ValueError(f"Duplicate release asset: {source.name}")
            shutil.copyfile(source, asset)
            digest = sha256(asset)
            if source.is_relative_to(output):
                relative = str(source.relative_to(output))
                for index in (images, checksums):
                    if relative in index and index[relative] != digest:
                        raise ValueError(f"Image checksum mismatch: {source.name}")
                if relative not in images and relative not in checksums:
                    raise ValueError(f"Missing image checksum: {source.name}")
            receipts.append({"source": str(source.relative_to(ROOT)), "name": source.name, "sha256": digest})

        for name in ("profiles.json", "config.buildinfo", "feeds.buildinfo", "version.buildinfo", "sha256sums"):
            shutil.copyfile(output / name, info / name)
        for old in info.glob("*.manifest"):
            old.unlink()
        for manifest in output.glob("*.manifest"):
            shutil.copyfile(manifest, info / manifest.name)
        feeds = {feed.name: revision(feed) for feed in sorted((ROOT / "feeds").iterdir())
                 if (feed / ".git").exists()}
        write_json(info / "feeds.lock.json", feeds)
        dirty = source_dirty()
        if dirty:
            print(f"Warning: {target} collected with uncommitted changes. HEAD may not match the firmware.",
                  file=sys.stderr)
        write_json(info / "build.json", {"target": target, "source_commit": commit, "source_dirty": dirty})
        release = dest / "release"
        if release.exists():
            release.rename(Path(temp) / "previous")
        staged.rename(release)
        write_json(receipt, receipts)
    print(f"Collected {len(receipts)} asset(s) in {release.relative_to(ROOT)}")


def verify(targets, artifacts=None):
    commit = revision(ROOT)
    if artifacts is None and source_dirty():
        print("Warning: uncommitted changes in the current checkout are not part of the release tag.",
              file=sys.stderr)
    assets = {}
    for target, spec in targets.items():
        base = (artifacts / ("firmware-" + target.replace("/", "-")) if artifacts
                else ROOT / "output" / target)
        info = base / "build-info"
        build = json.loads((info / "build.json").read_text())
        if build["target"] != target or build["source_commit"] != commit:
            raise ValueError(f"Wrong target or source commit for {target}")
        if build.get("source_dirty"):
            print(f"Warning: {target} was collected with uncommitted changes. Rebuild from a clean checkout "
                  "before publishing.", file=sys.stderr)
        files = json.loads((info / "release-files.json").read_text())
        expected = patterns(target, spec)
        if len(files) != len(expected):
            raise ValueError(f"Unexpected asset count for {target}")
        for pattern, item in zip(expected, files):
            source = Path(item["source"])
            name = item["name"]
            if (len(source.parts) != len(pattern.parts) or not source.match(str(pattern))
                    or source.name != name or name in assets):
                raise ValueError(f"Unexpected or duplicate asset: {name}")
            asset = base / "release" / name
            check_file(asset, base / "release")
            if sha256(asset) != item["sha256"]:
                raise ValueError(f"Release checksum mismatch: {name}")
            assets[name] = asset
        if {p.name for p in (base / "release").iterdir()} != {item["name"] for item in files}:
            raise ValueError(f"Unlisted assets in {base}")
    print(f"Verified {len(assets)} assets for {commit}")
    return commit, assets


def publish(targets, commit, assets):
    tag = datetime.now(timezone.utc).strftime("%Y.%m.%d.%H%M%S") + "+git" + commit[:12]
    notes = [f"Built from {commit}.", ""]
    for target, spec in targets.items():
        notes.append(f"- {target} ({', '.join(spec['devices'])})")
    if "GITHUB_RUN_ID" in os.environ:
        run = "{GITHUB_SERVER_URL}/{GITHUB_REPOSITORY}/actions/runs/{GITHUB_RUN_ID}".format_map(os.environ)
        notes.extend(["", f"[Build logs and configurations]({run})"])
    gh = ["gh", "release"]
    subprocess.run([*gh, "create", tag, "--target", commit, "--title", tag, "--draft",
                    "--prerelease", "--notes", "\n".join(notes)], check=True)
    subprocess.run([*gh, "upload", tag, *assets.values()], check=True)
    remote = json.loads(subprocess.check_output([*gh, "view", tag, "--json", "assets"]))
    if {a["name"]: a["size"] for a in remote["assets"]} != {k: v.stat().st_size for k, v in assets.items()}:
        raise ValueError(f"Uploaded files do not match. Left {tag} as a draft.")
    subprocess.run([*gh, "edit", tag, "--draft=false", "--prerelease"], check=True)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            print(f"Published {tag} ({len(assets)} files)", file=summary)


def main():
    _, targets = load_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("collect").add_argument("target", choices=targets)
    for name in ("verify", "publish"):
        commands.add_parser(name).add_argument("--artifacts", type=Path, help="Downloaded Actions artifacts")
    args = parser.parse_args()
    if args.command == "collect":
        collect(args.target, targets[args.target])
    else:
        commit, assets = verify(targets, args.artifacts)
        if args.command == "publish":
            publish(targets, commit, assets)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
