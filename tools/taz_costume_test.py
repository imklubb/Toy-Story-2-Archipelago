#!/usr/bin/env python3
"""taz_costume_test.py -- the random-costume option, offline.

    py -3.13 tools\taz_costume_test.py
    py -3.13 tools\taz_costume_test.py sim     one seed of each mode, readably

No emulator, no ROM, no save file, no server. It does NOT import
BaseClasses, so unlike taz_dl_test.py it runs from anywhere.

WHAT IT EXERCISES, and which half
---------------------------------
Section 2 of the handoff: "when you add a case, ask which half it exercises --
the reasoning, or the reading that feeds it". Both halves are here:

  the reading   `costume_tables_agree()` parses game.py's OWN SOURCE and
                compares its two literals against logic.py's one table. That
                is the half that was unenforced -- LEVEL_COSTUME (ids) and
                LEVEL_COSTUME_NAME (names) were two hand-written copies of one
                fact with nothing checking them, and this is what stops them
                drifting.
  the reasoning the derangement property, the "anything goes" freedom of
                Completely Random, determinism from the seed, and the round
                trip through slot data.

THE ROUND TRIP IS THE IMPORTANT ONE. Universal Tracker regenerates the world
and reads the mapping back out of slot data; if the two disagree the tracker
judges the wrong checks reachable. Slot data is JSON, which has no integer
keys, so the map goes out as strings and must come back as ints -- that is
asserted explicitly rather than assumed.
"""

import importlib.util
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = HERE
while _ROOT != os.path.dirname(_ROOT):
    if os.path.isdir(os.path.join(_ROOT, "worlds", "tazwanted")):
        break
    _ROOT = os.path.dirname(_ROOT)
WORLD = os.path.join(_ROOT, "worlds", "tazwanted")

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


def load_logic():
    """logic.py alone, without Archipelago.

    It does `D = I = O = R = T = _sys.modules[__name__]`, so it has to be in
    sys.modules under its own name BEFORE exec_module or that line raises
    KeyError. Getting this wrong looks like a broken module rather than a
    broken loader, so it is worth the comment.
    """
    p = os.path.join(WORLD, "logic.py")
    if not os.path.exists(p):
        sys.exit(f"  logic.py not found at {p}")
    spec = importlib.util.spec_from_file_location("tazlogic", p)
    m = importlib.util.module_from_spec(spec)
    sys.modules["tazlogic"] = m
    spec.loader.exec_module(m)
    return m


def cmd_sim(L):
    for mode in L.COSTUME_MODES:
        m = L.costume_map(mode, random.Random(20260811))
        print(f"\n  {mode}")
        for lid in sorted(m):
            van = L.LEVEL_COSTUME_NAME[lid]
            print(f"    level {lid:2d}  {L.LEVEL_IDS[lid]:<26}  {m[lid]:<20}"
                  + ("  (its own)" if m[lid] == van else ""))
        bad = L.costume_map_problems(m, mode)
        print(f"    -> {bad or 'valid'}")
    print()
    return 0


