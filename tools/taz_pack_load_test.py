#!/usr/bin/env python3
r"""taz_pack_load_test.py -- load the PopTracker pack the way PopTracker does.

    py -3.13 tools\taz_pack_load_test.py --pack "..\Taz Wanted\Taz-Wanted-Poptracker\Taz-Wanted-Poptracker"

Needs a `lua` on PATH and SKIPS LOUDLY without one.

WHY THIS EXISTS
---------------
`taz_tracker_test.py` compares the pack's RULES against the world's and is
excellent at that -- but it loads only `ap_logic.lua`. Everything else the
pack does at runtime lives in `autotracking.lua`, and an error in there is
invisible to a rule comparison while being catastrophic in play: PopTracker's
clear handler dies, no settings are applied, no logic is recomputed, and the
whole map reads as unreachable.

So this runs the pack's REAL load path -- `init.lua`, which loads the four
scripts in order -- then calls `onClear` with a plausible slot data, then
evaluates every location's access rules with the player owning everything.
A healthy pack is then almost entirely green. Anything else is a bug that
would have reached a player.

THE STUB IS HONEST, WHICH IS THE POINT
--------------------------------------
`Tracker:FindObjectForCode` returns **nil** for any code that is not declared
in `items.json` or is not a real section path in `locations.json`, because
that is what PopTracker does. The first version of this invented an object for
any code it was asked for -- which is the fake-more-capable-than-the-real-thing
trap the whole project keeps relearning, and it would have hidden a missing
badge completely.

And a rule that returns 1 is scored as ACCESSIBLE. PopTracker casts a rule's
return straight to `AccessibilityLevel`, where 1 is `PARTIAL` and `NORMAL` is
6 -- so scoring 1 as "not green" makes a perfectly healthy pack look totally
broken. It did, for a while, and the pack was innocent. The pack's own rules
have always returned 1.
"""

import argparse
import json
import os
import shutil
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT as HERE                              # noqa: E402

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}"
          + (f"   [{note}]" if note else ""))
    return ok


def lua_binary():
    for nm in ("lua", "lua5.4", "lua5.3", "luajit", "lua54"):
        p = shutil.which(nm)
        if p:
            return p
    return None


def lua_lit(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if v is None:
        return "nil"
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, dict):
        return "{" + ",".join(f"[{lua_lit(k)}]={lua_lit(x)}"
                              for k, x in v.items()) + "}"
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(lua_lit(x) for x in v) + "}"
    raise TypeError(type(v))


def real_codes(pack):
    """Every code PopTracker would actually resolve: items, and section paths."""
    codes = set()
    for it in json.load(open(os.path.join(pack, "items", "items.json"),
                             encoding="utf-8")):
        for src in [it] + list(it.get("stages", [])):
            for c in str(src.get("codes", "")).split(","):
                if c.strip():
                    codes.add(c.strip())

    def walk(nodes, path=""):
        for n in nodes:
            p = path + "/" + str(n.get("name"))
            for s in n.get("sections", []):
                codes.add("@" + p.lstrip("/") + "/" + s["name"])
            walk(n.get("children", []), p)
    walk(json.load(open(os.path.join(pack, "locations", "locations.json"),
                        encoding="utf-8")))
    return codes


def rules(pack):
    """[(section name, group rules, section rules)] for everything."""
    out = []

    def walk(nodes):
        for n in nodes:
            g = [list(r) for r in (n.get("access_rules") or [])]
            for s in n.get("sections", []):
                out.append([s["name"], g,
                            [list(r) for r in (s.get("access_rules") or [])]])
            walk(n.get("children", []))
    walk(json.load(open(os.path.join(pack, "locations", "locations.json"),
                        encoding="utf-8")))
    return out


