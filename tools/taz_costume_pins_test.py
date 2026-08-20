#!/usr/bin/env python3
r"""taz_costume_pins_test.py -- check the costume side of the PopTracker pack.

    py -3.13 tools\taz_costume_pins_test.py --pack "..\Taz Wanted\Taz-Wanted-Poptracker\Taz-Wanted-Poptracker"

Offline. Everything except the Lua half runs anywhere; the Lua half needs a
`lua` on PATH and SKIPS LOUDLY without one, because a quiet skip looks exactly
like a pass.

WHAT IS PROVED
--------------
1. `taz_costume_pins.py` is idempotent -- a second run changes nothing, which
   is what lets it be re-run after `taz_tracker_gen.py` without the two
   fighting over the file.
2. Every image the new nodes name really exists in the pack. A missing PNG is
   an invisible badge, not an error message.
3. Every marker sits ON a level thumbnail, checked against main_map.png's own
   PIXELS rather than against the arithmetic that placed it -- so a coordinate
   typo shows up here instead of on someone's screen.
4. No marker lands on top of a pin that was already there.
5. `costumeAt` answers correctly for off / 1-for-1 / completely random, for a
   string-keyed map and an int-keyed one, and for junk.
6. The markers are NOT in ap_sections.lua, because they are not Archipelago
   locations and autotracking would otherwise hunt for checks that do not
   exist.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT as HERE                              # noqa: E402
import taz_costume_pins as P                                    # noqa: E402

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}"
          + (f"   [{note}]" if note else ""))
    return ok


def bump():
    """Count a skip that should not have been one."""
    global _fails
    _fails += 1


def _page_fraction(img, x, y, half=5):
    """How much of an 11x11 patch is the page behind the thumbnails.

    The page is a flat near-black navy -- every sample of it comes back with
    no channel above about 45. Anything drawn on top of it, however dark, has
    at least one channel well clear of that.
    """
    w, h = img.size
    n = page = 0
    for dy in range(-half, half + 1):
        for dx in range(-half, half + 1):
            px, py = x + dx, y + dy
            if not (0 <= px < w and 0 <= py < h):
                continue
            n += 1
            r, g, b = img.getpixel((px, py))
            if max(r, g) < 45 and b < 60:
                page += 1
    return page / n if n else 1.0


def lua_binary():
    for nm in ("lua", "lua5.4", "lua5.3", "luajit", "lua54"):
        p = shutil.which(nm)
        if p:
            return p
    return None


LUA_CASES = r"""
-- A Tracker just capable enough for the rules: an item code answers whether
-- the player holds it, and nothing else resolves. FindObjectForCode is called
-- with a colon, so the first argument is the table itself.
HELD = {}
Tracker = { FindObjectForCode = function(self, code)
  if code:sub(1, 8) == "costume_" or code:sub(1, 7) == "unlock_"
     or code == "poster" or code:sub(1, 5) == "boss_" then
    return { Active = HELD[code] == true, AcquiredCount = 0 }
  end
  return nil
end }
SLOT_DATA = nil
dofile(LOGIC)
local fails = 0
local function t(desc, got, want)
  local ok = (got == want)
  if not ok then fails = fails + 1 end
  print(string.format("    %s  %-58s [%s]", ok and "ok  " or "FAIL",
                      desc, tostring(got)))
end
t("no slot data at all -> nothing is shown",
  costumeAt("zooney_tunes", "werewolf"), 0)
SLOT_DATA = { random_costumes = "off", costume_map = { ["5"] = "Werewolf" } }
t("random_costumes=off hides it even when a map is present",
  costumeAt("zooney_tunes", "werewolf"), 0)
SLOT_DATA = { random_costumes = "one_for_one",
              costume_map = { ["5"] = "Werewolf", ["4"] = "Skater" } }
t("the seed's costume for that level shows",
  costumeAt("zooney_tunes", "werewolf"), 1)
t("...and no other costume does at that level",
  costumeAt("zooney_tunes", "skater"), 0)
t("another level reads its own entry",
  costumeAt("ice_burg", "skater"), 1)
