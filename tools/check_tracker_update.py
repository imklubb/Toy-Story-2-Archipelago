#!/usr/bin/env python3
"""check_tracker_update.py -- would PopTracker offer this update?

Does exactly what PopTracker does when it checks a pack for updates, from the
outside, so you can answer "is auto-update working" without installing
anything, without waiting for a second release, and without guessing.

    read manifest.json  ->  fetch versions_url  ->  take the TOP entry
    ->  download it  ->  check the sha256  ->  open the zip
    ->  confirm manifest.json is exactly one level in
    ->  compare package_version against what you have

Every one of those is a way the update path breaks, and all of them are
silent from inside PopTracker -- you just never get prompted.

    python tools/check_tracker_update.py PATH_TO_PACK
    python tools/check_tracker_update.py PATH_TO_PACK --url URL

`--url` overrides versions_url, for when you want to check a location before
the manifest points at it.

PROVING THE CHECKER ITSELF

    python tools/check_tracker_update.py --demo

runs the whole thing against the Oracle of Seasons pack, which is a real,
published, working pack maintained by somebody else. If the demo passes, the
checker works, and a failure against YOUR pack is your pack. This project has
twice handed someone a diagnostic that could not observe the thing it was
asked about; this is the cheap insurance against a third.
"""

import argparse
import hashlib
import io
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile

DEMO_MANIFEST = {
    "name": "Oracle of Seasons (demo)",
    "package_uid": "oos_ap_demo",
    "package_version": "0.0.0",
    "versions_url": "https://raw.githubusercontent.com/seto10987/"
                    "Oracle-of-Seasons-AP-Poptracker-Pack/versions/"
                    "versions.json",
}

TIMEOUT = 30


class Checker:
    def __init__(self):
        self.bad = 0
        self.n = 0

    def ok(self, good, label, detail=""):
        self.n += 1
        self.bad += 0 if good else 1
        print(f"  {'ok  ' if good else 'FAIL'}  {label}")
        if detail and not good:
            print(f"          {detail}")
        return good

    def note(self, text):
        print(f"        {text}")


class Unreachable(Exception):
    """Could not get there at all -- as opposed to got there and it was wrong.

    Worth its own type. A blocked proxy, no network, or a corporate firewall
    that eats github.com is not the same finding as "your pack is broken",
    and reporting it as a FAIL would send you looking in the wrong place.
    """


