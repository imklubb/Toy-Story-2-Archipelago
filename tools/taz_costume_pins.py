#!/usr/bin/env python3
r"""taz_costume_pins.py -- the costume randomizer, in the PopTracker pack.

    py -3.13 tools\taz_costume_pins.py --pack "..\Taz Wanted\Taz-Wanted-Poptracker\Taz-Wanted-Poptracker"
    py -3.13 tools\taz_costume_pins.py --check        say what would change

Idempotent: run it as often as you like. It rewrites only the nodes it owns
and leaves everything else in the file exactly as it found it, so it composes
with `taz_tracker_gen.py`, which owns the access rules.

WHAT IT ADDS
------------
1. **A marker on the main map**, top-right of each level's thumbnail, saying
   which costume THAT LEVEL's phone booth gives this seed.

2. **A tri-state `Costume Randomizer` badge** on the Settings tab, from the
   three images Caleb drew: Off / 1 for 1 / Completely Random.

3. **The same markers in the client's own map viewer**, written into
   `worlds/tazwanted/data/taz_maps.json` from these same coordinates, so the
   two views cannot disagree about where a booth is.

WHY THE MARKER IS A DIAMOND AND NOT A PICTURE OF THE COSTUME
------------------------------------------------------------
PopTracker gives a map pin exactly three knobs -- `size`, `border_thickness`
and `shape` (`rect`, `diamond`, `trapezoid`). **A pack cannot set a pin's
colour and cannot give it an image**: the colour is computed from the
location's accessibility, and `"color"` on a location is documented as
"currently unused". The purple diamonds on the A Hat in Time pack's
`Entrances` map are painted into the map ARTWORK; the pins on top of them are
ordinary diamonds.

So the marker earns its colour instead of being told one. PopTracker builds a
pin's colour from a BITMASK of what its sections report -- 1 available,
2 unavailable, 8 checkable, empty mask means done -- which gives four states
for free:

    RED     the costume has not arrived; the client locks this booth
    BLUE    you hold the costume but cannot reach the level yet
    GREEN   both -- go and use it
    GREY    every catcher in this level is checked, so the booth no longer
            matters

`boothState` in `ap_logic.lua` decides the first three; the fourth is
autotracking clearing the section. The costume's own icon and name are one
hover away.

There is deliberately NO row of booth badges in the left panel: the map says
it already, and a second copy of the same eleven facts is a second thing that
can be wrong.

HOW ONE MARKER SHOWS ELEVEN DIFFERENT COSTUMES
----------------------------------------------
Each LEVEL gets one location with eleven sections, one per costume, ten of
which are hidden:

    "visibility_rules": [["$costumeAt|<level slug>|<costume slug>"]]
    "access_rules":     [["^$boothState|<level slug>|<costume slug>"]]

THE CARET IS LOAD-BEARING. `$rule` makes PopTracker treat the Lua return as
a COUNT; only `^$rule` makes it an AccessibilityLevel. The pack shipped `$`
and `boothState` returned 3 for BLUE, which PopTracker read as "3, which is
at least 1" -- so a costume held for an unreachable level rendered GREEN and
the blue state could never appear at all.

Per level and not per costume, because the marker has to go grey when THAT
level's catchers are done, and a location shared between ten levels could only
go grey for all of them at once.

`costumeAt` reads `costume_map` out of slot data and answers 0 for everything
when `random_costumes` is off; the marker itself hangs off `$costumeRandomized`,
so the whole feature vanishes on an unshuffled seed -- including every 1.0.1
seed, which carries no map at all.
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
import types

from taz_paths import ROOT as HERE                              # noqa: E402

MARKER_GROUP = "Costume Booths"
PIN_SIZE = 24
PIN_SHAPE = "diamond"
MAP_W, MAP_H = 1600, 1100          # main_map.png, and what map_view.py assumes

# WHERE THE MARKERS GO, in main_map.png's own pixels.
#
# Derived from the pins already in the file rather than eyeballed: every
# level's icon column sits at a known x, and the first pin of each row at a
# known y, and the thumbnail's frame is a fixed offset from both --
# `frame_right = column_x - 101`, `frame_top = first_pin_y - 27`, measured off
# the image. The marker is then inset from the right edge so it sits inside
# the frame, and shares the y of that row's Wanted Posters pin so the two line
# up. Nudge PIN_INSET if the art ever moves.
#
# The diamond is deliberately SMALLER than the 30px squares beside it: a
# marker that is not a check should not compete with the checks for
# attention.
PIN_COLUMN = {1: 567, 2: 1005, 3: 1446}
# The y of each row's TOPMOST existing pin -- the Wanted Posters one. The
# markers sit on that axis rather than on one of their own, so a row reads as
# a row.
PIN_ROW_Y = {1: 93, 2: 351, 3: 628, 4: 910}
PIN_INSET = 24          # in from the thumbnail's right edge, which is at
                        # column_x - 101
# level name -> (column, row) on the grid of thumbnails.
PIN_CELL = {
    "Zooney Tunes": (1, 1), "Ice Burg": (2, 1), "Looney Lagoon": (3, 1),
    "Samsonian Museum": (1, 2), "Looningdale's": (2, 2),
    "Bank of Samerica": (3, 2),
    "Granny Canyon": (1, 3), "Taz: Haunted": (2, 3),
    "Cartoon Strip-Mine": (3, 3),
    "Tazland A-maze-ment Park": (1, 4),
}
# Taz: Haunted's own pins are three pixels right of the rest of its column.
PIN_NUDGE = {"Taz: Haunted": (3, 0)}

# The hub is not on the grid -- it has no thumbnail, just the words "Yosemite
# Zoo Catcher" and a capture-cage icon at the foot of the map. Its booth is
# real and a seed can move what it gives, so its marker goes to the RIGHT OF
# THAT TEXT, on the text's own centre line. Measured off the image: the label
# runs x 1150..1352, and 902 puts the diamond's LEFT POINT on the middle of
# the lettering rather than on the middle of the line box -- the two are not
# the same, because the label has no descenders. The existing catcher pin at
# (1290, 961) is far enough away not to crowd it.
PIN_ABSOLUTE = {"Yosemite Zoo": (1375, 902)}

# Every level that gets a marker, in the order they read on the map.
MARKER_LEVELS = (
    sorted(PIN_CELL, key=lambda n: (PIN_CELL[n][1], PIN_CELL[n][0]))
    + list(PIN_ABSOLUTE))

# The three images Caleb drew for the Settings tab.
SETTING_IMAGES = {
    "off": "Off_Costumes.png",
    "one_for_one": "1_for_1_Costumes.png",
    "completely_random": "Random_Costumes.png",
}
SETTING_CODE = "set_random_costumes"


def slug(s):
    """The same code autotracking.lua's sl() produces."""
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def load_world():
    pkg = types.ModuleType("tazworld")
    world = os.path.join(HERE, "worlds", "tazwanted")
    pkg.__path__ = [world]
    sys.modules["tazworld"] = pkg
    for name in ("_imports", "logic"):
        spec = importlib.util.spec_from_file_location(
            "tazworld." + name, os.path.join(world, name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["tazworld." + name] = mod
        setattr(pkg, name, mod)
        spec.loader.exec_module(mod)
    return sys.modules["tazworld.logic"]


def pin_xy(level_name):
    if level_name in PIN_ABSOLUTE:
        return PIN_ABSOLUTE[level_name]
    col, row = PIN_CELL[level_name]
    dx, dy = PIN_NUDGE.get(level_name, (0, 0))
    x = PIN_COLUMN[col] - 101 - PIN_INSET + dx
    y = PIN_ROW_Y[row] + dy
    return x, y


# --------------------------------------------------------------- locations
def build_marker_node(D):
    """The whole `Costume Booths` top-level node, rebuilt from scratch.

    ONE LOCATION PER LEVEL, carrying one section per costume of which exactly
    one is ever visible. Per LEVEL and not per costume, because the marker has
    to be able to go dark when that LEVEL's catchers are all done, and a
    location shared between ten levels could only go dark for all of them at
    once.

    THE FOUR STATES, and why they are free.

    PopTracker builds a pin's colour out of a BITMASK of what its sections
    report -- 1 available, 2 unavailable, 4 sequence-break, 8 checkable -- and
    an empty mask is "done":

        state 0   #3f3f3f   grey    nothing left here
        state 1   #20ff20   green   available
        state 2   #cf1010   red     unavailable
        state 8   #3040ff   blue    checkable

    So the four states asked for are exactly four AccessibilityLevels, and
    `boothState` in ap_logic.lua returns them:

        RED     the costume has not arrived; the client locks this booth
        BLUE    you hold the costume, but cannot get into the level yet
        GREEN   both -- go and use it
        GREY    every catcher in this level is already checked, so it no
                longer matters what the booth gives

    The purple in the screenshot is state 10, checkable AND unavailable: two
    sections disagreeing. That cannot happen here, because the ten costumes
    this seed did not put at this level are cleared by autotracking.lua and a
    cleared section contributes no bits at all.
    """
    # new name -> the name its artwork was drawn under, inverted from the
    # world's own rename table so there is one list rather than two.
    LEGACY_NAMES = {new: old for old, new
                    in getattr(D, "LEGACY_COSTUME_NAMES", {}).items()}
    groups = []
    for level_name in MARKER_LEVELS:
        lslug = slug(level_name)
        x, y = pin_xy(level_name)
        sections = []
        for _lid, _cid, item in D.COSTUME_LEVELS:
            cslug = slug(item)
            # THE ARTWORK KEEPS THE NAME IT WAS DRAWN UNDER. Renaming a
            # costume is a player-facing change; renaming an asset is a
            # separate one, and doing both at once means a broken image if
            # either half is missed. Session 26 renamed Caveman to Tarzan and
            # `caveman.png` is still what the file is called.
            islug = slug(LEGACY_NAMES.get(item, item))
            sections.append({
                "name": f"{level_name} - Booth Costume: {item}",
                "item_count": 1,
                "chest_unopened_img": f"images/items/{islug}.png",
                "chest_opened_img": f"images/items/{islug}.png",
                "visibility_rules": [[f"$costumeAt|{lslug}|{cslug}"]],
                # ^$ AND NOT $. The caret is what makes PopTracker read the
                # return as an AccessibilityLevel instead of as a COUNT --
                # `doc/PACKS.md`: "Rules starting with ^ interpret the value
                # as AccessibilityLevel instead of count." Without it,
                # `boothState`'s 3 was just "a count of 3, which is >= 1",
                # so BLUE rendered green and the state was unreachable by
                # construction. See taz_tracker_gen's `boothState`, which
                # returns 6 rather than 1 for the same reason.
                "access_rules": [[f"^$boothState|{lslug}|{cslug}"]],
            })
        groups.append({
            "name": f"{level_name} - Booth Costume",
            "map_locations": [{
                "map": "main_map",
                "x": x,
                "y": y,
                "size": PIN_SIZE,
                "shape": PIN_SHAPE,
                # The whole marker disappears when the randomizer is off, so
                # an unshuffled seed -- and every 1.0.1 seed -- looks exactly
                # as it did before.
                "restrict_visibility_rules": [["$costumeRandomized"]],
            }],
            "sections": sections,
        })
    return {"name": MARKER_GROUP, "children": groups}


def patch_locations(pack, D, changes):
    path = os.path.join(pack, "locations", "locations.json")
    doc = json.load(open(path, encoding="utf-8"))
    node = build_marker_node(D)
    for i, top in enumerate(doc):
        if top.get("name") == MARKER_GROUP:
            if top == node:
                return doc, path, False
            doc[i] = node
            changes.append(f"{MARKER_GROUP}: refreshed "
                           f"({len(node['children'])} levels, "
                           f"{len(node['children'][0]['sections'])} costume "
                           f"sections each)")
            return doc, path, True
    doc.append(node)
    changes.append(f"{MARKER_GROUP}: added "
                   f"({len(node['children'])} levels, "
                   f"{len(node['children'][0]['sections'])} costume "
                   f"sections each)")
    return doc, path, True


# ------------------------------------------------------------------- items
def build_items(D):
    """The Settings badge. Nothing else -- see the module docstring."""
    out = [{
        "name": "Costume Randomizer",
        "type": "progressive",
        "codes": SETTING_CODE,
        "stages": [{"img": f"images/options/{SETTING_IMAGES[k]}",
                    "inherit_codes": True}
                   for k in ("off", "one_for_one", "completely_random")],
        "initial_stage_idx": 0,
        "allow_disabled": False,
    }]
    return out


def patch_client_maps(D, changes):
    """The SAME markers, in the client's own map viewer.

    `map_view.py` draws the same eleven maps from `data/taz_maps.json`, in
    percentages of the image rather than pixels, so the two are generated from
    one set of coordinates here rather than measured twice.
    """
    path = os.path.join(HERE, "worlds", "tazwanted", "data", "taz_maps.json")
    if not os.path.exists(path):
        changes.append(f"*** {path} not found; the client map is unchanged")
        return None, path, False
    doc = json.load(open(path, encoding="utf-8"))
    pins = doc.get("pins", {}).get("Main Map")
    if pins is None:
        changes.append("*** taz_maps.json has no 'Main Map' pins")
        return None, path, False
    want = []
    for level_name in MARKER_LEVELS:
        x, y = pin_xy(level_name)
        lid = level_id(D, level_name)
        want.append({
            "type": "costume",
            "name": f"{level_name} - Booth Costume",
            "level": lid,
            "x": round(x * 100.0 / MAP_W, 2),
            "y": round(y * 100.0 / MAP_H, 2),
        })
    keep = [p for p in pins if p.get("type") != "costume"]
    if keep + want == pins:
        return doc, path, False
    doc["pins"]["Main Map"] = keep + want
    changes.append(f"taz_maps.json: {len(want)} costume marker(s) on the "
                   f"client's Main Map")
    return doc, path, True


def level_id(D, level_name):
    """The level id for a marker's level.

    NOT D.LEVEL_NAME alone -- the hub is not in LEVELS at all, so that reads
    None and the reindeer's booth quietly vanishes. CATCHER_HUBS is where
    logic.py keeps the hub names.
    """
    for lid, nm in D.LEVELS:
        if nm == level_name:
            return lid
    for lid, nm in D.CATCHER_HUBS.items():
        if nm == level_name:
            return lid
    return None


def booth_levels(D):
    """Level names with a booth badge, in the main map's reading order."""
    return list(MARKER_LEVELS)


def patch_items(pack, D, changes):
    path = os.path.join(pack, "items", "items.json")
    doc = json.load(open(path, encoding="utf-8"))
    want = build_items(D)
    # An earlier version put a badge per booth in the left panel. It was
    # redundant with the map and has been dropped, so a pack that still has
    # them gets them taken out rather than left as orphans nothing displays.
    stale = [i for i, it in enumerate(doc)
             if str(it.get("codes", "")).startswith("booth_")]
    dirty = bool(stale)
    if stale:
        for i in reversed(stale):
            doc.pop(i)
        changes.append(f"item booth_*: removed {len(stale)} stale badge(s)")
    by_code = {it.get("codes"): i for i, it in enumerate(doc)}
    for it in want:
        i = by_code.get(it["codes"])
        if i is None:
            doc.append(it)
            changes.append(f"item {it['codes']}: added")
            dirty = True
        elif doc[i] != it:
            doc[i] = it
            changes.append(f"item {it['codes']}: refreshed")
            dirty = True
    return doc, path, dirty


# ------------------------------------------------------------------ layout
def patch_layout(pack, D, changes):
    path = os.path.join(pack, "layouts", "tracker.json")
    doc = json.load(open(path, encoding="utf-8"))
    dirty = False

    col = doc["tracker_default"]["content"][0]["content"]
    at = next((i for i, g in enumerate(col)
               if g.get("header") == "Booths"), None)
    if at is not None:
        col.pop(at)
        changes.append("layout: removed the Booths group -- the map says it")
        dirty = True

    pop = doc["settings_popup"]["content"]
    at = next((i for i, g in enumerate(pop)
               if g.get("header") == "Costumes"), None)
    grp = {
        "type": "group",
        "header": "Costumes",
        "content": {"type": "itemgrid", "item_margin": "3,3",
                    "item_size": "56", "rows": [[SETTING_CODE]]},
    }
    if at is None:
        pop.append(grp)
        changes.append("settings popup: added the Costumes group")
        dirty = True
    elif pop[at] != grp:
        pop[at] = grp
        changes.append("settings popup: refreshed the Costumes group")
        dirty = True
    return doc, path, dirty


# ------------------------------------------------------------------ images
def copy_images(pack, source, changes):
    """Put Caleb's three Settings images where items.json expects them."""
    if not source:
        return []
    dest = os.path.join(pack, "images", "options")
    os.makedirs(dest, exist_ok=True)
    done = []
    for name in SETTING_IMAGES.values():
        src = os.path.join(source, name)
        if not os.path.exists(src):
            changes.append(f"*** {name} not found in {source}")
            continue
        dst = os.path.join(dest, name)
        if os.path.exists(dst) and open(dst, "rb").read() \
                == open(src, "rb").read():
            continue
        shutil.copyfile(src, dst)
        done.append(name)
    if done:
        changes.append(f"images/options: copied {', '.join(done)}")
    return done


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pack", default=os.path.join(
        HERE, "..", "Taz Wanted", "Taz-Wanted-Poptracker",
        "Taz-Wanted-Poptracker"))
    ap.add_argument("--images", help="where the three Settings PNGs are")
    ap.add_argument("--check", action="store_true",
                    help="say what would change and write nothing")
    args = ap.parse_args()
    pack = os.path.abspath(args.pack)
    if not os.path.isdir(os.path.join(pack, "locations")):
        sys.exit(f"  {pack} does not look like the pack")
    D = load_world()

    missing = [n for n in MARKER_LEVELS if level_id(D, n) is None]
    if missing:
        sys.exit(f"  these are not level names in logic.py: {missing}")

    changes = []
    writes = []
    for fn in (patch_locations, patch_items, patch_layout):
        doc, path, dirty = fn(pack, D, changes)
        if dirty:
            writes.append((path, doc))
    doc, path, dirty = patch_client_maps(D, changes)
    if dirty:
        writes.append((path, doc))
    if not args.check:
        copy_images(pack, args.images, changes)

    print(f"\n  pack: {pack}\n")
    for c in changes:
        print("    " + c)
    if not changes:
        print("    nothing to do -- the pack is already up to date")
    if args.check:
        print("\n  --check: nothing written\n")
        return 0
    for path, doc in writes:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1, ensure_ascii=False)
            f.write("\n")
        print(f"    wrote {os.path.relpath(path, pack)}")
    if writes:
        print("\n  Now run taz_tracker_gen.py so ap_logic.lua gets "
              "`costumeAt`.\n")
    else:
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
