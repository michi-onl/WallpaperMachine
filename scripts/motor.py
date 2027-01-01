#!/usr/bin/env python3
"""Keep WallpaperMotor, a personal build of WallpaperMachine, on upstream's newest release.

    python3 scripts/motor.py update     # release + identity + branches -> merge, test, build
    python3 scripts/motor.py install    # sign that build, replace the installed app and open it

`update` rebuilds the `wallpapermotor` branch from the release tag, `wallpapermotor-identity`
(name, bundle IDs, this script) and the branches in scripts/motor_branches.txt. Nothing is
committed on `wallpapermotor` by hand: the next update would drop it. The branch only moves when
the merge, the tests and the build pass; its last state stays as `wallpapermotor-previous`.
`install` quits the running copy, and the first time backs up the library and copies the settings.
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

from lib.paths import ROOT, app_bundle

LATEST = "https://github.com/MMFoundation/WallpaperMachine/releases/latest"
UPSTREAM = "https://github.com/MMFoundation/WallpaperMachine.git"
PRODUCT = "wallpapermotor"
IDENTITY = "wallpapermotor-identity"
BRANCHES = "scripts/motor_branches.txt"
BUILT = "motor.built"
OLD_DOMAIN, DOMAIN = "app.wallpapermachine", "onl.michi.wallpapermotor"
INSTALLED = Path("/Applications/WallpaperMotor.app")
RUNNING = r"^/Applications/Wallpaper(Machine|Motor)\.app/Contents/MacOS/WallpaperMachine"
SUPPORT = Path.home() / "Library/Application Support/WallpaperMachine"
BACKUP = SUPPORT.with_name("WallpaperMachine-before-WallpaperMotor")


class MotorError(Exception):
    """The update or installation stopped; the message says what to do."""


def git(*arguments, root=ROOT, check=True):
    done = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True)
    if check and done.returncode:
        raise MotorError(f"git {' '.join(arguments)}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout.strip() if check else done


def run(*command):
    print("→", *command, flush=True)
    if subprocess.run(list(map(str, command)), cwd=ROOT).returncode:
        raise MotorError(f"{' '.join(map(str, command))} failed")


def latest_release():
    with urllib.request.urlopen(LATEST, timeout=30) as response:
        tag = response.geturl().rsplit("/", 1)[-1]
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise MotorError(f"Unexpected release tag: {tag!r}")
    return tag


def fetch_tag(tag):
    # Without the user's settings: a rewrite of GitHub URLs to SSH would wait for a key in the scheduled job.
    environment = os.environ | {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
    try:
        done = subprocess.run(["git", "-C", str(ROOT), "fetch", "--quiet", "--no-tags", UPSTREAM, f"refs/tags/{tag}:refs/tags/{tag}"],
                              env=environment, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise MotorError(f"Fetching {tag} took over five minutes.") from None
    if done.returncode:
        raise MotorError(f"Could not fetch {tag}: {done.stderr.strip()}")


def branches(root=ROOT):
    lines = git("show", f"{IDENTITY}:{BRANCHES}", root=root).splitlines()
    return [IDENTITY, *(line.strip() for line in lines if line.strip() and not line.startswith("#"))]


def merge(tag, names, root=ROOT):
    """Check out `tag` and merge `names`; returns the branches that added nothing."""
    empty = []
    git("checkout", "--quiet", "--detach", tag, root=root)
    for name in names:
        before = git("rev-parse", "HEAD^{tree}", root=root)
        done = git("-c", "rerere.enabled=true", "-c", "rerere.autoupdate=true", "merge", "--no-ff", "--quiet",
                   "-m", f"Merge {name}", name, root=root, check=False)
        if done.returncode:
            conflicts = git("diff", "--name-only", "--diff-filter=U", root=root)
            merging = git("rev-parse", "--verify", "--quiet", "MERGE_HEAD", root=root, check=False).returncode == 0
            if conflicts or not merging:
                base = git("rev-parse", "--short", "HEAD", root=root)
                git("merge", "--abort", root=root, check=False)
                raise MotorError(
                    f"{name} does not merge onto {tag}: {' '.join(conflicts.split()) or done.stderr.strip()}\n"
                    f"If {tag} already contains it, remove it from {BRANCHES} on {IDENTITY}. Otherwise resolve it once; "
                    f"git remembers the result for the next update:\n  git config rerere.enabled true\n"
                    f"  git checkout --detach {base} && git merge {name}\n  (fix, git add, git commit)\n  git checkout {PRODUCT}")
            git("commit", "--quiet", "--no-edit", root=root)
        if git("rev-parse", "HEAD^{tree}", root=root) == before:
            empty.append(name)
    return empty


def update():
    if git("status", "--porcelain"):
        raise MotorError(f"{ROOT} has uncommitted changes; commit them on their own branch first.")
    tag = latest_release()
    fetch_tag(tag)
    names = branches()
    wanted = " ".join(git("rev-parse", "--short=12", f"{name}^{{commit}}") for name in [tag, *names])
    built = git("config", "--get", BUILT, check=False).stdout.strip()
    if built == wanted:
        print(f"Up to date with {tag}.")
        return None
    start = git("symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.strip() or git("rev-parse", "HEAD")
    git("config", "--unset-all", BUILT, check=False)
    try:
        empty = merge(tag, names)
        run("xcodegen", "generate", "--quiet")
        if git("status", "--porcelain", "--", "WallpaperMachine.xcodeproj"):
            git("commit", "--quiet", "-m", "Regenerate the Xcode project", "--", "WallpaperMachine.xcodeproj")
        run(sys.executable, "scripts/test.py")
        # Packaging changes the built app in place, so the next one starts without it.
        products = app_bundle("Release").parent
        shutil.rmtree(app_bundle("Release"), ignore_errors=True)
        for image in products.glob("*.dmg*"):
            image.unlink()
        run(sys.executable, "scripts/build.py", "--configuration", "Release")
        run(sys.executable, "scripts/package.py", "--configuration", "Release", "--check")
    except BaseException:
        git("checkout", "--quiet", "--force", start)
        raise
    if git("rev-parse", "--verify", "--quiet", PRODUCT, check=False).returncode == 0:
        git("branch", "--force", f"{PRODUCT}-previous", PRODUCT)
    git("checkout", "--quiet", "-B", PRODUCT)
    git("config", BUILT, wanted)
    for name in empty:
        print(f"{tag} already contains {name}; remove it from {BRANCHES} on {IDENTITY}.")
    return f"{tag} is built. Install it: python3 {ROOT}/scripts/motor.py install"


def quit_running():
    def pids():
        return [int(pid) for pid in subprocess.run(["pgrep", "-f", RUNNING], capture_output=True, text=True).stdout.split()]
    for pid in pids():
        os.kill(pid, signal.SIGTERM)  # The app turns it into an ordinary quit.
    for _ in range(120):
        if not pids():
            return
        time.sleep(0.5)
    raise MotorError("The running app did not quit within a minute; quit it and run install again.")


def adopt_data():
    """First installation: keep a copy of the library, and start with the official app's settings."""
    if INSTALLED.exists() or BACKUP.exists() or not SUPPORT.exists():
        return
    staging = BACKUP.with_name(BACKUP.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    run("cp", "-Rcp", SUPPORT, staging)  # APFS clone: takes no space until files change.
    settings = staging / f"{OLD_DOMAIN}.plist"
    run("defaults", "export", OLD_DOMAIN, settings)
    run("defaults", "import", DOMAIN, settings)
    staging.rename(BACKUP)
    print(f"Backed up the library and settings to {BACKUP}")


def install():
    if not git("config", "--get", BUILT, check=False).stdout.strip():
        raise MotorError("There is no finished build; run update first.")
    app = app_bundle("Release")
    if not list(app.parent.glob("*.dmg.sha256")):  # package.py writes it last.
        try:
            run(sys.executable, "scripts/package.py", "--configuration", "Release", "--sign-identity", "Apple Development")
        except MotorError:
            git("config", "--unset-all", BUILT, check=False)
            raise MotorError("Packaging failed and left the build half signed; run update again, then install.") from None
    quit_running()
    adopt_data()
    staging, old = INSTALLED.with_suffix(".new"), INSTALLED.with_suffix(".old")
    for leftover in (staging, old):
        shutil.rmtree(leftover, ignore_errors=True)
    run("ditto", app, staging)
    if INSTALLED.exists():
        INSTALLED.rename(old)
    staging.rename(INSTALLED)
    shutil.rmtree(old, ignore_errors=True)
    run("open", INSTALLED)
    return f"Installed {INSTALLED}"


def notify(message):
    subprocess.run(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "WallpaperMotor"',
                    "-e", "end run", message], check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["update", "install"])
    parser.add_argument("--notify", action="store_true", help="Also show the result as a notification (the scheduled job).")
    args = parser.parse_args()
    try:
        message = {"update": update, "install": install}[args.command]()
    except (MotorError, OSError) as error:
        print(error, file=sys.stderr)
        if args.notify:
            notify(f"{args.command} failed: {str(error).splitlines()[0]}")
        return 1
    if message:
        print(message)
        if args.notify:
            notify(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
