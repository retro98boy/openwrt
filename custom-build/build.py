#!/usr/bin/env python3
"""Run the full build or compile the current configuration without changing feeds."""

import argparse
from contextlib import contextmanager
import os
import shutil
import subprocess
import sys

from configure import ROOT, check_target, configure, differences, load_settings, parse_config, selections
from release import collect, patterns


def feeds():
    for action in ("update", "install"):
        subprocess.run(["./scripts/feeds", action, "-a"], check=True)


def build(target, spec, requested, jobs, full, fresh):
    config = ROOT / ".config"
    if fresh and any((ROOT / name).exists() for name in (".config", "build_dir", "bin")):
        raise ValueError("CI builds require a fresh checkout")
    if not full:
        if not config.is_file():
            raise ValueError("Run configure first")
        current = parse_config(config.read_text())
        check_target(current, target, spec, allow_subset=True)

    info = ROOT / "output" / target / "build-info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "release-files.json").unlink(missing_ok=True)
    if full:
        patterns(target, spec)
        feeds()
        configure(target, spec, requested)
    else:
        (ROOT / "tmp/.profiles.json").unlink(missing_ok=True)
        for change in differences(current, requested):
            print("Local override:", change)
        shutil.copyfile(config, info / "config.full")

    logs = ROOT / "output" / target / "logs" / "packages"
    flags = ["V=s", f"-j{jobs}", "BUILD_LOG=1", f"BUILD_LOG_DIR={logs}"]
    subprocess.run(["make", "download", *flags], check=True)
    subprocess.run(["make", *flags], check=True)
    if full:
        collect(target, spec)


@contextmanager
def build_log(target):
    logs = ROOT / "output" / target / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with subprocess.Popen(["tee", logs / "build.log"], stdin=subprocess.PIPE) as tee:
        out, err = os.dup(1), os.dup(2)
        try:
            os.dup2(tee.stdin.fileno(), 1)
            os.dup2(tee.stdin.fileno(), 2)
            yield
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(out, 1)
            os.dup2(err, 2)
            os.close(out)
            os.close(err)
    if tee.returncode:
        raise SystemExit(tee.returncode)


def main():
    os.chdir(ROOT)
    groups, targets = load_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["feeds", "build", "compile"])
    parser.add_argument("target", choices=targets, nargs="?")
    parser.add_argument("--jobs", type=int, default=len(os.sched_getaffinity(0)))
    parser.add_argument("--fresh", action="store_true", help="Require a fresh checkout for build")
    args = parser.parse_args()
    if args.fresh and args.command != "build":
        parser.error("--fresh is only valid with build")
    if args.command == "feeds":
        feeds()
        return
    if not args.target or args.jobs < 1:
        parser.error("Supply a target and a positive job count")
    spec = targets[args.target]
    requested = selections(groups, args.target, spec)
    with build_log(args.target):
        try:
            build(args.target, spec, requested, args.jobs, args.command == "build", args.fresh)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            print(error, file=sys.stderr)
            raise SystemExit(getattr(error, "returncode", 1)) from error


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