DRIVER = r'''
package.path = PACK .. "/?.lua;" .. package.path
local objs, errors, missed = {}, {}, {}
AccessibilityLevel = { None = 0, Partial = 1, Inspect = 3,
                       SequenceBreak = 5, Normal = 6, Cleared = 7 }

Tracker = { ActiveVariantUID = "standard", BulkUpdate = false }
function Tracker:AddItems() end
function Tracker:AddMaps() end
function Tracker:AddLocations() end
function Tracker:AddLayouts() end
function Tracker:FindObjectForCode(code)
  -- nil for anything the pack did not declare. See the module docstring.
  if not REAL_CODES[code] then
    missed[code] = (missed[code] or 0) + 1
    return nil
  end
  if not objs[code] then
    objs[code] = { Active = false, AcquiredCount = 0, CurrentStage = 0,
                   AvailableChestCount = 1, Type = "toggle" }
  end
  return objs[code]
end

ScriptHost = {}
function ScriptHost:LoadScript(p)
  local ok, err = pcall(dofile, PACK .. "/" .. p)
  if not ok then errors[#errors + 1] = p .. ": " .. tostring(err) end
end
function ScriptHost:AddWatchForCode() end
function ScriptHost:AddOnFrameHandler() end
function ScriptHost:AddVariableWatch() end

Archipelago = { PlayerNumber = 1 }
function Archipelago:AddClearHandler(_, f) CLEAR = f end
function Archipelago:AddItemHandler(_, f) ITEM = f end
function Archipelago:AddLocationHandler(_, f) LOC = f end
function Archipelago:AddScoutHandler() end
function Archipelago:AddRetrievedHandler() end
function Archipelago:AddSetReplyHandler() end
function Archipelago:SetNotify() end
function Archipelago:Get() end

local ok, err = pcall(dofile, PACK .. "/scripts/init.lua")
if not ok then errors[#errors + 1] = "init.lua: " .. tostring(err) end

local clear_err = nil
if CLEAR then
  local ok2, e2 = pcall(CLEAR, SLOT)
  if not ok2 then clear_err = tostring(e2) end
else
  clear_err = "no clear handler was registered"
end

-- THE COSTUME BADGES, read HERE and not at the end.
--
-- onClear is the whole sequence that decides them: it resets every item, then
-- applySettings puts each badge on the stage carrying its level's label. What
-- comes next in this file is the harness replacing every object with a fresh
-- one so that everything reads as owned -- which wipes CurrentStage. That is
-- a fixture, not an event, and taking the reading after it would be asking
-- what the harness did rather than what the pack did.
costume_stages = {}
for _, code in ipairs({"booth_zooney_tunes", "booth_ice_burg",
                       "booth_granny_canyon"}) do
  local o = Tracker:FindObjectForCode(code)
  costume_stages[#costume_stages + 1] =
      ("COSTUME %s %s"):format(code, tostring(o and o.CurrentStage))
end

-- AND WHETHER A BADGE LIGHTS UP. The stage says which costume a level wants;
-- Active says whether the player has it, and the two are set by different
-- code at different moments -- the stage once when the settings land, Active
-- again every time a costume arrives. A probe that only read the stage
-- passed happily against a build where no badge ever came out of grey.
--
-- Werewolf is level 5's costume in SLOT, so its badge should light; Skater is
-- level 4's and is not sent, so Ice Burg's should stay dark.
if ITEM then pcall(ITEM, 1, 1001, "Werewolf", 1) end
for _, code in ipairs({"booth_zooney_tunes", "booth_ice_burg"}) do
  local o = Tracker:FindObjectForCode(code)
  costume_stages[#costume_stages + 1] =
      ("LIT %s %s"):format(code, tostring(o and o.CurrentStage))
end

-- Everything owned, which is the state where a healthy pack is all green.
for code in pairs(REAL_CODES) do
  if code:sub(1, 1) ~= "@" then
    objs[code] = { Active = true, AcquiredCount = 999, CurrentStage = 0,
                   AvailableChestCount = 1, Type = "toggle" }
  end
end

local function term(t)
  -- `^` is a PopTracker RULE PREFIX, not part of the name. It says "read what
  -- this returns as an AccessibilityLevel rather than as a yes/no", which
  -- changes what the answer MEANS and not which function is called.
  --
  -- Not stripping it was this driver's own bug, and it was an expensive one to
  -- leave sitting: every `^$boothState|...` rule -- 121 of them -- fell past
  -- the "$" test, was looked up as an item code, and came back "no such code".
  -- So the suite reported the pack asking for codes it had not declared, the
  -- pack short of green, and 121 broken terms, for a pack that was fine. A
  -- check that cries wolf about a whole feature is a check nobody reads.
  if t:sub(1, 1) == "^" then t = t:sub(2) end
  if t:sub(1, 1) == "$" then
    local parts = {}
    for w in t:sub(2):gmatch("[^|]+") do parts[#parts + 1] = w end
    local f = _G[parts[1]]
    if not f then return nil, "no such function: " .. parts[1] end
    local ok3, v = pcall(f, table.unpack(parts, 2))
    if not ok3 then return nil, tostring(v) end
    if v == true then v = 6 elseif v == false then v = 0
    elseif v == 1 then v = 6 end     -- the pack's own "yes"; see the docstring
    return v
  end
  local o = Tracker:FindObjectForCode(t)
  if not o then return nil, "no such code: " .. t end
  return (o.Active and 6 or 0)
end

local green, other, broken, worst = 0, 0, 0, {}
for _, row in ipairs(RULES) do
  local best = 6
  for _, set in ipairs({ row[2], row[3] }) do
    if #set > 0 then
      local bestOr = 0
      for _, andlist in ipairs(set) do
        local w = 6
        for _, t in ipairs(andlist) do
          local v, e = term(t)
          if v == nil then
            broken = broken + 1
            if #worst < 5 then worst[#worst + 1] = row[1] .. " -> " .. e end
            w = 0
          elseif v < w then w = v end
        end
        if w > bestOr then bestOr = w end
      end
      if bestOr < best then best = bestOr end
    end
  end
  if best >= 6 then green = green + 1 else
    other = other + 1
    if #worst < 5 then worst[#worst + 1] = row[1] .. " (level " .. best .. ")" end
  end
end

print(("RESULT %d %d %d %d"):format(#errors, green, other, broken))
for _, l in ipairs(costume_stages) do print(l) end
for _, e in ipairs(errors) do print("ERR " .. e) end
if clear_err then print("CLEAR " .. clear_err) end
for c in pairs(missed) do print("MISS " .. c) end
for _, w in ipairs(worst) do print("WORST " .. w) end
'''