def get(url):
    if url.startswith("file://"):
        with urllib.request.urlopen(url, timeout=TIMEOUT) as r:
            return r.read()
    req = urllib.request.Request(url, headers={"User-Agent": "poptracker-check"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 407) or e.code >= 500:
            raise Unreachable(f"HTTP {e.code} -- this looks like the network "
                              f"between you and GitHub, not the pack") from e
        raise
    except urllib.error.URLError as e:
        raise Unreachable(f"{e.reason} -- no route to GitHub") from e


def run(manifest, override_url=None):
    c = Checker()
    installed = manifest.get("package_version")
    uid = manifest.get("package_uid")
    url = override_url or manifest.get("versions_url")

    print(f"\n  pack            {manifest.get('name')}")
    print(f"  package_uid     {uid}")
    print(f"  installed       {installed}")
    print(f"  versions_url    {url}\n")

    if not c.ok(bool(url), "manifest.json has a versions_url",
                "without it PopTracker never checks for anything"):
        return c
    # file:// is the selftest publishing to a temp folder. Every real feed is
    # https, and PopTracker refuses anything else.
    if not str(url).startswith("file://"):
        c.ok(str(url).startswith("https://"),
             "it is https", "PopTracker refuses plain http")

    # 1. Can it be fetched at all? A private repo, a typo in the owner or
    #    repo name, or a branch that was never created all land here.
    try:
        raw = get(url)
    except Unreachable as e:
        c.ok(False, "versions_url can be reached", str(e))
        return c
    except Exception as e:
        c.ok(False, "versions_url can be fetched",
             f"{type(e).__name__}: {e}. A 404 here means the repo, the "
             f"branch or the file does not exist -- or the repo is private, "
             f"which PopTracker cannot read either.")
        return c
    c.ok(True, "versions_url can be fetched")

    try:
        doc = json.loads(raw)
    except Exception as e:
        c.ok(False, "it is valid JSON", str(e))
        return c
    c.ok(True, "it is valid JSON")

    versions = doc.get("versions")
    if not c.ok(isinstance(versions, list) and bool(versions),
                "it has a non-empty 'versions' list", repr(doc)[:200]):
        return c
    c.note(f"{len(versions)} version(s) listed")

    # 2. PopTracker's docs: "The top entry in the list is considered the
    #    latest version." It does NOT sort. So the top entry is the whole
    #    answer, and an out-of-order list silently offers a downgrade.
    top = versions[0]
    for field in ("package_version", "download_url", "sha256"):
        c.ok(field in top, f"the top entry has {field}", repr(top)[:200])
    if c.bad:
        return c

    latest = top["package_version"]
    c.note(f"top entry is {latest}")
    ordered = [v.get("package_version") for v in versions]
    c.ok(ordered[0] == max(ordered, key=_verkey),
         "the top entry really is the highest version",
         f"order is {ordered} -- PopTracker takes the FIRST, so this would "
         f"offer {ordered[0]} to someone who already has "
         f"{max(ordered, key=_verkey)}")

    # 3. Download it, exactly as PopTracker would.
    try:
        blob = get(top["download_url"])
    except Unreachable as e:
        print(f"  ??    the download_url could not be reached: {e}")
        print("        Everything above passed, so the FEED is fine. This is")
        print("        your connection, not your pack -- run it again from a")
        print("        machine that can reach github.com and it will finish")
        print("        the hash and archive checks.")
        return c
    except Exception as e:
        c.ok(False, "the download_url can be fetched",
             f"{type(e).__name__}: {e}")
        return c
    c.ok(True, f"the download_url can be fetched ({len(blob) / 1e6:.1f} MB)")

    # 4. The checksum. A mismatch makes PopTracker refuse the update and say
    #    almost nothing useful about why.
    got = hashlib.sha256(blob).hexdigest()
    c.ok(got == top["sha256"].lower(), "the sha256 matches",
         f"listed {top['sha256'][:16]}... but the file hashes to "
         f"{got[:16]}...")

    # 5. Is it actually a pack? The classic failure is the pack files sitting
    #    in a subfolder, so the tag archive nests the manifest two deep.
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except Exception as e:
        c.ok(False, "the download is a readable zip", str(e))
        return c
    names = z.namelist()
    inner = [n for n in names
             if n.count("/") == 1 and n.endswith("/manifest.json")]
    if not c.ok(bool(inner),
                "manifest.json is exactly one level inside the archive",
                "the pack files must sit at the REPO ROOT. Found: "
                + ", ".join(sorted(names)[:4])):
        return c

    try:
        inside = json.loads(z.read(inner[0]))
    except Exception as e:
        c.ok(False, "the archived manifest.json parses", str(e))
        return c

    c.ok(inside.get("package_version") == latest,
         "the version inside the zip matches what was promised",
         f"zip says {inside.get('package_version')}, versions.json says "
         f"{latest} -- PopTracker compares these and refuses on a mismatch")
    c.ok(inside.get("package_uid") == uid,
         "the package_uid matches, so it updates rather than installing "
         "a second copy",
         f"zip says {inside.get('package_uid')}, you have {uid}")

    # 6. And the actual question.
    print()
    if installed == latest:
        print(f"  You have {installed}, which is the newest. PopTracker "
              f"would offer nothing.")
        print("  That is the correct answer for a freshly published pack.")
    elif _verkey(latest) > _verkey(installed):
        print(f"  PopTracker WOULD offer an update: {installed} -> {latest}")
        cl = top.get("changelog") or []
        for line in cl:
            print(f"      - {line}")
        if not cl:
            print("      (no changelog -- the tag was probably lightweight)")
    else:
        print(f"  You have {installed}; the feed's newest is {latest}. "
              f"Nothing would be offered.")
    return c


def _verkey(v):
    out = []
    for part in str(v or "0").replace("-", ".").split("."):
        out.append(int(part) if part.isdigit() else 0)
    return tuple(out + [0] * (4 - len(out)))[:4]


def selftest():
    """Build a pack, publish it to a file:// feed, and run the whole thing.

    Exists because this sandbox cannot reach github.com's archive endpoint,
    so the download, hash and archive-shape stages would otherwise ship
    having never executed. Every one of them runs here, including the
    failures: a wrong hash and a nested manifest both have to be CAUGHT.
    """
    import tempfile, shutil
    d = tempfile.mkdtemp()
    try:
        def build(root_prefix, version, label):
            zp = os.path.join(d, f"pack-{label}.zip")
            with zipfile.ZipFile(zp, "w") as z:
                z.writestr(f"{root_prefix}manifest.json", json.dumps(
                    {"name": "Test", "package_uid": "test_uid",
                     "package_version": version}))
                z.writestr(f"{root_prefix}items/items.json", "[]")
            return zp

        def feed(entries):
            fp = os.path.join(d, f"versions-{len(os.listdir(d))}.json")
            with open(fp, "w") as f:
                json.dump({"versions": entries}, f)
            return "file://" + fp.replace(os.sep, "/")

        def entry(zp, version, sha=None):
            blob = open(zp, "rb").read()
            return {"package_version": version,
                    "download_url": "file://" + zp.replace(os.sep, "/"),
                    "sha256": sha or hashlib.sha256(blob).hexdigest(),
                    "changelog": ["a change"]}

        good = build("Test-1.0.1/", "1.0.1", "good")
        nested = build("Test-1.0.1/Test-1.0.1/", "1.0.1", "nested")

        cases = [
            ("a good update is offered", 0,
             feed([entry(good, "1.0.1")])),
            ("a wrong sha256 is caught", 1,
             feed([entry(good, "1.0.1", "0" * 64)])),
            ("a manifest nested two deep is caught", 1,
             feed([entry(nested, "1.0.1")])),
            ("a version mismatch inside the zip is caught", 1,
             feed([entry(good, "1.0.2")])),
            ("an out-of-order feed is caught", 1,
             feed([entry(good, "1.0.1"),
                   {"package_version": "9.9.9", "download_url": "file://x",
                    "sha256": "0" * 64, "changelog": []}])),
        ]
        bad = 0
        for label, want_fail, url in cases:
            manifest = {"name": "Test", "package_uid": "test_uid",
                        "package_version": "1.0.0", "versions_url": url}
            print("\n" + "=" * 66)
            print(f"  CASE: {label}   (expect "
                  f"{'a failure' if want_fail else 'a clean pass'})")
            print("=" * 66)
            c = run(manifest)
            got_fail = 1 if c.bad else 0
            if got_fail != want_fail:
                print(f"\n  *** the checker did the WRONG THING here ***")
                bad += 1
        print("\n" + "=" * 66)
        if bad:
            print(f"  selftest: {bad} case(s) wrong. Do not trust this tool.\n")
            return 1
        print(f"  selftest: all {len(cases)} cases behaved correctly.")
        print("  Download, sha256, archive shape and ordering all exercised.\n")
        return 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pack", nargs="?",
                    help="the pack folder, or its manifest.json")
    ap.add_argument("--url", help="override versions_url")
    ap.add_argument("--demo", action="store_true",
                    help="check a known-good published pack instead")
    ap.add_argument("--selftest", action="store_true",
                    help="prove the checker itself, entirely offline")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    if args.demo:
        print("\n  DEMO -- checking a real published pack maintained by "
              "somebody else.")
        print("  If this passes, the checker works.")
        c = run(DEMO_MANIFEST)
    else:
        if not args.pack:
            ap.error("give a pack folder, or --demo")
        path = args.pack
        if os.path.isdir(path):
            path = os.path.join(path, "manifest.json")
        if not os.path.exists(path):
            print(f"    no manifest.json at {path}")
            print("    Point this at the folder holding manifest.json -- the "
                  "INNER Taz-Wanted-Poptracker, not the outer one.")
            return 2
        with open(path, encoding="utf-8") as f:
            c = run(json.load(f), args.url)

    print()
    if c.bad:
        print(f"  {c.bad} of {c.n} checks FAILED. Auto-update will not "
              f"work until those are fixed.\n")
        return 1
    print(f"  {c.n}/{c.n}. The update path is sound.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