t("a level the map does not cover shows nothing",
  costumeAt("granny_canyon", "skater"), 0)
t("an unknown level slug is not an error",
  costumeAt("nowhere", "skater"), 0)
SLOT_DATA = { random_costumes = "one_for_one",
              costume_map = { [5] = "Werewolf" } }
t("an INT-keyed map (Universal Tracker) also works",
  costumeAt("zooney_tunes", "werewolf"), 1)
SLOT_DATA = { random_costumes = "completely_random",
              costume_map = "not a table" }
t("a junk costume_map is not an error", costumeAt("zooney_tunes", "x"), 0)
SLOT_DATA = { random_costumes = "completely_random",
              costume_map = { ["5"] = "Werewolf", ["4"] = "Werewolf" } }
t("completely_random is allowed to repeat a costume",
  costumeAt("zooney_tunes", "werewolf") + costumeAt("ice_burg", "werewolf"), 2)
SLOT_DATA = { random_costumes = "one_for_one",
              costume_map = { ["3"] = "Werewolf" } }
t("the hub's booth is addressable, even with no thumbnail",
  costumeAt("yosemite_zoo", "werewolf"), 1)

-- A SEED ROLLED BEFORE A RENAME. Its slot data was written by the world that
-- generated it and cannot be edited afterwards, so it still spells the
-- costume the old way. Session 26 renamed Caveman to Tarzan and this is what
-- says a seed in progress keeps working. Every reader of `costume_map` has to
-- survive it -- `costumeAt` and `catcherCostume` here, and `refreshBooths`
-- in autotracking.lua, which is the one that compares NAME to NAME and so
-- was the one that broke: it cleared all eleven sections and the marker went
-- grey, which reads exactly like "this level is finished".
for old_name, new_name in pairs(TAZ_LEGACY_COSTUME or {}) do
  local sl = (new_name:lower():gsub("[^%w]+", "_"))
  SLOT_DATA = { random_costumes = "one_for_one",
                costume_map = { ["18"] = old_name } }
  t("a seed that predates the " .. old_name .. " -> " .. new_name
    .. " rename still resolves its costume",
    costumeAt("tazland_a_maze_ment_park", sl), 1)
  SLOT_DATA = { game_mode = "open", random_costumes = "one_for_one",
                costume_map = { ["18"] = new_name } }
  t("...and so does one rolled after it",
    costumeAt("tazland_a_maze_ment_park", sl), 1)
end

-- ---------------------------------------------------------- the four states
SLOT_DATA = { game_mode = "open", random_costumes = "one_for_one" }
-- SESSION 26: GREEN IS 6, AND IT USED TO BE 1. The pin is written
-- `^$boothState` now, and the caret is what makes PopTracker read the
-- return as an AccessibilityLevel at all -- doc/PACKS.md, "Rules starting
-- with ^ interpret the value as AccessibilityLevel instead of count". Under
-- the plain `$` this pack shipped, 3 was read as a COUNT of three, which is
-- at least one, so BLUE rendered green and was unreachable by construction.
-- Under the caret, 1 is PARTIAL and would come out sequence-break coloured,
-- so "yes" has to be NORMAL(6).
local NONE, INSPECT, GREEN = 0, 3, 6
HELD = {}
t("no costume and no level  -> RED",
  boothState("zooney_tunes", "werewolf"), NONE)
HELD["costume_werewolf"] = true
t("the costume but not the level -> BLUE",
  boothState("zooney_tunes", "werewolf"), INSPECT)
HELD["unlock_zooney_tunes"] = true
t("both -> GREEN, which is AccessibilityLevel.Normal",
  boothState("zooney_tunes", "werewolf"), GREEN)
HELD["costume_werewolf"] = nil
t("the level but not the costume -> RED",
  boothState("zooney_tunes", "werewolf"), NONE)
HELD = { costume_christmas_reindeer = true }
t("the hub is never level-gated -> GREEN",
  boothState("yosemite_zoo", "christmas_reindeer"), GREEN)

-- and with the host's own enum present, which is what really happens
AccessibilityLevel = { None = 0, Partial = 1, Inspect = 3,
                       SequenceBreak = 5, Normal = 6, Cleared = 7 }