def _variants():
    """(label, the Sandwich Checks Unlock half of the slot data) for each mode.

    The hitlist is spelled out rather than rolled: this is not asking whether
    the draw is right, it is asking whether a pack handed one loads.
    """
    return [
        ("start unlocked", {"sandwich_unlock": "start_unlocked"}),
        ("sandwich level unlocks", {"sandwich_unlock": "level_unlocks"}),
        ("sandwich part hitlist",
         {"sandwich_unlock": "part_hitlist",
          "sandwich_hitlist": ["Bread", "Cheese", "Olive"],
          "sandwich_decoys": ["Mayo", "Pickles"]}),
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pack", default=os.path.join(
        HERE, "..", "Taz Wanted", "Taz-Wanted-Poptracker",
        "Taz-Wanted-Poptracker"))
    args = ap.parse_args()
    pack = os.path.abspath(args.pack).replace("\\", "/")
    if not os.path.isdir(os.path.join(pack, "scripts")):
        sys.exit(f"  {pack} does not look like the pack")

    lua = lua_binary()
    if not lua:
        print("\n  SKIPPED, NOT PASSED -- no `lua` on PATH. This is the only "
              "check that\n  runs the pack's real load path, so skipping it "
              "proves nothing.")
        print("  scoop install lua   /   winget install lua   /   "
              "apt install lua5.4\n")
        return 2

    slot = {"game_mode": "open", "difficulty": "standard",
            "goal_posters": 50, "goal_bosses": 4, "goal_unlock_enabled": True,
            "gate_elephant_pong": 10, "gate_gladiatoons": 20,
            "gate_dodge_city": 30, "gate_disco_volcano": 40,
            "starting_sandwiches": 0, "sandwich_checks": 100,
            "destruction_checks": 50, "random_costumes": "one_for_one",
            "costume_map": {"5": "Werewolf", "4": "Skater"}}
    # Which unlock mode a seed is in decides which branch of sandwichOpen
    # runs and which badges applySettings writes, and neither is reached by
    # the default. taz_tracker_test proves what those branches ANSWER; this
    # proves they load, run, and leave a fully-owned pack green -- a
    # different failure, and the one a typo in Lua actually produces.
    _check_costume_stages(pack)

    print("\n  the pack, loaded the way PopTracker loads it\n")
    for label, extra in _variants():
        print(f"    -- {label}")
        rc = _one(pack, lua, dict(slot, **extra))
        if rc:
            print(f"\n  {_fails} failure(s)\n")
            return rc
    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