def main():
    L = load_logic()
    if len(sys.argv) > 1 and sys.argv[1] == "sim":
        return cmd_sim(L)

    print("\n  the two tables, against each other\n")
    bad = L.costume_tables_agree()
    check("game.py's LEVEL_COSTUME and COSTUME_NAMES match logic.py's "
          "COSTUME_LEVELS", not bad, "; ".join(bad))
    check("COSTUME_LEVELS covers 11 levels", len(L.COSTUME_LEVELS) == 11,
          str(len(L.COSTUME_LEVELS)))
    check("no level appears twice",
          len({x[0] for x in L.COSTUME_LEVELS}) == 11)
    check("no costume id appears twice",
          len({x[1] for x in L.COSTUME_LEVELS}) == 11)
    check("no costume name appears twice",
          len({x[2] for x in L.COSTUME_LEVELS}) == 11)
    # every costume the item pool ships must be placeable, and vice versa
    pool = set(L.COSTUMES)
    named = {x[2] for x in L.COSTUME_LEVELS}
    check("every item in COSTUMES is a costume some booth can give",
          pool <= named, "; ".join(sorted(pool - named)))
    # The comment above location_rules says the hub's Christmas Reindeer "is
    # not an item". It IS -- COSTUMES lists all eleven. The rule that gates on
    # it is therefore live, not dead, which is worth knowing before anyone
    # "cleans up" that branch on the strength of the comment.
    check("the item pool and the booths name exactly the same 11 costumes",
          pool == named,
          f"only in pool {sorted(pool - named)}, only in booths "
          f"{sorted(named - pool)}")

    print("\n  the option\n")
    check("the default is off", L.normalise()["random_costumes"] == "off")
    check("a nonsense value falls back to off",
          L.normalise({"random_costumes": "banana"})["random_costumes"] == "off")
    for mode in L.COSTUME_MODES:
        check(f"{mode!r} survives normalise",
              L.normalise({"random_costumes": mode})["random_costumes"] == mode)

    print("\n  off changes nothing\n")
    m = L.costume_map("off", random.Random(1))
    check("off is exactly the vanilla pairing", m == L.LEVEL_COSTUME_NAME)
    # and it must not consume the rng, or turning the option on would shift
    # every other random decision in the seed
    r1, r2 = random.Random(7), random.Random(7)
    L.costume_map("off", r1)
    check("off rolls nothing, so an unshuffled seed is unchanged",
          r1.random() == r2.random())

    print("\n  1 for 1 is a derangement\n")
    allnames = sorted(L.LEVEL_COSTUME_NAME.values())
    worst = []
    for seed in range(300):
        mp = L.costume_map("one_for_one", random.Random(seed))
        if sorted(mp.values()) != allnames:
            worst.append(f"seed {seed}: not a bijection")
        fixed = [l for l, n in mp.items() if n == L.LEVEL_COSTUME_NAME[l]]
        if fixed:
            worst.append(f"seed {seed}: kept its own at {fixed}")
    check("300 seeds are all bijections with no level keeping its own",
          not worst, "; ".join(worst[:3]))
    check("and costume_map_problems agrees with all 300",
          not any(L.costume_map_problems(
              L.costume_map("one_for_one", random.Random(s)), "one_for_one")
              for s in range(300)))

    print("\n  completely random is genuinely unconstrained\n")
    dupes = vanilla = missing = 0
    for seed in range(300):
        mp = L.costume_map("completely_random", random.Random(seed))
        vals = list(mp.values())
        dupes += len(vals) != len(set(vals))
        vanilla += any(n == L.LEVEL_COSTUME_NAME[l] for l, n in mp.items())
        missing += len(set(vals)) < 11
    check("repeats do occur", dupes > 0, f"{dupes}/300 seeds")
    check("a level keeping its own does occur", vanilla > 0,
          f"{vanilla}/300 seeds")
    check("a costume missing from the seed does occur", missing > 0,
          f"{missing}/300 seeds -- this is intended, do not constrain it")
    check("every level is still assigned something",
          all(set(L.costume_map("completely_random", random.Random(s)))
              == set(L.COSTUME_LEVEL_IDS) for s in range(300)))

    print("\n  determinism, and the slot-data round trip\n")
    for mode in L.COSTUME_MODES:
        a = L.costume_map(mode, random.Random(99))
        b = L.costume_map(mode, random.Random(99))
        check(f"{mode}: the same seed gives the same mapping", a == b)
    mp = L.costume_map("one_for_one", random.Random(4242))
    wire = json.loads(json.dumps({str(k): v for k, v in mp.items()}))
    back = {int(k): v for k, v in wire.items()}
    check("the map survives JSON with its integer level keys intact",
          back == mp, f"{sorted(back)[:4]}...")
    check("and a str-keyed map is NOT accidentally equal to the int one",
          wire != mp, "if these compared equal the round trip would be untested")

    print("\n  the rules follow the mapping\n")
    opt = L.normalise({"random_costumes": "one_for_one"})
    catchers = {}
    vanilla_rules = L.location_rules("open", opt, "standard", catchers)
    shuffled = L.location_rules("open", opt, "standard", catchers,
                                costumes=mp)
    check("location_rules accepts a costume map",
          isinstance(shuffled, dict))
    check("with no map it still produces the 1.0.1 rules",
          set(vanilla_rules) == set(
              L.location_rules("open", opt, "standard", catchers,
                               costumes=L.LEVEL_COSTUME_NAME)))
    check("a bad mapping is reported rather than silently used",
          L.costume_map_problems({3: "Nonexistent Costume"}, "off"))

    print("\n  what the client relies on\n")
    # The client turns the seed's {level: name} into {level: id} to lock
    # booths with, and hands that to enforce_costumes. Both directions have to
    # be total over the 11, or a booth silently stops being lockable.
    ids = {lid: L.COSTUME_ID_BY_NAME[nm] for lid, nm in mp.items()}
    check("every name in a shuffled map converts to a costume id",
          len(ids) == 11, str(sorted(ids)))
    check("and the ids are the ones the game's own tables use",
          set(ids.values()) == set(L.LEVEL_COSTUME_ID.values()))
    check("the phantom id 0x2 is not a real costume, so locking cannot "
          "collide with one", 0x2 not in set(L.LEVEL_COSTUME_ID.values()))
    # the guard the client uses before trusting slot data
    check("a map missing a level is rejected",
          L.costume_map_problems({k: v for k, v in list(mp.items())[:5]}, "off"))
    check("a map with an unknown costume is rejected",
          L.costume_map_problems({**mp, 3: "Space Marine"}, "off"))
    check("a 1-for-1 map that kept a level's own costume is rejected",
          L.costume_map_problems(dict(L.LEVEL_COSTUME_NAME), "one_for_one"))
    check("the same map is accepted when the mode is completely_random",
          not L.costume_map_problems(dict(L.LEVEL_COSTUME_NAME),
                                     "completely_random"))

    print(f"\n  {_fails} failure(s)\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