HELD = { costume_werewolf = true }
t("the host's AccessibilityLevel is used for BLUE when it exists",
  boothState("ice_burg", "werewolf"), INSPECT)
t("...and GREEN is the host's Normal when the host defines it",
  boothState("yosemite_zoo", "werewolf"), GREEN)

-- ------------------------------------------------------ the catcher gates
-- Zooney Tunes gives the Skater in the unshuffled game.
SLOT_DATA = {}
HELD = {}
t("with no seed at all, a catcher wants the VANILLA costume",
  catcherCostume("zooney_tunes"), 0)
HELD = { costume_skater = true }
t("...and is satisfied by it", catcherCostume("zooney_tunes"), 1)
SLOT_DATA = { random_costumes = "off",
              costume_map = { ["5"] = "Werewolf" } }
t("an OFF seed ignores the map and stays vanilla",
  catcherCostume("zooney_tunes"), 1)
SLOT_DATA = { random_costumes = "one_for_one",
              costume_map = { ["5"] = "Werewolf" } }
t("a shuffled seed wants what the BOOTH gives, not the vanilla costume",
  catcherCostume("zooney_tunes"), 0)
HELD = { costume_skater = true, costume_werewolf = true }
t("...and is satisfied by that instead", catcherCostume("zooney_tunes"), 1)
HELD = { costume_skater = true }
t("...and holding only the VANILLA costume is no longer enough",
  catcherCostume("zooney_tunes"), 0)
HELD = {}
t("a level the map does not mention falls back to vanilla",
  catcherCostume("granny_canyon"), 0)
t("an unknown level gates on nothing rather than on a name that does not "
  .. "exist", catcherCostume("nowhere"), 1)