def _one(pack, lua, slot):
    script = ("PACK = " + lua_lit(pack) + "\n"
              + "SLOT = " + lua_lit(slot) + "\n"
              + "REAL_CODES = {"
              + ",".join(f"[{lua_lit(c)}]=true" for c in real_codes(pack))
              + "}\n"
              + "RULES = " + lua_lit(rules(pack)) + "\n" + DRIVER)
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False,
                                     encoding="utf-8") as f:
        f.write(script)
        path = f.name
    try:
        r = subprocess.run([lua, path], capture_output=True, text=True)
    finally:
        os.unlink(path)

    if r.returncode != 0:
        check("the driver ran", False, (r.stderr or "").strip()[:160])
        return 1
    lines = r.stdout.splitlines()
    res = next((l for l in lines if l.startswith("RESULT ")), None)
    if not res:
        check("the driver reported a result", False, r.stdout[-160:])
        return 1
    nerr, green, other, broken = (int(x) for x in res.split()[1:])
    for tag, label in (("ERR", "script error"), ("CLEAR", "onClear"),
                       ("MISS", "code the pack asked for and does not have"),
                       ("WORST", "not green")):
        for l in [x for x in lines if x.startswith(tag + " ")]:
            print(f"      {label}: {l[len(tag) + 1:]}")

    check("every script loads without error", nerr == 0, str(nerr))
    check("onClear runs to completion -- a throw here kills the whole "
          "handler, and with it every setting and all the logic",
          not any(l.startswith("CLEAR ") for l in lines))
    check("the pack asks for no code it has not declared",
          not any(l.startswith("MISS ") for l in lines))
    total = green + other
    check("with the player owning EVERYTHING, essentially all of it is green",
          total and green >= total - 2, f"{green} of {total} green")
    check("no access rule term is broken", broken == 0, str(broken))

    # THE COSTUME BADGES, against the stage order the world decides.
    #
    # The slot above pairs level 5 with Werewolf and level 4 with Skater, and
    # the stage a badge should sit at is that level's position in
    # TAZ_LEVEL_NAMES -- so this recomputes the answer from ap_logic.lua
    # rather than writing 4 and 11 down here, which would only ever agree
    # with itself.
    # STAGES ONLY. The driver deliberately marks every declared code owned --
    # that is the state in which a healthy pack is all green -- so "not
    # collected" is not a state it can represent and asserting Active here
    # would be asserting the harness. What it CAN say is which label each
    # badge chose, which is the half that breaks.
    # The slot above pairs level 5 (Zooney Tunes) with Werewolf and level 4
    # (Ice Burg) with Skater, and names no costume for Granny Canyon -- so
    # its badge is the label on its own. Recomputed from ap_logic.lua rather
    # than written down here, which would only ever agree with itself.
    # Nothing is held at this point, so both should be sitting in the GREYED
    # block -- which is the half that was wrong: every badge drew lit.
    art = _costume_order(pack)
    n_art = len(art)
    grey_stage = {f: i for i, f in art.items()}
    want = {"booth_zooney_tunes": grey_stage.get("werewolf.png"),
            "booth_ice_burg": grey_stage.get("skater.png"),
            "booth_granny_canyon": 0}
    got = {}
    for l in lines:
        if l.startswith("COSTUME "):
            _, code, at = l.split()
            got[code] = at
    bad = [f"{code}: stage {got.get(code, '-')}, wanted {w}"
           for code, w in want.items() if got.get(code) != str(w)]
    check("each booth badge shows the costume this seed gives its level, and "
          "the bare label when the seed names none", not bad, "; ".join(bad))

    lit = {}
    for l in lines:
        if l.startswith("LIT "):
            _, code, at = l.split()
            lit[code] = at
    # Werewolf HAS now been sent and is Zooney Tunes' costume, so that badge
    # should have moved into the colour block -- its greyed stage plus one
    # block. Skater was not sent, so Ice Burg stays where it was.
    #
    # Asserted on the STAGE, not on Active. Active was what the first version
    # used and it was drawn lit throughout; a check that read it would have
    # agreed with the bug.
    want_lit = {"booth_zooney_tunes": grey_stage["werewolf.png"] + n_art,
                "booth_ice_burg": grey_stage["skater.png"]}
    bad = [f"{c}: stage {lit.get(c, '-')}, wanted {v}"
           for c, v in want_lit.items() if lit.get(c) != str(v)]
    check("a badge moves into the colour block when its level's costume "
          "arrives, and the others stay in the grey one",
          not bad, "; ".join(bad))
    return 0


def slug(name):
    """The same slug autotracking's `sl` makes. One rule, two languages --
    and the pack's own codes are the check that they agree, because
    `costume_swat_officer` and `unlock_looningdale_s` only exist if it does.
    """
    out = re.sub(r"[^a-z0-9]+", "_", name.lower())
    return out.strip("_")


