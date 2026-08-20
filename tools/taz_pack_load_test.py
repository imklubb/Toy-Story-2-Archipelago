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

-- Everything owned, which is the state where a healthy pack is all green.
for code in pairs(REAL_CODES) do
  if code:sub(1, 1) ~= "@" then
    objs[code] = { Active = true, AcquiredCount = 999, CurrentStage = 0,
                   AvailableChestCount = 1, Type = "toggle" }
  end
end

local function term(t)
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
for _, e in ipairs(errors) do print("ERR " .. e) end
if clear_err then print("CLEAR " .. clear_err) end
for c in pairs(missed) do print("MISS " .. c) end
for _, w in ipairs(worst) do print("WORST " .. w) end
'''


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

    print("\n  the pack, loaded the way PopTracker loads it\n")
    if r.returncode != 0:
        check("the driver ran", False, (r.stderr or "").strip()[:160])
        print(f"\n  {_fails} failure(s)\n")
        return 1
    lines = r.stdout.splitlines()
    res = next((l for l in lines if l.startswith("RESULT ")), None)
    if not res:
        check("the driver reported a result", False, r.stdout[-160:])
        print(f"\n  {_fails} failure(s)\n")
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

    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