-- --------------------------------------------------------- the on/off gate
SLOT_DATA = {}
t("costumeRandomized is off with no slot data", costumeRandomized(), 0)
SLOT_DATA = { random_costumes = "off" }
t("...and off when the option says off", costumeRandomized(), 0)
SLOT_DATA = { random_costumes = "completely_random" }
t("...and on otherwise", costumeRandomized(), 1)
os.exit(fails > 0 and 1 or 0)
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pack", default=os.path.join(
        HERE, "..", "Taz Wanted", "Taz-Wanted-Poptracker",
        "Taz-Wanted-Poptracker"))
    args = ap.parse_args()
    pack = os.path.abspath(args.pack)
    if not os.path.isdir(os.path.join(pack, "locations")):
        sys.exit(f"  {pack} does not look like the pack")
    D = P.load_world()

    doc = json.load(open(os.path.join(pack, "locations", "locations.json"),
                         encoding="utf-8"))
    items = json.load(open(os.path.join(pack, "items", "items.json"),
                           encoding="utf-8"))
    layout = json.load(open(os.path.join(pack, "layouts", "tracker.json"),
                            encoding="utf-8"))

    # ------------------------------------------------------- 1. idempotence
    print("\n  the generator\n")
    changes = []
    node_doc, _p, dirty = P.patch_locations(pack, D, changes)
    check("a second run of taz_costume_pins.py changes locations.json in no "
          "way", not dirty, "; ".join(changes))
    changes = []
    _d, _p, dirty = P.patch_items(pack, D, changes)
    check("...nor items.json", not dirty, "; ".join(changes))
    changes = []
    _d, _p, dirty = P.patch_layout(pack, D, changes)
    check("...nor the layout", not dirty, "; ".join(changes))

    marker = next((t for t in doc if t.get("name") == P.MARKER_GROUP), None)
    if not check(f"the {P.MARKER_GROUP!r} node is in the pack",
                 marker is not None):
        print(f"\n  {_fails} failure(s)\n")
        return 1
    check("one location per LEVEL, so a finished level can go grey on its own",
          len(marker["children"]) == len(P.MARKER_LEVELS),
          f"{len(marker['children'])} vs {len(P.MARKER_LEVELS)}")
    check("the hub is among them -- its booth is real even with no thumbnail",
          any(g["name"].startswith("Yosemite Zoo") for g in marker["children"]))
    check("each carries one marker and one section per costume",
          all(len(g["map_locations"]) == 1
              and len(g["sections"]) == len(D.COSTUME_LEVELS)
              for g in marker["children"]))
    check("the marker itself is hidden unless the randomizer is on",
          all(ml["restrict_visibility_rules"] == [["$costumeRandomized"]]
              for g in marker["children"] for ml in g["map_locations"]))
    # Stated as an invariant rather than re-derived from the section name:
    # "Taz: Haunted" has a colon in it, and a test that parses names is one
    # more thing that can be wrong about them.
    lvl_slugs = {P.slug(n) for n in P.MARKER_LEVELS}
    cos_slugs = {P.slug(nm) for _l, _c, nm in D.COSTUME_LEVELS}
    bad = []
    for g in marker["children"]:
        for sec in g["sections"]:
            vis = sec["visibility_rules"][0][0].split("|")
            acc = sec["access_rules"][0][0].split("|")
            if (len(vis) != 3 or len(acc) != 3 or vis[0] != "$costumeAt"
                    or acc[0] != "^$boothState" or vis[1:] != acc[1:]
                    or vis[1] not in lvl_slugs or vis[2] not in cos_slugs):
                bad.append(sec["name"])
    check("every section is shown by $costumeAt and coloured by ^$boothState, "
          "for the SAME (level, costume) pair", not bad, str(bad[:2]))
    # THE CARET, ON ITS OWN LINE, because it is one character and it was
    # missing for the whole life of the feature. `$` makes PopTracker read
    # the return as a COUNT -- so `boothState`'s 3 meant "three, which is at
    # least one", BLUE rendered exactly like GREEN, and no test could see it
    # because every test only ever called the Lua function directly.
    carets = [s2["name"] for g in marker["children"] for s2 in g["sections"]
              if not s2["access_rules"][0][0].startswith("^$")]
    check("...and every one of those access rules starts with ^$, which is "
          "what makes PopTracker read the return as an AccessibilityLevel "
          "instead of as a count -- without it the BLUE state cannot happen",
          not carets, f"{len(carets)} without the caret")
    check("and every marker is a diamond of the map's own size",
          all(ml.get("shape") == P.PIN_SHAPE and ml.get("size") == P.PIN_SIZE
              for g in marker["children"] for ml in g["map_locations"]))
    rules = {s["visibility_rules"][0][0]
             for g in marker["children"] for s in g["sections"]}
    check("every section is shown or hidden by $costumeAt",
          all(r.startswith("$costumeAt|") for r in rules), str(len(rules)))
    check("...one rule per (level, costume) pair",
          len(rules) == len(P.MARKER_LEVELS) * len(D.COSTUME_LEVELS),
          f"{len(rules)}")
    check("the diamond is smaller than the 30px squares beside it",
          P.PIN_SIZE < 30, str(P.PIN_SIZE))

    # ------------------------------------------------ 1b. THE CATCHER GATES
    #
    # The bug this section exists for: every catcher section shipped gated on
    # the costume its level gives in the UNSHUFFLED game. That is right for
    # exactly one seed. In a `1 for 1` seed the booth gives something else, so
    # the tracker asked for an item the player did not need and ignored the
    # one they did -- on all eighty-nine of them.
    print("\n  the catcher costume gates\n")
    catcher_secs, bare, wrong = [], [], []

    def walk(nodes):
        for n in nodes:
            yield n
            yield from walk(n.get("children", []))

    for node in walk(doc):
        for sec in node.get("sections", []):
            m = re.match(r"^(.*) - Catcher - ", sec.get("name") or "")
            terms = [t for r in (sec.get("access_rules") or []) for t in r]
            bare += [(sec["name"], t) for t in terms
                     if t.startswith("costume_")]
            if not m:
                continue
            catcher_secs.append(sec["name"])
            want = f"$catcherCostume|{P.slug(m.group(1))}"
            if want not in terms:
                wrong.append((sec["name"], terms))
    check("no section anywhere still gates on a hardcoded costume item",
          not bare, str(bare[:2]))
    check(f"all {len(catcher_secs)} catcher sections gate on "
          f"$catcherCostume for their OWN level", not wrong, str(wrong[:2]))
    check("...and there really are that many to get wrong",
          len(catcher_secs) >= 80, str(len(catcher_secs)))

    mv_src = open(os.path.join(HERE, "worlds", "tazwanted", "map_view.py"),
                  encoding="utf-8").read()
    seg = mv_src.split('if kind == "catcher"', 1)[-1].split("return True", 1)[0]
    check("the client's map viewer reads the seed's pairing for catchers too",
          'costume_map' in seg, seg.strip()[:70])
    check("...and does not fall back to the vanilla table unless there is no "
          "map at all",
          "else dict(L.LEVEL_COSTUME_NAME)" in seg)

    # -------------------------------------------------------- 2. the images
    print("\n  every image the new nodes name\n")
    want = set()
    for g in marker["children"]:
        for sec in g["sections"]:
            want |= {sec["chest_unopened_img"], sec["chest_opened_img"]}
    codes = {it.get("codes") for it in items}
    for it in items:
        if it.get("codes") == P.SETTING_CODE or \
                str(it.get("codes", "")).startswith("booth_"):
            want |= {st["img"] for st in it["stages"]}
    absent = sorted(p for p in want
                    if not os.path.exists(os.path.join(pack, p)))
    check(f"all {len(want)} of them exist", not absent, str(absent[:4]))
    check("the three Settings images are the ones Caleb drew",
          all(os.path.exists(os.path.join(pack, "images", "options", n))
              for n in P.SETTING_IMAGES.values()))

    # ---------------------------------------------- 3. geometry, from PIXELS
    print("\n  where the markers actually landed, read off main_map.png\n")
    try:
        from PIL import Image
    except ImportError:
        print("      SKIPPED, NOT PASSED -- Pillow is not installed, so the "
              "coordinates are unchecked")
        bump()
        img = None
    else:
        img = Image.open(os.path.join(pack, "images", "maps",
                                      "main_map.png")).convert("RGB")
    if img:
        w, h = img.size
        off_map, on_background = [], []
        for level_name in P.MARKER_LEVELS:
            x, y = P.pin_xy(level_name)
            if not (0 <= x < w and 0 <= y < h):
                off_map.append(level_name)
        check("every marker is inside the image", not off_map, str(off_map))
        off_map, on_background = [], []
        for level_name in P.PIN_CELL:
            x, y = P.pin_xy(level_name)
            if not (0 <= x < w and 0 <= y < h):
                off_map.append(level_name)
                continue
            # The page behind the thumbnails is a flat near-black navy. A
            # marker centred on it is a marker that missed its level -- the
            # failure a coordinate typo actually produces, and the one thing
            # the arithmetic that placed it cannot notice.
            #
            # A PATCH, not one pixel, and "is this the page colour" rather
            # than "is this dark": Taz: Haunted's thumbnail has a deep green
            # border that a brightness threshold reads as background.
            if _page_fraction(img, x, y) > 0.6:
                on_background.append((level_name, (x, y),
                                      img.getpixel((x, y))))
        check("every GRID marker is ON its level's thumbnail, not on the "
              "page behind it", not on_background,
              str([(n, p) for n, p, _c in on_background]))

        # and it must be able to fail: shove one off the edge of its cell
        real = dict(P.PIN_ROW_Y)
        P.PIN_ROW_Y.update({k: v - 75 for k, v in real.items()})
        moved = []
        for level_name in P.PIN_CELL:
            x, y = P.pin_xy(level_name)
            if 0 <= x < w and 0 <= y < h \
                    and _page_fraction(img, x, y) > 0.6:
                moved.append(level_name)
        P.PIN_ROW_Y.clear()
        P.PIN_ROW_Y.update(real)
        # Nine of ten. Tazland's marker lands on its own bright title text at
        # this offset, which is genuinely not the page -- so the check is
        # honest about it rather than being tuned until the number is round.
        check("...and that check can fail -- a row 75px high lands on the "
              "page above the thumbnails",
              len(moved) >= len(P.PIN_CELL) - 1,
              f"{len(moved)} of {len(P.PIN_CELL)} would be caught")

    # THE HUB MARKER sits beside the words "Yosemite Zoo Catcher" -- there is
    # no thumbnail there, so "is it on the page" is the wrong question. What
    # matters is that it is clear of the label and of the capture-cage icon.
    if img:
        hx, hy = P.pin_xy("Yosemite Zoo")
        half = P.PIN_SIZE // 2
        left = [img.getpixel((x, hy)) for x in range(hx - half - 14,
                                                     hx - half)]
        check("the hub marker has clear space between it and the label",
              all(max(c) < 60 for c in left), str(left[:3]))
        check("...and it is to the RIGHT of the text, not on top of it",
              hx - half > 1352, f"left vertex at {hx - half}")

    # no marker on top of something that was already there
    existing = set()
    for top in doc:
        if top.get("name") == P.MARKER_GROUP:
            continue
        for grp in top.get("children", []):
            for ml in grp.get("map_locations", []):
                if ml.get("map") == "main_map":
                    existing.add((ml["x"], ml["y"]))
    ours = {P.pin_xy(n) for n in P.MARKER_LEVELS}
    clash = sorted(p for p in ours
                   if any(abs(p[0] - q[0]) < P.PIN_SIZE
                          and abs(p[1] - q[1]) < P.PIN_SIZE
                          for q in existing))
    check("no marker overlaps a pin that was already on the main map",
          not clash, str(clash))

    # ---------------------------------------------------- 4. items & layout
    print("\n  the panel and the Settings tab\n")
    # The Booths row was dropped: the markers say it already, and a second
    # copy of the same eleven facts is a second thing that can go stale.
    check("no booth badges are left in items.json",
          not [c for c in codes if str(c).startswith("booth_")],
          str([c for c in codes if str(c).startswith("booth_")])[:60])
    check("...nor a Booths group in the layout",
          not any(g.get("header") == "Booths"
                  for g in layout["tracker_default"]["content"][0]["content"]))
    check("...and every marked level still has its marker instead",
          len(marker["children"]) == len(D.COSTUME_LEVELS),
          f"{len(marker['children'])} vs {len(D.COSTUME_LEVELS)}")
    check(f"the Settings tab has {P.SETTING_CODE}", P.SETTING_CODE in codes)
    setting = next(it for it in items if it["codes"] == P.SETTING_CODE)
    check("with exactly three states", len(setting["stages"]) == 3)
    check("in the order the world's option declares them",
          [os.path.basename(s["img"]) for s in setting["stages"]]
          == [P.SETTING_IMAGES[k] for k in
              ("off", "one_for_one", "completely_random")])
    col = layout["tracker_default"]["content"][0]["content"]
    check("the Costumes group is in the Settings popup",
          any(g.get("header") == "Costumes"
              for g in layout["settings_popup"]["content"]))

    # ---------------------------------------- 4b. the client's own map view
    print("\n  the client's map viewer, which must say the same things\n")
    mp = os.path.join(HERE, "worlds", "tazwanted", "data", "taz_maps.json")
    if not os.path.exists(mp):
        check("data/taz_maps.json is readable", False, mp)
    else:
        maps = json.load(open(mp, encoding="utf-8"))
        mine = [x for x in maps["pins"]["Main Map"]
                if x.get("type") == "costume"]
        check("the client's Main Map carries the same markers",
              len(mine) == len(P.MARKER_LEVELS), f"{len(mine)}")
        want = {}
        for level_name in P.MARKER_LEVELS:
            x, y = P.pin_xy(level_name)
            want[f"{level_name} - Booth Costume"] = (
                round(x * 100.0 / P.MAP_W, 2), round(y * 100.0 / P.MAP_H, 2))
        check("...at the same coordinates, to the pixel",
              {x["name"]: (x["x"], x["y"]) for x in mine} == want)
        ids = {l for l, _n in D.LEVELS} | set(D.CATCHER_HUBS)
        check("...each carrying the level id the client gates on",
              all(x.get("level") in ids for x in mine))
        check("the marker name starts with the level, which is how the "
              "client's own reachability parse finds it",
              all(x["name"].split(" - ")[0] in P.MARKER_LEVELS for x in mine))

    auto_now = open(os.path.join(pack, "scripts", "autotracking.lua"),
                    encoding="utf-8").read()
    check("autotracking no longer writes booth badges either",
          'FindObjectForCode("booth_" .. lslug)' not in auto_now)

    mv = open(os.path.join(HERE, "worlds", "tazwanted", "map_view.py"),
              encoding="utf-8").read()
    check("map_view draws the costume markers",
          'pin.get("type") == "costume"' in mv and "_costume_state" in mv)
    check("...as diamonds, smaller than the square checks",
          "_diamond(" in mv and "COSTUME_RADIUS" in mv)
    # THE COLOURS. PopTracker's own MapWidget::StateColors, so a player
    # running both is not asked to learn two colour languages.
    for name, hexv in (("IN_LOGIC", "0x20FF20"), ("OUT_OF_LOGIC", "0xCF1010"),
                       ("CHECKABLE", "0x3040FF"), ("CHECKED", "0x3F3F3F")):
        check(f"{name} is PopTracker's own {hexv}",
              f"{name} = _rgb({hexv})" in mv)

    # ------------------------------------------------ 5. autotracking + lua
    print("\n  the Lua\n")
    logic = os.path.join(pack, "scripts", "ap_logic.lua")
    src = open(logic, encoding="utf-8").read()
    check("ap_logic.lua defines costumeAt", "function costumeAt(" in src)
    check("...and exports the two tables autotracking.lua reads",
          "TAZ_LEVEL_ID = {" in src and "TAZ_COSTUME_ORDER = {" in src)
    order = re.search(r"TAZ_COSTUME_ORDER = \{(.*?)\}", src, re.S)
    names = re.findall(r'"([^"]+)"', order.group(1)) if order else []
    check("TAZ_COSTUME_ORDER is COSTUME_LEVELS, in order",
          names == [nm for _l, _c, nm in D.COSTUME_LEVELS], str(names[:3]))
    auto = open(os.path.join(pack, "scripts", "autotracking.lua"),
                encoding="utf-8").read()
    check("autotracking.lua sets the Settings badge",
          f'stage("{P.SETTING_CODE}"' in auto)
    check("...and clears the ten costumes this seed did NOT put at a level, "
          "so the pin cannot come out purple",
          "function refreshBooths()" in auto
          and "o.AvailableChestCount =" in auto)
    check("...and re-runs that when a catcher is checked, which is what "
          "turns a finished level's marker grey",
          'location_name:match("^(.-) %- Catcher %- ") then refreshBooths()'
          in auto)
    check("the booth paths it builds match the section names in the pack",
          '"@Costume Booths/%s - Booth Costume/%s - Booth Costume: %s"'
          in auto)

    sections = open(os.path.join(pack, "scripts", "ap_sections.lua"),
                    encoding="utf-8").read()
    marker_names = {g["sections"][0]["name"] for g in marker["children"]}
    leaked = sorted(n for n in marker_names if f'["{n}"]' in sections)
    check("the markers are NOT in ap_sections.lua -- they are not checks",
          not leaked, str(leaked))
    check("...but a real location whose name ENDS in Booths still is",
          "In Front of Changing Booths" in sections)

    lua = lua_binary()
    if not lua:
        print("\n      SKIPPED, NOT PASSED -- no `lua` on PATH, so costumeAt "
              "itself is unproven here.")
        print("      Install Lua 5.4 (scoop install lua / apt install lua5.4) "
              "and re-run.")
        bump()
    else:
        with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False,
                                         encoding="utf-8") as f:
            f.write(f'LOGIC = {json.dumps(logic)}\n' + LUA_CASES)
            script = f.name
        try:
            r = subprocess.run([lua, script], capture_output=True, text=True)
            print(r.stdout.rstrip())
            if r.stderr.strip():
                print("      " + r.stderr.strip())
            if r.returncode:
                bump()
        finally:
            os.unlink(script)

    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