def _check_costume_stages(pack):
    """items.json's costume stages must be in TAZ_LEVEL_NAMES order.

    THE ORDER LIVES IN TWO PLACES and there is no way around that: the Lua
    picks a stage NUMBER, and items.json decides which picture that number
    is. Nothing at runtime can notice them disagreeing -- the badge simply
    shows the wrong level's label, on every costume in the seed, and reads as
    perfectly normal. So the two are compared here, by name.

    The stage-number check further down does not cover this: swapping two
    entries in items.json leaves every number it reports unchanged.
    """
    art = _costume_order(pack)          # greyed-block index -> art file
    items = json.load(open(os.path.join(pack, "items", "items.json"),
                           encoding="utf-8"))
    booths = [i for i in items
              if str(i.get("codes", "")).startswith("booth_")]
    bad = []
    n_art = len(art)
    for it in booths:
        slug_ = str(it["codes"])[len("booth_"):]
        tag = f"images/items/costumes/tag_{slug_}.png"
        grey_tag = f"images/items/costumes/grey_tag_{slug_}.png"
        stages = it.get("stages") or []
        # One label-only stage, then the greyed block, then the colour block.
        if len(stages) != 2 * n_art + 1:
            bad.append(f"{it['codes']}: {len(stages)} stages, "
                       f"wanted {2 * n_art + 1}")
            continue
        if stages[0].get("img") != tag or stages[0].get("img_mods"):
            bad.append(f"{it['codes']}: stage 0 should be {tag} alone")
        for n in range(1, n_art + 1):
            for at, pre, lbl in ((n, "grey_", grey_tag),
                                 (n + n_art, "", tag)):
                want = f"images/items/costumes/{pre}{art[n]}"
                if stages[at].get("img") != want:
                    bad.append(f"{it['codes']} stage {at}: img "
                               f"{stages[at].get('img')!r}, wanted {want}")
                if stages[at].get("img_mods") != f"overlay|{lbl}":
                    bad.append(f"{it['codes']} stage {at}: overlay is "
                               f"{stages[at].get('img_mods')!r}, wanted {lbl}")
    print()
    check(f"all {len(booths)} booth badges stage their costumes in "
          f"TAZ_COSTUME_ORDER, greyed then in colour, under their own "
          f"level's label", not bad, "; ".join(sorted(set(bad))[:4]))

    # AND EVERY `img` IS A FILE. This is the check that was missing, and its
    # absence cost a whole render: the modifiers were written INTO the path --
    # "caveman.png|overlay|tag_ice_burg.png" -- which is not a filename, so
    # PopTracker drew nothing and the entire Costumes row came up blank. Mods
    # belong in `img_mods`, and an img that is not a file on disk is now a
    # failure rather than an empty square somebody has to notice.
    missing, piped = [], []
    for it in items:
        for src in [it] + list(it.get("stages", [])):
            for field in ("img", "disabled_img"):
                v = src.get(field)
                if not v:
                    continue
                if "|" in v:
                    piped.append(f"{it.get('codes')}: {field}={v}")
                elif not os.path.exists(os.path.join(pack, v)):
                    missing.append(f"{it.get('codes')}: {field}={v}")
    check("no image path carries modifiers -- those go in img_mods",
          not piped, "; ".join(sorted(set(piped))[:3]))
    check("every image an item names is a file that exists",
          not missing, "; ".join(sorted(set(missing))[:3]))


def _costume_order(pack):
    """Stage index -> the costume art file it should carry.

    TAZ_COSTUME_ORDER comes out of the world through taz_tracker_gen, so this
    is the world's answer arriving by the only route the pack itself uses.
    items.json writes the booth stages in that order, and the two agreeing is
    what nothing at runtime could ever notice: a badge would simply show the
    wrong costume, on every level, and look entirely normal.
    """
    src = open(os.path.join(pack, "scripts", "ap_logic.lua"),
               encoding="utf-8").read()
    body = re.search(r"TAZ_COSTUME_ORDER\s*=\s*\{(.*?)\n\}", src, re.S)
    names = re.findall(r'"([^"]+)"', body.group(1) if body else "")
    # The art file is not the slug: Tarzan's picture is still caveman.png,
    # which is the rename session 26 left behind.
    art = {"Tarzan": "caveman.png"}
    return {i + 1: art.get(n, slug(n) + ".png") for i, n in enumerate(names)}


def _level_order(pack):
    """Level name -> its stage index, read out of the generated Lua.

    ap_logic.lua's TAZ_LEVEL_NAMES is built from the world by
    taz_tracker_gen, so this is the world's answer arriving by the only route
    the pack itself uses. items.json writes the costume stages in the same
    order, and that is the thing being checked.
    """
    src = open(os.path.join(pack, "scripts", "ap_logic.lua"),
               encoding="utf-8").read()
    body = re.search(r"TAZ_LEVEL_NAMES\s*=\s*\{(.*?)\n\}", src, re.S)
    names = re.findall(r'"([^"]+)"', body.group(1) if body else "")
    return {n: i + 1 for i, n in enumerate(names)}


if __name__ == "__main__":
    raise SystemExit(main())
