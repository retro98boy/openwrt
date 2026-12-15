#!/usr/bin/env python3
"""Generate an OpenWrt configuration from an official snapshot and TOML selections."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib


ROOT = Path(__file__).resolve().parents[1]
STATES = {"enable": "y", "module": "m", "disable": "n"}
OPTIONS = {*STATES, "config"}
TARGET_FIELDS = OPTIONS | {"devices", "groups", "keep_official_profiles", "release"}


def names(table, key):
    items = table.get(key, [])
    if not isinstance(items, list) or not all(isinstance(s, str) and s for s in items):
        raise ValueError(f"{key} must be a list of non-empty strings")
    return items


def kvalue(value):
    if isinstance(value, bool):
        return "y" if value else "n"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and not any(ord(c) < 32 for c in value):
        return json.dumps(value, ensure_ascii=False)
    if value == {"tristate": "m"}:
        return "m"
    raise ValueError(f"Unsupported Kconfig value: {value!r}")


def layer(table, source):
    values = {}
    for field, state in STATES.items():
        for pkg in names(table, field):
            if not re.fullmatch(r"[\w.+-]+", pkg) or pkg.startswith(("CONFIG_", "PACKAGE_")):
                raise ValueError(f"{source}: invalid package name {pkg!r}")
            symbol = "PACKAGE_" + pkg
            if symbol in values and values[symbol][0] != state:
                raise ValueError(f"{source}: conflicting selections for {pkg}")
            values[symbol] = (state, source)
    config = table.get("config", {})
    if not isinstance(config, dict):
        raise ValueError(f"{source}.config must be a table")
    for symbol, value in config.items():
        if not re.fullmatch(r"[\w.+-]+", symbol) or symbol.startswith(("CONFIG_", "PACKAGE_")):
            raise ValueError(f"{source}: invalid config key {symbol!r}")
        if symbol.startswith("TARGET_DEVICE_") or symbol in {
                "TARGET_BOARD", "TARGET_SUBTARGET", "TARGET_MULTI_PROFILE", "TARGET_ALL_PROFILES"}:
            raise ValueError(f"{source}: select profiles through devices")
        values[symbol] = (kvalue(value), source)
    return values


def load_settings(directory=ROOT / "custom-build"):
    groups = tomllib.loads((directory / "packages.toml").read_text())
    targets = {}
    for name, table in groups.items():
        if not isinstance(table, dict) or table.keys() - OPTIONS:
            raise ValueError(f"Invalid package group {name}")
        layer(table, name)
    for board, entries in tomllib.loads((directory / "targets.toml").read_text()).items():
        if not isinstance(entries, dict):
            raise ValueError(f"Invalid board {board}")
        for sub, spec in entries.items():
            target = f"{board}/{sub}"
            if not re.fullmatch(r"[\w-]+/[\w-]+", target) or not isinstance(spec, dict):
                raise ValueError(f"Invalid target {target}")
            if spec.keys() - TARGET_FIELDS:
                raise ValueError(f"{target}: unknown fields {spec.keys() - TARGET_FIELDS}")
            devices = names(spec, "devices")
            if not devices or len(set(devices)) != len(devices) or not all(
                    re.fullmatch(r"[\w.+-]+", device) for device in devices):
                raise ValueError(f"{target}: invalid or duplicate devices")
            if not isinstance(spec.get("keep_official_profiles", False), bool):
                raise ValueError(f"{target}: keep_official_profiles must be boolean")
            unknown = set(names(spec, "groups")) - groups.keys()
            if unknown:
                raise ValueError(f"{target}: unknown groups {sorted(unknown)}")
            layer(spec, target)
            targets[target] = spec
    if not targets:
        raise ValueError("No targets configured")
    return groups, targets


def selections(groups, target, spec, extra=(), cli=None):
    values = {}
    for name in dict.fromkeys(spec.get("groups", [])):
        values.update(layer(groups[name], name))
    values.update(layer(spec, target))
    for name in dict.fromkeys(extra):
        if name not in groups:
            raise ValueError(f"Unknown group: {name}")
        if name not in spec.get("groups", []):
            values.update(layer(groups[name], name))
    values.update(layer(cli or {}, "CLI"))
    return values


def parse_config(text):
    values = {}
    for line in text.splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            key, value = line[7:].split("=", 1)
            values[key] = value
        elif line.startswith("# CONFIG_") and line.endswith(" is not set"):
            values[line.removeprefix("# CONFIG_").removesuffix(" is not set")] = "n"
        elif line.strip() and not line.startswith("#"):
            raise ValueError(f"Invalid configuration line: {line[:120]}")
    return values


def check_target(config, target, spec=None, *, allow_subset=False):
    board, sub = target.split("/")
    prefix = f"{board}_{sub}"
    if any(config.get(key) != "y" for key in ("TARGET_" + board, "TARGET_" + prefix)):
        raise ValueError(f"Expected configuration for {target}")
    if spec is None:
        return
    multi = config.get("TARGET_MULTI_PROFILE") == "y"
    start = ("TARGET_DEVICE_" if multi else "TARGET_") + prefix + "_DEVICE_"
    actual = {key[len(start):] for key, value in config.items() if key.startswith(start) and value == "y"}
    expected = set(spec["devices"])
    if allow_subset and actual and actual <= expected:
        return
    if expected - actual or (not spec.get("keep_official_profiles") and actual != expected):
        raise ValueError(f"{target}: expected devices {sorted(expected)}, got {sorted(actual)}")


def seed_config(official, target, spec, values):
    config = parse_config(official)
    check_target(config, target)
    for key in values:
        if key.startswith("TARGET_") and key[7:8].islower():
            raise ValueError(f"CONFIG_{key}: select the platform through the target name")
    if not spec.get("keep_official_profiles"):
        single = "TARGET_" + target.replace("/", "_") + "_DEVICE_"
        config = {k: v for k, v in config.items() if not k.startswith(("TARGET_DEVICE_", single))}
        config.update(TARGET_MULTI_PROFILE="y", TARGET_ALL_PROFILES="n")
        for device in spec["devices"]:
            config[f"TARGET_DEVICE_{target.replace('/', '_')}_DEVICE_{device}"] = "y"
    config.update({key: value for key, (value, _) in values.items()})
    return "".join(f"# CONFIG_{k} is not set\n" if v == "n" else f"CONFIG_{k}={v}\n"
                   for k, v in config.items())


def differences(config, values, unknown=()):
    for key, (expected, source) in values.items():
        actual = "unknown symbol" if key in unknown else config.get(key, "n")
        if actual != expected:
            yield f"CONFIG_{key}: expected {expected}, got {actual} ({source})"


def configure(target, spec, values, baseline=None):
    current = ROOT / ".config"
    if not (ROOT / "package/feeds").is_dir():
        raise ValueError("Install feeds first (make -f custom-build/docker-run.mk feeds)")
    info = ROOT / "output" / target / "build-info"
    info.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        path = Path(tmp)
        official = path / "config.official"
        if baseline:
            shutil.copyfile(baseline, official)
        else:
            url = f"https://downloads.openwrt.org/snapshots/targets/{target}/config.buildinfo"
            subprocess.run(["wget", "-nv", "-t", "3", "-T", "30", "-O", official, url], check=True)
        seed = seed_config(official.read_text(), target, spec, values)
        (path / "config.seed").write_text(seed)
        previous = [p for p in ROOT.glob(".config*") if p.is_file() or p.is_symlink()]
        try:
            # Move old configs out of the tree until defconfig has been verified.
            for item in previous:
                item.replace(path / item.name)
            current.write_text(seed)
            result = subprocess.run(["make", "defconfig"], cwd=ROOT,
                                    env=dict(os.environ, KCONFIG_WARN_UNKNOWN_SYMBOLS="1"),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            print(result.stdout, end="")
            result.check_returncode()
            config = parse_config(current.read_text())
            check_target(config, target, spec)
            unknown = set(re.findall(r"unknown symbol: (\S+)", result.stdout))
            errors = list(differences(config, values, unknown))
            if errors:
                raise ValueError("Configuration changed after defconfig:\n" + "\n".join(errors))
            # OpenWrt merges cached profiles for the same revision across targets.
            (ROOT / "tmp/.profiles.json").unlink(missing_ok=True)
            for name in ("config.official", "config.seed"):
                (path / name).replace(info / name)
            shutil.copyfile(current, info / "config.full")
        except BaseException:
            for item in (current, ROOT / ".config.old"):
                if item not in previous:
                    item.unlink(missing_ok=True)
            for saved in path.glob(".config*"):
                saved.replace(ROOT / saved.name)
            raise
    print(f"Configured {target} ({len(values)} explicit options)")


def main():
    groups, targets = load_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", choices=targets)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--baseline", type=Path, help="Use a saved official config.buildinfo")
    for key in (*STATES, "group"):
        parser.add_argument("--" + key, action="append", default=[])
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help='Use a TOML value, e.g. TARGET_ROOTFS_PARTSIZE=1024 or \'VERSION_DIST="MyWrt"\'')
    args = parser.parse_args()
    if args.list:
        print(*targets, sep="\n")
        return
    if not args.target:
        parser.error("specify a target or --list")
    cli = {key: getattr(args, key) for key in STATES}
    cli["config"] = {}
    for entry in args.set:
        symbol, sep, raw = entry.partition("=")
        if not sep or symbol in cli["config"]:
            parser.error(f"Expected a unique KEY=VALUE, got {entry!r}")
        try:
            cli["config"][symbol] = tomllib.loads("value=" + raw)["value"]
        except tomllib.TOMLDecodeError:
            parser.error(f'--set {symbol} needs a TOML value. Quote strings like --set \'{symbol}="MyWrt"\'')
    spec = targets[args.target]
    values = selections(groups, args.target, spec, args.group, cli)
    configure(args.target, spec, values, args.baseline)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
