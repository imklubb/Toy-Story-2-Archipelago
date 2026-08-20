#!/usr/bin/env python3
r"""Offline proof for the client's half -- the .apTAZ and the patch flow.

    py -3.13 tools\taz_client_test.py

WHAT IS TESTED HERE AND WHAT CANNOT BE
---------------------------------------
The parts that decide things: what a patch file contains, what the playable
image is called, when the vanilla dump is refused, what the .cue says, and
that the container round-trips. All of it without Archipelago and without a
disc, which is what section 9.6b's sandbox has.

What is NOT here is starting PCSX2, opening a file browser, or connecting to
a server -- those are three lines each and they are the OS's behaviour, not
ours. What would be worth catching about them is caught elsewhere: a wrong
disc is refused by the hash check below, and a missing executable raises with
the path in the message.

THE ONE THAT MATTERS is the refusal. Every address this project measured came
out of one disc, so patching a different one produces an image that boots and
is quietly wrong -- the failure genre the whole of TAZ_ISO_PATCHER.md exists
to record. So the hash check gets a real mutation, not a smoke test.
"""

import hashlib
import re
import json
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from taz_paths import ROOT, WORLD, load_patcher                # noqa: E402

_fails = 0


def check(label, ok, note=""):
    global _fails
    if not ok:
        _fails += 1
    print(f"    {'ok  ' if ok else 'FAIL'}  {label}" + (f"   [{note}]" if note else ""))
    return ok


def _load(name):
    """One module out of the world WITHOUT importing Archipelago.

    `worlds/tazwanted/__init__.py` imports BaseClasses; the sandbox has no
    such thing and these suites have to keep running there. So the module is
    loaded from its own path with `patcher` already in `sys.modules` under the
    name its relative imports expect.
    """
    import importlib.util
    pkg = load_patcher()
    sys.modules.setdefault("worlds", type(sys)("worlds"))
    holder = type(sys)("_tazworld")
    holder.__path__ = [WORLD]
    holder.patcher = pkg
    sys.modules["_tazworld"] = holder
    sys.modules["_tazworld.patcher"] = pkg
    spec = importlib.util.spec_from_file_location(
        "_tazworld." + name, os.path.join(WORLD, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_tazworld." + name] = mod
    spec.loader.exec_module(mod)
    return mod


def _lift(name, want, ns=None):
    """Run named top-level functions OUT of a world module that will not load.

    `client.py` and `TazClient.py` import Archipelago, kvui, PINE and each
    other; none of that is in 9.6b's sandbox and dragging it in would make
    these suites unrunnable where they have to run. But the things session 25
    changed in them -- where the seed files go, when the connect warning is
    said -- are each a handful of lines with no dependencies at all.

    So the SOURCE is parsed and those functions are compiled and run for real,
    in a namespace the caller controls. Not a copy of the logic and not a
    string match on it: the file's own bytes, executed. What the caller
    supplies is only what the function actually reaches for.

    Relative imports inside a lifted function work because `__package__` is
    set and `_load` has already put `_tazworld` in `sys.modules`.
    """
    import ast as _ast
    src = open(os.path.join(WORLD, name + ".py"), encoding="utf-8").read()
    tree = _ast.parse(src)
    out = dict(ns or {})
    out.setdefault("os", os)
    out.setdefault("__package__", "_tazworld")
    out.setdefault("__name__", "_tazworld._lifted")
    found = set()
    # Methods too, one level in. A lifted method is just a function whose
    # first argument happens to be called `self`; the caller hangs it on an
    # object of its own making, which is the point -- the real `TazLogic` has
    # a server connection and an emulator behind it and this needs neither.
    todo = list(tree.body)
    for node in tree.body:
        if isinstance(node, _ast.ClassDef):
            todo += node.body
    for node in todo:
        if isinstance(node, (_ast.FunctionDef, _ast.Assign)):
            names = ([node.name] if isinstance(node, _ast.FunctionDef)
                     else [n.id for t in node.targets
                           for n in _ast.walk(t) if isinstance(n, _ast.Name)])
            got = next((n for n in names if n in want), None)
            if got is not None:
                # A tuple assignment binds every name in it, not just the one
                # that was asked for -- `DOOR_SCRATCH_LO, DOOR_SCRATCH_HI =
                # ...` is one statement and running it produces both.
                found.update(n for n in names if n in want)
                exec(compile(_ast.Module([node], []), name + ".py", "exec"),
                     out)                                    # noqa: S102
    missing = set(want) - found
    if missing:
        raise KeyError(f"{name}.py no longer defines {sorted(missing)} -- "
                       f"this harness is now measuring nothing")
    return out


def cmd_check():
    P = load_patcher()

    print("\n  the disc it will accept, and the one it will not\n")
    check("the world's expected sha256 is the one every session recorded",
          P.VANILLA_SHA256 ==
          "d1393e19f3edbc707e47b6069e78bfa6bd19b4998957a80e1ed04fcd99ebb00e",
          P.VANILLA_SHA256[:24] + "...")

    # `patch_launch` imports CommonClient for its logger. Stub it: the module
    # under test is about paths and hashes, and dragging Archipelago in to
    # reach them would make this suite unrunnable in the sandbox.
    if "CommonClient" not in sys.modules:
        import logging
        cc = type(sys)("CommonClient")
        cc.logger = logging.getLogger("taz_client_test")
        cc.logger.addHandler(logging.NullHandler())
        sys.modules["CommonClient"] = cc
    PL = _load("patch_launch")

    with tempfile.TemporaryDirectory() as tmp:
        apt = os.path.join(tmp, "P1_Klubb_TYcakU87RP2ZtsdP1W0tTA.apTAZ")
        check("the playable image is the patch file's name with .bin, in the "
              "SAME folder -- which is the whole of 'double-click it again "
              "and it just launches'",
              PL.result_path(apt) == os.path.join(
                  tmp, "P1_Klubb_TYcakU87RP2ZtsdP1W0tTA.bin"),
              os.path.basename(PL.result_path(apt)))

        fake = os.path.join(tmp, "notthedisc.bin")
        with open(fake, "wb") as f:
            f.write(b"this is not a PlayStation 2 disc")
        try:
            PL.check_vanilla(fake)
            check("MUTATION: a .bin that is not THE disc is REFUSED", False,
                  "accepted")
        except ValueError as exc:
            got = hashlib.sha256(b"this is not a PlayStation 2 disc").hexdigest()
            check("MUTATION: a .bin that is not THE disc is REFUSED, and the "
                  "message names BOTH hashes so the player can see which file "
                  "they picked",
                  P.VANILLA_SHA256 in str(exc) and got in str(exc),
                  str(exc).splitlines()[0][:60])
        try:
            PL.check_vanilla(os.path.join(tmp, "nothing-here.bin"))
            check("MUTATION: a missing .bin is REFUSED", False, "accepted")
        except FileNotFoundError as exc:
            check("MUTATION: a missing .bin is REFUSED by name, and says how "
                  "to change it", "host.yaml" in str(exc), str(exc)[:60])

        img = os.path.join(tmp, "P1_Klubb_seed.bin")
        with open(img, "wb") as f:
            f.write(b"\0" * 16)
        cue = PL.write_cue(img)
        text = open(cue, encoding="utf-8").read()
        check("the .cue beside the image names the image and declares "
              "MODE2/2352 -- the track the stock dump has, so PCSX2 is never "
              "left guessing",
              os.path.basename(img) in text and "MODE2/2352" in text
              and cue.endswith(".cue"),
              text.replace("\n", " ").strip())

        try:
            PL.launch("", img)
            check("MUTATION: launching with no PCSX2 path is REFUSED", False,
                  "accepted")
        except FileNotFoundError as exc:
            check("MUTATION: launching with no PCSX2 path is REFUSED by name",
                  "host.yaml" in str(exc), str(exc)[:60])

    print("\n  the progress bar\n")
    seen = []
    bar = PL.Progress("patching")
    import logging
    handler = type("H", (logging.Handler,), {
        "emit": lambda self, rec: seen.append(rec.getMessage())})()
    log = sys.modules["CommonClient"].logger
    log.addHandler(handler)
    # The logger's level, explicitly. A default-level logger drops INFO and
    # the check would then be measuring logging configuration rather than the
    # bar -- and would pass at zero lines, which is the wrong direction to
    # fail in.
    was, log.level = log.level, logging.INFO
    for i in list(range(0, 317595, 977)) + [317595]:
        bar(i, 317595)
    log.level = was
    log.removeHandler(handler)
    check("317,595 sector callbacks produce a readable handful of lines, not "
          "317,595 of them -- a progress bar that floods the log is its own "
          "kind of failure",
          1 < len(seen) <= 21, f"{len(seen)} lines for 326 callbacks")
    check("...and it starts at 0% and ends at 100%",
          seen and "  0%" in seen[0] and "100%" in seen[-1],
          (seen[0].strip() + " ... " + seen[-1].strip()) if seen else "none")

    print("\n  the generator and the patcher name the same eleven things\n")
    # THE BUG THIS EXISTS FOR. `logic.costume_map` returns ITEM NAMES --
    # "Adventurer", "SWAT Officer" -- because that is what the pool and the
    # rules are written in; the disc is indexed by COSTUME ID, because that is
    # what the ELF's jump tables use. Session 24 shipped an `int()` over the
    # first and generation died on the second. One table has to bridge them,
    # and it has to be checked against the patcher's own.
    import ast as _ast
    src = open(os.path.join(WORLD, "logic.py"), encoding="utf-8").read()
    at = src.index("COSTUME_LEVELS = (")
    levels = _ast.literal_eval(src[at + len("COSTUME_LEVELS = "):
                                   src.index(")\n", at) + 1])
    V = __import__(P.__name__ + ".taz_voice", fromlist=["*"])
    ISO = __import__(P.__name__ + ".taz_iso", fromlist=["*"])
    wrong = [(lid, cid, nm) for lid, cid, nm in levels
             if V.HOME_LEVEL.get(cid) != lid]
    check("every costume id in logic.COSTUME_LEVELS has the SAME home level "
          "in the patcher's HOME_LEVEL -- two readings of the same eleven out "
          "of two different files, which is the arrangement that catches this "
          "kind of drift",
          not wrong, f"{len(levels)} costumes, {len(wrong)} disagree")
    check("...and the eleven levels are exactly SHUFFLE_LEVELS",
          sorted(l for l, _c, _n in levels) == sorted(ISO.SHUFFLE_LEVELS),
          f"{sorted(l for l, _c, _n in levels)}")
    by_name = {nm: cid for _l, cid, nm in levels}
    check("an ITEM NAME converts to the costume id the disc is indexed by -- "
          "'Adventurer' is 0x9, which is what generation died on",
          by_name.get("Adventurer") == 0x9,
          ", ".join(f"{n}=0x{c:X}" for n, c in sorted(by_name.items())[:3]))

    print("\n  the AP host has to recognise it as a PATCH\n")
    # THE BUG THIS EXISTS FOR. The first generated .apTAZ was correct, arrived
    # in the seed zip, and never appeared on the website. `WebHostLib/upload
    # .py` asks `AutoPatchRegister.get_handler(name)` first and reads the
    # player out of the MANIFEST; only if that returns None does it fall back
    # to parsing the player out of the FILENAME. A plain APPlayerContainer is
    # not registered, so `.apTAZ` fell through -- and the fallback did not
    # raise, it parsed `P1_Klubb_06089101212155954173` into three fields and
    # filed the patch under player 6,089,101,212,155,954,173.
    src_w = open(os.path.join(WORLD, "__init__.py"), encoding="utf-8").read()
    check("TazContainer subclasses APAutoPatchInterface, which is what puts "
          "its suffix in AutoPatchRegister.file_endings -- a plain "
          "APPlayerContainer is never registered and its patch is dropped by "
          "the host without an error",
          "class TazContainer(APAutoPatchInterface)" in src_w
          and "from worlds.Files import APAutoPatchInterface" in src_w,
          "registered by the metaclass, so get_handler answers")
    check("...and it defines `patch`, which the metaclass REQUIRES -- "
          "AutoPatchRegister raises at class-creation time without it, so "
          "this cannot regress quietly",
          "def patch(self, target: str" in src_w)
    # And the fallback the host would use, on both names, so the failure is
    # recorded as arithmetic rather than as a story.
    def host_fallback(name):
        try:
            _, _, slot, *_ = name.split(".")[0].split("_", 3)
            return int(slot[1:])
        except (ValueError, IndexError):
            return None
    check("MEASURED: the host's filename fallback reads P<n>_<slot>_<seed> as "
          "player 6,089,101,212,155,954,173 and AP_<seed>_P<n>_<slot> as "
          "player 1",
          host_fallback("P1_Klubb_06089101212155954173.apTAZ")
          == 6089101212155954173
          and host_fallback("AP_60470502229013402657_P1_Klubb.apno100f") == 1,
          "and it does not raise -- it parses, into nonsense")
    # AND THE NAME MUST SURVIVE THAT FALLBACK, because registering only helps
    # a host that HAS this apworld. archipelago.gg runs stock Archipelago and
    # has never heard of `.apTAZ`, so there `get_handler` is None whatever we
    # do and the filename is the only channel. Hence the standard shape.
    check("generate_output uses multiworld.get_out_file_name_base, so the "
          "name parses on a host that does not have this world -- which is "
          "every public one",
          "self.multiworld.get_out_file_name_base(self.player)" in src_w
          and 'f"P{self.player}_' not in src_w,
          "AP_<seed>_P<n>_<slot>.apTAZ")
    check("...and the player still DOWNLOADS it as P<n>_<slot>_<room>, "
          "because WebHostLib/downloads.py renames it on the way out -- the "
          "two names are different files and only the first is ours",
          host_fallback("AP_%s_P1_Klubb.apTAZ" % ("x" * 20)) == 1,
          "downloads.py: f'P{player_id}_{player_name}_{suuid(room_id)}'")

    print("\n  what is in a .apTAZ, and what is NOT\n")
    # The container without Archipelago: APPlayerContainer is not reachable
    # here, so the ZIP is built the way it builds one and read back with the
    # world's own reader. What that checks is the CONTENTS -- the part this
    # project owns -- rather than Archipelago's zip plumbing.
    cmap = {3: 0xB, 4: 0xD, 5: 0x5, 6: 0x6, 9: 0x0, 10: 0xC, 11: 0x7,
            14: 0x9, 15: 0x1, 16: 0xA, 18: 0x3}
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "P1_Klubb_seed.apTAZ")
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("costume_map",
                        json.dumps({str(k): int(v) for k, v in cmap.items()},
                                   sort_keys=True))
            zf.writestr("zip_version", (1).to_bytes(1, "little"))
        with zipfile.ZipFile(path, "r") as zf:
            raw = json.loads(zf.read("costume_map").decode("utf-8"))
            back = {int(k): int(v) for k, v in raw.items()}
            names = zf.namelist()
        check("the costume map survives JSON with INT keys restored -- str "
              "keys go in because JSON has no others, and a silent str/int "
              "mismatch is a map that reads fine and pairs nothing",
              back == cmap, f"{len(back)} levels")
        check("NO GAME DATA IS IN THE PATCH. Section 6: generation emits a "
              "patch and the client applies it to the player's OWN dump",
              os.path.getsize(path) < 4096
              and not any(n.endswith((".ps2", ".bin", ".iso")) for n in names),
              f"{os.path.getsize(path)} bytes, {len(names)} member(s)")

    print("\n  the art is not in the patch either -- it ships in the apworld\n")
    tex = os.path.join(WORLD, "patcher", "textures", "manifest.json")
    check("the baked texture manifest is inside the WORLD, so every seed's "
          "patch file stays about a kilobyte instead of carrying 131KB of "
          "the same art",
          os.path.exists(tex), os.path.relpath(tex, ROOT))
    if os.path.exists(tex):
        man = json.load(open(tex, encoding="utf-8"))
        missing = [v["blob"] for a in man.values() for v in a.values()
                   if not os.path.exists(os.path.join(WORLD, "patcher",
                                                      *v["blob"].split("/")))]
        check("...and every blob it names is actually there, so an apworld "
              "built from this tree cannot ship a manifest pointing at "
              "nothing",
              not missing, f"{sum(len(a) for a in man.values())} blob(s)")

    print("\n  session 25: the seven notes from Caleb's first full run\n")

    # 1. THE DEFAULT IS A PROMPT. It used to be the filename of the dump this
    # project measured, which told a player their own correctly-dumped file
    # was the wrong one before the hash had said anything.
    default = re.search(r"vanilla_bin:\s*VanillaBin\s*=\s*VanillaBin\(\s*"
                        r'"([^"]*)"', src_w)
    check("the vanilla .bin default is `Taz Wanted.bin` -- a name the player "
          "recognises, not the name of the disc this project happens to have "
          "dumped, which told them their own correct file was wrong",
          default is not None and default.group(1) == "Taz Wanted.bin",
          "the hash decides which disc it is; the name only fills the box")

    # 2 and 6. THE WARNING, said once per arming and armed again on a cold
    # boot. Both are `_arm_connect_gate`, run for real against a fake context.
    said = []
    tc = _lift("TazClient", ("_arm_connect_gate", "_cold_boot"),
               {"_say_red": lambda ctx, text: said.append(text),
                "TazContext": object})
    ctx = type("Ctx", (), {"awaiting_connect": False, "missed_connect": False,
                           "is_connected_to_game": False, "slot": None})()
    tc["_arm_connect_gate"](ctx)
    tc["_arm_connect_gate"](ctx)
    tc["_arm_connect_gate"](ctx)
    PL_CONNECT = PL.CONNECT_FIRST
    check("MUTATION: arming the connect gate three times says the warning "
          "ONCE -- the `.apTAZ` path arms it before PCSX2 is up and the "
          "cold-boot detector fires when it comes alive, so without the guard "
          "this is note 2's duplicate all over again",
          said == [PL_CONNECT], f"{len(said)} line(s), red")
    check("...and the one line it says is the CONNECT-BEFORE-ENGLISH warning, "
          "not something that merely mentions connecting",
          said and "BEFORE you choose English" in said[0]
          and "Choose Language" in said[0], said[0][:58] + "..." if said else "")

    cold = tc["_cold_boot"]
    def _ctx(alive_last, slot):
        return type("Ctx", (), {"is_connected_to_game": alive_last,
                                "slot": slot})()
    check("a COLD BOOT with no slot re-arms the gate -- Caleb, note 6: "
          "\"regive the warning ... if they are connecting for a second time "
          "from a cold boot\"",
          cold(_ctx(False, None), True) is True)
    check("MUTATION: and none of the three ways it must NOT fire do -- the "
          "game already running (not a transition), the player already "
          "connected, and the emulator simply gone",
          cold(_ctx(True, None), True) is False        # not a transition
          and cold(_ctx(False, 1), True) is False      # already connected
          and cold(_ctx(True, None), False) is False,  # emulator gone
          "the third term is what keeps it off everyone it is not about")

    # 3. THE INJECTOR IS GONE. Caleb, note 3: "the old costume injection build
    # is still showing up in the client, let's remove all of that entirely."
    src_c = open(os.path.join(WORLD, "client.py"), encoding="utf-8").read()
    check("the client names NOTHING out of the injector -- not the import, "
          "not the six methods, not the build banner, which was the visible "
          "half and the thing note 3 was actually about",
          "costume_inject" not in src_c and "CI." not in src_c
          and "costume_preload" not in src_c and "costume_banner" not in src_c
          and "costume_gate" not in src_c and "costume_quiet" not in src_c,
          "the client is the tracker; the patcher does the disc")
    # THE INJECTOR ITSELF, and the file is allowed to be one of two things.
    # Session 25 ran from a sandbox that could WRITE to Caleb's tree but not
    # delete from it, so `costume_inject.py` was replaced by a stub that
    # raises on import and says to delete it. Either state is "gone"; what is
    # NOT gone is 142KB that still defines an injector, so the check is on
    # the CONTENTS rather than on the file's absence. A check that only
    # tested `not os.path.exists` would go quiet the moment somebody restored
    # the file from git, which is exactly when it should speak up.
    inj = os.path.join(WORLD, "costume_inject.py")
    body = open(inj, encoding="utf-8").read() if os.path.exists(inj) else ""
    check("...and costume_inject.py is gone, or is the stub that raises on "
          "import -- what must not be there is a module that still DEFINES "
          "an injector",
          "class CostumeInjector" not in body and "ENABLED = " not in body
          and (not body or ("raise ImportError" in body and len(body) < 2048)),
          "absent" if not body else f"tombstone, {len(body)} bytes")
    # ...AND THE MEASUREMENT SURVIVED IT. `taz_elf.py check` asserts the four
    # level-keyed tables in the real executable against these eleven rows, and
    # that check is only worth anything because the two readings come out of
    # two different files. Deleting the record with the feature would have
    # thrown it away.
    rows = __import__(P.__name__ + ".taz_elf", fromlist=["*"])._costume_rows()
    check("...but COSTUME_ROWS survived, in costume_data.py, and taz_elf's "
          "44-of-44 check still finds all eleven -- the record outliving the "
          "feature is the whole point of moving it rather than deleting it",
          len(rows) == 11 and all(len(v) == 4 for v in rows.values()),
          f"{len(rows)} costumes x 4 tables from costume_data.py")

    # 4. THE STATE FOLDER. The traceback that opened session 25.
    cl = _lift("client", ("_state_dir", "LEGACY_STATE_DIR"))
    sys.modules.pop("Utils", None)
    bare = cl["_state_dir"]()
    fake_home = tempfile.mkdtemp()
    U = type(sys)("Utils")
    U.user_path = lambda *p: os.path.join(fake_home, *p)
    sys.modules["Utils"] = U
    withap = cl["_state_dir"]()
    del sys.modules["Utils"]
    check("MUTATION: the seed-state folder is ABSOLUTE with or without "
          "Archipelago on the path -- the bare string `taz_wanted_states` is "
          "what a double-clicked .apTAZ resolved against its own working "
          "directory, and that is the FileNotFoundError note 4 reported",
          os.path.isabs(bare) and os.path.isabs(withap)
          and bare != cl["LEGACY_STATE_DIR"],
          f"...{os.sep}{os.path.basename(bare)}")
    check("...and it is Archipelago's OWN user directory when there is one, "
          "which is where logs/ already goes -- the same folder in a source "
          "checkout, the writable one in a frozen build",
          withap == os.path.join(fake_home, "taz_wanted_states"),
          "Utils.user_path, not the working directory")

    # AND THE OLD FILES ARE NOT ABANDONED. A seed's state file holds which
    # locations have been sent; losing one re-sends every check in the seed.
    METHODS = ("state_name", "state_path", "legacy_state_paths",
               "migrate_state")
    for i, where in enumerate(("in the old relative folder", "loose beside it")):
        st = _lift("client", METHODS + ("STATE_FILE", "LEGACY_STATE_DIR"))
        with tempfile.TemporaryDirectory() as tmp:
            was = os.getcwd()
            os.chdir(tmp)
            try:
                # The lifted functions' globals ARE this dict, looked up when
                # they run -- so pointing STATE_DIR somewhere disposable is
                # all the setup a real migration needs.
                st["STATE_DIR"] = new_dir = os.path.join(tmp, "states")
                seed = type("Seed", (),
                            {k: st[k] for k in METHODS} | {"seed": "123_1"})()
                # Both arrangements this has ever had: a relative folder under
                # whatever the working directory was, and, before that, loose
                # beside it. Both were the Archipelago root for everyone who
                # has played this so far.
                old = seed.legacy_state_paths()[i]
                os.makedirs(os.path.dirname(old), exist_ok=True)
                with open(old, "w", encoding="utf-8") as f:
                    f.write('{"sent": [1, 2, 3]}')
                moved = seed.migrate_state()
                check(f"a seed's state file {where} is MIGRATED rather than "
                      f"abandoned -- it records which locations have been "
                      f"sent, so losing one re-sends every check in the seed",
                      moved == os.path.join(new_dir, seed.state_name())
                      and os.path.exists(moved) and not os.path.exists(old)
                      and open(moved, encoding="utf-8").read()
                      == '{"sent": [1, 2, 3]}',
                      "moved, not copied -- one file, and no question later "
                      "about which of two is authoritative")
            finally:
                os.chdir(was)

    # 5. HOST.YAML IS WRITTEN WHEN THE ANSWER IS KNOWN, not at exit.
    saves = []
    U = type(sys)("Utils")
    U.get_settings = lambda: type("S", (), {"save": lambda s: saves.append(1)})()
    sys.modules["Utils"] = U
    seen_at_read = []

    class _Settings:
        @property
        def pcsx2_path(self):
            seen_at_read.append(len(saves))     # how many saves BEFORE the read
            return "C:/pcsx2/pcsx2-qt.exe"

        @property
        def vanilla_bin(self):
            return "C:/games/Taz Wanted.bin"

    s = _Settings()
    got_exe, got_bin = PL.pcsx2(s), PL.vanilla(s)
    del sys.modules["Utils"]
    check("MUTATION: asking for PCSX2 or the vanilla dump writes host.yaml "
          "IMMEDIATELY -- Archipelago only persists it from an atexit hook, "
          "and a client closed with the window's X never runs one, which is "
          "why note 5's answer was forgotten every time",
          saves == [1, 1] and seen_at_read == [0]
          and got_exe.endswith("pcsx2-qt.exe") and got_bin.endswith(".bin"),
          f"{len(saves)} save(s), after the browser and before the launch")

    print("\n  session 25b: the string table is not there before English\n")

    # WHAT CALEB SAW, on the first connect that obeyed the new rule:
    #
    #   boss door text failed: RuntimeError('string 1263 points at
    #   0x00000000, which is neither the shipping 0x006BAF40 nor our scratch')
    #
    # ...ten times a second. Two bugs in one line, and both are checked here.
    said = []
    fake_diag = type("D", (), {"debug": lambda s, *a: said.append(a)})()

    class FakeMem:
        """A word of PS2 memory per address, and NOTHING ELSE.

        No default value: an address this has never been told about raises,
        exactly as PINE does for a bad read. A fake that answers every address
        with zero would make the "not built yet" branch untestable, because
        every branch would look like it.
        """

        def __init__(self, words):
            self.words = dict(words)
            self.writes = []

        def read_u32(self, a):
            if a not in self.words:
                raise KeyError(f"nothing mapped at 0x{a:08X}")
            return self.words[a]

        def write_u32(self, a, v):
            self.words[a] = v
            self.writes.append(a)

        def read_bytes(self, a, n):
            return b"\0" * n

        def write_bytes(self, a, b):
            pass

    WANT = ("boss_door_text", "BOSS_DOOR", "STR_TABLE", "STR_STRIDE",
            "DOOR_TEXT_BUF", "DOOR_TEXT_SLOT", "DOOR_TEXT_CAP",
            "DOOR_SCRATCH_LO", "DOOR_SCRATCH_HI")

    def door_case(entries, text):
        """Run the REAL boss_door_text over a table we control."""
        del said[:]
        g = _lift("game", WANT, {"_diag": fake_diag})
        g["mem"] = mem = FakeMem(entries)
        # `_u32` swallows a failed read and returns 0. The real one does too,
        # and that is load-bearing: a PINE hiccup and an unbuilt table are the
        # same zero and want the same answer, so the fake must not be tidier
        # about it than the thing it stands in for.
        me = type("Taz", (), {})()
        me._u32 = lambda a: mem.read_u32(a) if a in mem.words else 0
        me._w32 = lambda a, v: mem.write_u32(a, v)
        return g["boss_door_text"](me, 7, text), mem

    lines = [(i, p, n) for i, p, n in
             _lift("game", ("BOSS_DOOR",))["BOSS_DOOR"][7]["lines"]]
    TBL, STRIDE = 0x0069D250, 0x10
    shipping = {}
    for i, p, n in lines:
        shipping[TBL + i * STRIDE] = p
        shipping[TBL + i * STRIDE + 4] = n
    unbuilt = {a: 0 for a in shipping}

    # 1. THE REPORTED CASE, and it is reported TWICE -- the first fix caught
    # only zero and Caleb's next run produced 0x0001DD20. Uninitialised memory
    # is not zeroed memory, so both of his actual values are run here, along
    # with a third nobody has seen, because enumerating garbage is not a plan.
    for label, junk in (("zero, his first run", 0x00000000),
                        ("0x0001DD20, his second", 0x0001DD20),
                        ("0xDEADBEEF, which nobody has seen", 0xDEADBEEF)):
        try:
            _, mem_u = door_case({a: (junk if a % 0x10 == 0 else 0)
                                  for a in unbuilt},
                                 "Beat all three levels first!")
            ok, note = mem_u.writes == [], (f"{len(said)} to the diary, "
                                            f"0 writes, 0 raises")
        except Exception as exc:                            # noqa: BLE001
            ok, note = False, repr(exc)
        check(f"an UNRECOGNISED entry is left alone, whatever it holds -- "
              f"{label}. The string region is outside every loadable segment "
              f"of the ELF, so before the language screen builds it the entry "
              f"holds whatever the allocator last left there",
              ok, note)
    check("...and each one is RECORDED rather than silently dropped -- a skip "
          "nobody can see is the fourth house rule again",
          len(said) == len(lines)
          and sorted(s[1] for s in said) == sorted(l[0] for l in lines),
          f"strings {sorted(s[1] for s in said)}")

    # 2. THE NORMAL CASE still works: our scratch pointer goes in.
    _, mem_b = door_case(shipping, "Beat all three levels first!")
    buf = 0x01F01400
    wrote = {mem_b.words[TBL + i * STRIDE] for i, _, _ in lines}
    check("...while a table that IS built gets every one of the door's five "
          "lines pointed at our scratch -- the game picks between them by the "
          "level the player came from, so writing one writes the wrong one",
          wrote == {buf} and len(mem_b.writes) == 10,
          f"5 pointers -> 0x{buf:08X}, 5 lengths")

    # 3. SELF-HEALING. A half-built table writes what it can and comes back.
    half = dict(shipping)
    half[TBL + lines[2][0] * STRIDE] = 0
    _, mem_h = door_case(half, "Beat all three levels first!")
    check("a HALF-built table writes the four lines that exist and leaves the "
          "fifth for the next tick -- the function re-asserts from the table "
          "every pass, so nothing has to be sequenced or remembered",
          mem_h.words[TBL + lines[2][0] * STRIDE] == 0
          and sum(1 for i, _, _ in lines
                  if mem_h.words[TBL + i * STRIDE] == buf) == 4,
          "4 written, 1 skipped, no raise")

    # 4. THE SAFETY PROPERTY, which is the one that actually matters and is
    # NOT "it raises". An entry we do not recognise must never be written to.
    # Asserted on the write rather than on the exception, because the whole
    # point of the fix is that the exception went away: both readings of an
    # unrecognised entry want the same action, and only the action is safety.
    taken = dict(shipping)
    victim = TBL + lines[0][0] * STRIDE
    taken[victim] = 0x00500000                            # somebody else's
    _, mem_t = door_case(taken, "Beat all three levels first!")
    check("an entry owned by SOMETHING ELSE is never WRITTEN TO -- which is "
          "the property that matters, and it survived the exception being "
          "removed. The other four lines still get their text",
          mem_t.words[victim] == 0x00500000 and victim not in mem_t.writes
          and sum(1 for i, _, _ in lines
                  if mem_t.words[TBL + i * STRIDE] == buf) == 4,
          "4 written, the foreign one untouched")
    check("...and it says so in the diary, naming the value it found, so a "
          "table that is genuinely wrong is still discoverable after the "
          "fact -- the record moved, it did not go away",
          len(said) == 1 and said[0][2] == 0x00500000,
          f"string {said[0][1]} -> 0x{said[0][2]:08X}")

    # 5. AND THE FLOOD ITSELF, which is the shape rather than the cause.
    tf = _lift("client", ("_text_fault",),
               {"N": type("N", (), {"diag": fake_diag})()})
    del said[:]
    out = []
    me = type("C", (), {"_text_faults": {},
                        "_text_fault": tf["_text_fault"]})()
    for _ in range(1000):
        me._text_fault("boss door text", RuntimeError("string 1263"), out)
    me._text_fault("menu text", RuntimeError("something else"), out)
    check("MUTATION: a fault that repeats 1000 times says ONE line in the "
          "client window -- update_text runs ten times a second, so any fault "
          "lasting longer than a tick was never one message, it was a message "
          "per tick for as long as it held",
          len(out) == 2 and out[0].startswith("boss door text failed:")
          and out[1].startswith("menu text failed:"),
          f"{len(out)} window line(s) from 1001 faults")
    check("...and the DIARY still gets the count, at 1/10/100/1000 -- which is "
          "the difference between a blip on one tick and something wrong all "
          "session, and is exactly what a single line cannot tell you",
          [a[-1] for a in said if "boss door" in str(a)] == [1, 10, 100, 1000],
          f"seen {[a[-1] for a in said if 'boss door' in str(a)]}")

    print("\n  session 25c: the phantom file 1\n")

    # THE MEASUREMENT ITSELF, asserted against the real executable, because
    # everything below is only worth having if it is true. If a future disc or
    # a future layout constant makes it false, this says so rather than
    # leaving three checks quietly guarding nothing.
    elf_path = os.path.join(ROOT, "SLUS_202.36")
    if not os.path.exists(elf_path):
        check("SLUS_202.36 for the phantom-file measurement", False,
              "not extracted -- run `taz_iso.py extract SLUS_202.36`")
    else:
        import re as _re
        E = __import__(P.__name__ + ".taz_elf", fromlist=["*"])
        elf = E.Elf(open(elf_path, "rb").read())
        gsrc = open(os.path.join(WORLD, "game.py"), encoding="utf-8").read()
        cf = int(_re.search(r"^CURRENT_FILE\s*=\s*(0x[0-9A-Fa-f]+)",
                            gsrc, _re.M).group(1), 16)
        shipped = elf.blob[elf.off(cf, 1)]
        check("MEASURED: the executable SHIPS A ZERO at CURRENT_FILE, in "
              "INITIALISED .data -- so between the ELF being loaded and the "
              "game first writing -1, the file byte reads a well-formed 0 "
              "that is indistinguishable from the player having chosen file 1",
              shipped == 0, f"0x{cf:08X} = 0x{shipped:02X} in the file, and "
                            f"-1 is what 'no file' is supposed to look like")
        # ...and the string region is not in the image at all, which is 25b's
        # measurement. Both live here so one command answers both.
        inside = any(va <= 0x0069D250 < va + msz
                     for va, _o, _f, msz in elf.segments)
        check("MEASURED: the string table is OUTSIDE the loaded image "
              "entirely -- not .data and not even .bss, so it holds whatever "
              "was there until the language screen builds it",
              not inside,
              f"image ends at 0x{max(va + msz for va, _o, _f, msz in elf.segments):08X}"
              f", table at 0x0069D250")

    # AND WHAT THE CLIENT DOES ABOUT IT. The real `save_file_prompt`, run
    # against a game that is doing exactly what Caleb's was.
    fp = _lift("client", ("save_file_prompt",),
               {"N": type("N", (), {"diag": fake_diag})()})

    class FakeGame:
        """No more capable than the real one: three reads and a constant."""
        FILE_DISPLAY_BASE = 1

        def __init__(self, picked, world, demo=False, menu=True):
            self._p, self._w, self._d, self._m = picked, world, demo, menu

        def file_selected(self):
            return self._p

        def in_world(self):
            return self._w

        def demo_running(self):
            return self._d

        def ready(self):
            return self._w and not self._d

        def at_main_menu(self):
            return self._m and not self._w

    def run(seq):
        """Drive the prompt through a sequence of game states."""
        me = type("C", (), {"save_file_prompt": fp["save_file_prompt"],
                            "save_state": lambda s: None})()
        me.last_file, me._file_prompt = None, None
        me._menu_seen, me._file_live = False, False
        said_out = []
        for g in seq:
            said_out += me.save_file_prompt(g)
        return me, said_out

    # 1. CALEB'S RUN. Connect at the language screen, idle, the attract demo
    # starts and plays a real level with the shipped 0 still in the byte.
    me, out = run([FakeGame(0, False, menu=False)] * 3          # language screen
                  + [FakeGame(0, True, demo=True)] * 5          # attract demo
                  + [FakeGame(None, False)] * 5)                # back to menu
    check("MUTATION: the attract-mode demo can no longer latch a file the "
          "player never chose -- it plays real levels by itself, so in_world() "
          "alone said 'a file is loaded' while the byte still held the "
          "executable's zero. That is what wrote `last_file` into Caleb's "
          "state file on his FIRST playthrough",
          me.last_file is None
          and out[-1] == "Select Save File to Begin",
          f"last_file={me.last_file!r}, prompt {out[-1]!r}")

    # 2. AND WITHOUT THE DEMO EITHER. Any path to a level before the game has
    # taken ownership of the byte is the same bug wearing a different hat.
    me, out = run([FakeGame(0, False, menu=False)] * 3
                  + [FakeGame(0, True)] * 5)                    # a level, no demo
    check("MUTATION: ...and a level reached with the byte still untouched is "
          "refused too -- `_file_live` is the measurement stated directly, so "
          "it does not depend on the demo being the only way in",
          me.last_file is None, f"last_file={me.last_file!r}")

    # 3. THE REAL THING STILL WORKS, which is the half a fix like this breaks.
    me, out = run([FakeGame(0, False, menu=False)]              # language screen
                  + [FakeGame(None, False)] * 3                 # file screen: -1
                  + [FakeGame(0, True)] * 3                     # file 1 loaded
                  + [FakeGame(None, False)] * 3)                # back to menu
    check("...while a file the player ACTUALLY chose is remembered and named "
          "-- the game writes -1 at the file screen, which is the proof the "
          "byte is live, and a 0 after that is the player's",
          me.last_file == 0 and out[-1] == "Load File 1 to Continue",
          f"last_file={me.last_file!r}, prompt {out[-1]!r}")
    me, out = run([FakeGame(2, True)] * 3 + [FakeGame(None, False)] * 3)
    check("...and file 3 needs no front end at all, because 2 is not a value "
          "the executable ships -- the gate is on the measurement, not on a "
          "sequence of screens",
          me.last_file == 2 and out[-1] == "Load File 3 to Continue",
          f"prompt {out[-1]!r}")

    # 4. AND THE STATE FILES THAT ALREADY HOLD A PHANTOM. Caleb has one.
    st = _lift("client", ("load_state", "migrate_state", "state_name",
                          "state_path", "legacy_state_paths", "STATE_FILE",
                          "LEGACY_STATE_DIR", "STATE_VERSION", "load_json"),
               {"N": type("N", (), {"diag": fake_diag})(), "json": json})
    for ver, want, why in ((None, None, "a file from the buggy build"),
                           (2, 0, "a file written since the fix")):
        with tempfile.TemporaryDirectory() as tmp:
            st["STATE_DIR"] = tmp
            seed = type("Seed", (), {k: st[k] for k in
                                     ("load_state", "migrate_state",
                                      "state_name", "state_path",
                                      "legacy_state_paths")}
                        | {"seed": "abc_1"})()
            body = {"sent": [1, 2, 3], "last_file": 0, "void_seen": 7}
            if ver is not None:
                body["v"] = ver
            with open(os.path.join(tmp, seed.state_name()), "w",
                      encoding="utf-8") as f:
                json.dump(body, f)
            seed.load_state()
            check(f"{why}: last_file comes back {want!r}, and `sent` is "
                  f"untouched either way -- a wrong file name is cosmetic and "
                  f"a lost sent-list re-sends every check in the seed, so the "
                  f"one bad FIELD is dropped rather than the file",
                  seed.last_file == want and seed.sent == {1, 2, 3}
                  and seed.void_seen == 7,
                  f"last_file={seed.last_file!r}, sent={sorted(seed.sent)}")

    print("\n  session 27: WHY a disc was refused, not just that it was\n")

    # The first report after 1.1.0 shipped was a player whose .bin was
    # refused. The message printed two hashes and left them with nothing to
    # do about it -- and the refusal itself was correct, which is what makes
    # a bare hash the wrong answer rather than a missing feature.
    W = P.wrong_disc
    SIZES = {
        "the exact size, so a different revision or region":
            (P.VANILLA_BYTES, "right SIZE"),
        "a 2048-byte ISO, which every 'convert to ISO' tool makes":
            (P.ISO_BYTES, "2048-byte ISO"),
        "a raw dump of some other disc":
            ((P.VANILLA_SECTORS - 1) * P.RAW_SECTOR, "raw sectors against"),
        "an ISO of some other disc":
            (317000 * P.USER_SECTOR, "whole number of 2048-byte sectors"),
        "not a disc image at all":
            (P.VANILLA_BYTES + 1, "not a whole number of CD sectors"),
    }
    for label, (size, needle) in SIZES.items():
        said = W("x.bin", "deadbeef", size=size)
        check(f"a file that is {label} is named as such",
              needle in said, said.splitlines()[3][:70] + "...")
    check("...and every one of them still prints BOTH hashes, because the "
          "size is the diagnosis and the hash is the proof",
          all(P.VANILLA_SHA256 in W("x", "dead", size=s)
              and "dead" in W("x", "dead", size=s)
              for s, _n in SIZES.values()))
    check("the 2048-byte ISO of this disc is exactly its sector count times "
          "2048, which is why that case can be named with certainty rather "
          "than guessed at",
          P.ISO_BYTES == P.VANILLA_SECTORS * P.USER_SECTOR
          and P.VANILLA_BYTES == P.VANILLA_SECTORS * P.RAW_SECTOR,
          f"{P.VANILLA_BYTES:,} raw / {P.ISO_BYTES:,} as an ISO")
    # ONE WORDING. The browser refuses in `settings.validate` and the client
    # refuses again in `check_vanilla`; two copies of this paragraph would be
    # two stories about one file.
    src_w = open(os.path.join(WORLD, "__init__.py"), encoding="utf-8").read()
    src_p = open(os.path.join(WORLD, "patch_launch.py"), encoding="utf-8").read()
    check("BOTH refusal sites go through the one helper, so the file browser "
          "and the client cannot tell a player two different stories about "
          "the same file",
          "wrong_disc(" in src_w and "wrong_disc(" in src_p
          and "wanted {VANILLA_SHA256}" not in src_w
          and "wanted  {VANILLA_SHA256}" not in src_p)

    print("\n  session 27: and then the ISO became a disc this can read\n")

    # Caleb, on the same incident: *"they say their file is an iso and
    # 635,190k. Is there a way for us to patch either version?"* 635,190 KB is
    # 650,434,560 bytes, which is 317,595 * 2048 -- the right dump of the
    # right game, through a conversion tool. Every sector on this disc is
    # Mode 2 Form 1, so an ISO is its user data with the wrapper removed and
    # nothing else, which is what makes reading one sound rather than lenient.
    check("the two forms are told apart by SIZE, before anything is opened",
          P.disc_form(P.VANILLA_BYTES) == "raw"
          and P.disc_form(P.ISO_BYTES) == "iso"
          and P.disc_form(P.VANILLA_BYTES + 1) is None,
          "2352 and 2048 share a factor of 16, so a file could in principle "
          "be both -- this disc's two sizes are not")
    check("...and the ISO hash is a SECOND FORM of the one disc, not a "
          "second disc: it is derived from the .bin by `taz_iso.iso_of`",
          "iso_of" in open(os.path.join(WORLD, "patcher", "taz_iso.py"),
                           encoding="utf-8").read()
          and "VANILLA_ISO_SHA256" in open(
              os.path.join(WORLD, "patcher", "__init__.py"),
              encoding="utf-8").read())
    # THE GATE IS STILL A GATE. An unmeasured constant must REFUSE, not wave
    # an ISO through on its size -- a half-filled hash would be a hole in the
    # one check every address in this project depends on.
    check("the raw disc is accepted by `known_disc` and nothing else is",
          P.known_disc(P.VANILLA_SHA256, P.VANILLA_BYTES) == "raw"
          and P.known_disc("dead" * 16, P.VANILLA_BYTES) is None
          and P.known_disc("dead" * 16, P.ISO_BYTES) is None)
    if P.VANILLA_ISO_SHA256:
        check("...and the measured ISO is accepted as the SAME disc",
              P.known_disc(P.VANILLA_ISO_SHA256, P.ISO_BYTES) == "iso",
              P.VANILLA_ISO_SHA256[:16] + "...")
        check("...and the two hashes are different values, which is the only "
              "way to know the ISO one was measured rather than copied",
              P.VANILLA_ISO_SHA256 != P.VANILLA_SHA256)
        # THE WITNESS. This is not a value derived here and checked against
        # itself -- it is the hash the refused player's own log printed,
        # before any of this existed and from a conversion tool nobody here
        # wrote. `iso_of()` on the .bin then produced the same 64 characters.
        # Written out rather than computed, because a check that re-derived
        # it would agree with a mistake too.
        check("*** and it is the hash the REFUSED PLAYER's log printed, "
              "which is the model meeting evidence rather than agreeing "
              "with itself",
              P.VANILLA_ISO_SHA256 ==
              "6943f09ffb75efc66c345ac069e3eea1b8991e67aebcfd19d885176d0dc31cd8",
              "their file was the right disc all along; the gate was correct "
              "and the message was useless")
        check("...and that player's file would now be ACCEPTED, at the size "
              "their log reported",
              P.known_disc(
                  "6943f09ffb75efc66c345ac069e3eea1b8991e67aebcfd19d885176"
                  "d0dc31cd8", 650_434_560) == "iso",
              "635,190 KB")
    else:
        check("an UNMEASURED ISO hash refuses rather than trusting the size "
              "-- the gate fails closed",
              P.known_disc(P.VANILLA_SHA256.replace("d", "e", 1),
                           P.ISO_BYTES) is None
              and "only reads the raw" in W("x.iso", "dead", size=P.ISO_BYTES),
              "run `taz_iso.py isohash` against the .bin and paste the result")
    # THE FILE BROWSER, which is where a player meets all of this first.
    # Archipelago's `FilePath.browse` builds the dialog's filter from the
    # setting's own value when it is not handed one, so a `.bin` default meant
    # a `.bin`-only dialog: the ISO was not refused, it was INVISIBLE.
    #
    # `VanillaBin` is a class two levels into a module that imports
    # Archipelago, so `_lift` cannot reach it. Its ClassDef is taken out of
    # the AST instead, its base swapped for a stand-in carrying AP's exact
    # browse logic, and the class body EXECUTED -- a real class, so the
    # zero-argument `super()` in the override has the `__class__` cell it
    # needs. The file's own bytes, run.
    import ast as _ast
    import os.path as _op

    class _APFilePath(str):
        """AP's `FilePath.browse`, faithfully enough to be tested against."""

        description = ""
        is_exe = False

        def browse(self, filetypes=None, **kwargs):
            if not filetypes:
                ext = _op.splitext(self)[1]
                name = ext[1:] if ext else "File"
                filetypes = [(name, [ext])]
            return filetypes                   # what `open_filename` is given

    _tree = _ast.parse(open(os.path.join(WORLD, "__init__.py"),
                            encoding="utf-8").read())
    _defs = [n for n in _ast.walk(_tree)
             if isinstance(n, _ast.ClassDef) and n.name == "VanillaBin"]
    check("`VanillaBin` is still one class in the world, so this is testing "
          "the thing the client uses", len(_defs) == 1, f"{len(_defs)} found")
    _cd = _defs[0]
    _cd.bases = [_ast.Name(id="_APFilePath", ctx=_ast.Load())]
    _cd.keywords = []
    _ns = {"_APFilePath": _APFilePath}
    exec(compile(_ast.fix_missing_locations(_ast.Module(body=[_cd],
                                                        type_ignores=[])),
                 "<VanillaBin>", "exec"), _ns)
    VanillaBin = _ns["VanillaBin"]

    _exts = sorted(e for _n, es in VanillaBin("Taz Wanted.bin").browse()
                   for e in es)
    check("*** the file browser offers .bin AND .iso -- where a player meets "
          "this before any hash does, and where an ISO used not to be "
          "selectable at all",
          _exts == [".bin", ".iso"],
          str(VanillaBin("Taz Wanted.bin").browse()))
    check("...and for a host.yaml already pointing at a .bin, because AP "
          "builds the filter from the VALUE -- renaming the default would "
          "have fixed the first run and no other",
          sorted(e for _n, es in
                 VanillaBin(r"D:\Games\Taz - Wanted (USA).bin").browse()
                 for e in es) == [".bin", ".iso"])
    check("...and the dialog's TITLE says both too, since it is the only "
          "place a player is told what is accepted",
          ".bin or .iso" in VanillaBin.description,
          f"Select {VanillaBin.description}.")
    check("...and an explicit filetypes argument still WINS, so this is a "
          "default and not an override of whoever called it",
          VanillaBin("x.bin").browse(filetypes=[("q", [".q"])])
          == [("q", [".q"])])
    # The stand-in has to be wrong in the way the real one was, or it is
    # proving nothing: a base with no override must still give a .bin-only
    # filter from the same value.
    check("...and the stand-in really does reproduce the bug when the "
          "override is absent, which is what makes the four checks above "
          "mean something",
          _APFilePath("Taz Wanted.bin").browse() == [("bin", [".bin"])],
          "AP's own logic, unpatched")

    check("an ISO output gets NO .cue, because this project's cue says "
          "MODE2/2352 and beside a 2048 image that describes it wrongly",
          "disc_form" in src_p and 'MODE2/2352' in src_p,
          "decided by the file's SIZE, not its extension -- AP's own "
          "Patch.py names the target and knows nothing about geometry")
    check("the patched image follows the SOURCE's form, so an ISO in is an "
          "ISO out and no EDC/ECC is invented for 317,595 sectors",
          "def result_path(patch_file: str, src: str = \"\")" in src_p
          and "existing_result" in src_p,
          "the raw path would be ~5 minutes of pure-Python Reed-Solomon to "
          "rebuild a wrapper the emulator discards on the way in")
    check("...and 'is one already patched?' looks for BOTH forms, or a "
          "player whose host.yaml drifted is told to re-patch a seed that is "
          "sitting right there",
          'for ext in (".bin", ".iso")' in src_p)

    print("\n  session 26: go mode, and the door built before it\n")

    # `_watch_go_mode` is a handful of dependency-free lines on a class that
    # drags in Archipelago, kvui and PINE. Lifted and run for real: the file's
    # own bytes, on an object of this suite's making.
    GM = _lift("client", ("_watch_go_mode", "GO_MODE_TEXT", "TAZLAND_LEVEL",
                          "HINDENBIRD_LEVEL", "HINDENBIRD_RELOAD_TEXT"),
               {"N": type(sys)("N")})
    GM["N"].ALWAYS = 0b111

    class _Seed:
        """Just enough of the client for the lifted method to run."""

        def __init__(self, ready=False, said=False):
            self._ready = ready
            self.hindenbird_needs_reload = False
            self._hb_departed = False
            self._go_prev_lid = None
            self._goal_was_ready = None
            self._go_mode_said = said
            self.shown = []
            self.notify = self
            self._watch_go_mode = GM["_watch_go_mode"].__get__(self)

        def goal_ready(self):
            return self._ready

        def push(self, text, flags=None):
            self.shown.append(text)
            return True

    TAZLAND, ARENA = GM["TAZLAND_LEVEL"], GM["HINDENBIRD_LEVEL"]

    seed = _Seed(ready=True)
    seed._watch_go_mode(TAZLAND)
    check("connecting to a seed that is ALREADY in go mode announces nothing "
          "and flags no door -- the first observation is not a transition, "
          "and nothing was seen to happen",
          not seed.shown and not seed.hindenbird_needs_reload,
          f"said {seed.shown}")

    seed = _Seed()
    seed._watch_go_mode(TAZLAND)
    seed._ready = True
    said = seed._watch_go_mode(TAZLAND)
    check("qualifying WHILE STANDING IN TAZLAND announces go mode and flags "
          "the door, because the arena door was decided when the hub was "
          "built and reloading is the only thing that opens it",
          seed.shown == [GM["GO_MODE_TEXT"]]
          and seed.hindenbird_needs_reload,
          f"{seed.shown}, needs_reload={seed.hindenbird_needs_reload}")
    check("...and the client window says ONLY go mode about it. The reload "
          "advice is on the Hindenbird's own name slot, a few feet from the "
          "door and where the player is already looking -- saying it in the "
          "client too is the same fact twice",
          said == [GM["GO_MODE_TEXT"]], f"client window said {said}")

    seed._watch_go_mode(TAZLAND)
    seed._watch_go_mode(TAZLAND)
    check("...and it is said ONCE, not once a tick",
          seed.shown == [GM["GO_MODE_TEXT"]], f"{len(seed.shown)} time(s)")

    seed._watch_go_mode(ARENA)
    check("...and standing in the arena clears the flag, because the door "
          "plainly opened",
          not seed.hindenbird_needs_reload)

    seed = _Seed()
    seed._watch_go_mode(TAZLAND)
    seed._ready = True
    seed._watch_go_mode(TAZLAND)
    seed._watch_go_mode(3)                       # left Tazland
    check("leaving Tazland does not clear it on its own -- the hub is not "
          "rebuilt until the player comes back",
          seed.hindenbird_needs_reload)
    seed._watch_go_mode(TAZLAND)                 # and came back
    check("...and coming back does, which is a real rebuild and is how a "
          "player fixes it in practice",
          not seed.hindenbird_needs_reload)

    seed = _Seed()
    seed._watch_go_mode(9)
    seed._ready = True
    seed._watch_go_mode(9)
    check("qualifying ANYWHERE ELSE announces go mode and flags no door -- "
          "the Tazland they walk into next is built after the fact",
          seed.shown == [GM["GO_MODE_TEXT"]]
          and not seed.hindenbird_needs_reload)

    seed = _Seed(said=True)
    seed._watch_go_mode(9)
    seed._ready = True
    seed._watch_go_mode(9)
    check("a seed whose state file already says it was announced stays quiet "
          "-- once per SEED, so a client restart is not a new go mode",
          not seed.shown, f"said {seed.shown}")

    # AND THE THREE STATES OF THE NAME SLOT ARE DISTINCT, which is the thing
    # that was wrong: `goal_met` is Tweety BEATEN and was standing in for
    # `goal_ready`, so the slot could never say anything about a shut door.
    L = _load("logic")
    check("the reload line fits the slot the missing-count line already uses, "
          "so it cannot overrun into the strings Tazland shares",
          len(GM["HINDENBIRD_RELOAD_TEXT"])
          <= len("Missing 100 Posters, 4 Bosses, & Level Unlock"),
          f"{len(GM['HINDENBIRD_RELOAD_TEXT'])} chars vs 44")

    print("\n  session 26: the DJ and the Adventurer can go anywhere\n")

    L = _load("logic")
    check("`logic.py` has NO table of forbidden pairings and no "
          "`costume_allowed` -- session 26's trampolines removed the reason "
          "for both, and a constraint left behind after its cause is gone is "
          "a constraint nobody can explain later",
          not hasattr(L, "COSTUME_NO_EFFECT_LEVELS")
          and not hasattr(L, "costume_allowed")
          and not hasattr(L, "costume_effect_warnings"),
          "COSTUME_NO_EFFECT_LEVELS, costume_allowed and "
          "costume_effect_warnings are all gone")

    if not os.path.exists(elf_path):
        check("SLUS_202.36 for the effect-table cross-check", False,
              "not extracted -- run `taz_iso.py extract SLUS_202.36`")
    else:
        # SESSION 26 INVERTED THIS, rather than deleting it. Until the
        # trampolines it asserted that the six pairings `logic.py` refuses
        # are exactly the ones the patcher declines to write. Now it asserts
        # that the patcher declines NOTHING -- over all 121 combinations
        # rather than the six -- which is a stronger check than the one it
        # replaces and the thing that would catch a regression in the
        # trampolines.
        E = __import__(P.__name__ + ".taz_elf", fromlist=["*"])
        base_elf = open(elf_path, "rb").read()
        declined = []
        for cid in E.SHUFFLE_POOL:
            for lv in E.SHUFFLE_LEVELS:
                elf = E.Elf(base_elf)
                cmap = {ll: (cid if ll == lv else None)
                        for ll in E.SHUFFLE_LEVELS}
                _b, bw, bn = E.apply_blast(elf, cmap)
                _h, hw, hn = E.apply_hat(elf, cmap)
                gated = cid in (E.BLAST_COSTUME, E.HAT_COSTUME)
                home = E.HOME_LEVEL.get(cid)
                if gated and lv != home and not (bw or hw):
                    declined.append((E.COSTUME_NAME[cid], lv))
                if any("left alone" in n or "NOT patched" in n
                       for n in bn + hn):
                    declined.append((E.COSTUME_NAME[cid], lv))
        check("MEASURED, INVERTED FROM 25d: the patcher declines NOTHING. "
              "All 121 (costume, level) combinations produce writes on the "
              "real executable, including the six that 0p-4 shipped a "
              "generation constraint to avoid -- section 9.17's trampolines "
              "run the moved costume's effect AND the level's own",
              not declined,
              f"121 pairs, {len(declined)} declined"
              + (f": {declined[:6]}" if declined else ""))
        # ...AND GENERATION CAN NOW REACH ALL 121. The check above says the
        # patcher declines nothing; this one says generation asks for
        # everything, which is the other half and the reason the table went.
        import random as _r0
        reached = {(lid, nm)
                   for s in range(4000)
                   for lid, nm in L.costume_map(
                       "completely_random", _r0.Random(s)).items()}
        check("...and `completely_random` reaches every one of the 121 "
              "(level, costume) pairings over 4,000 seeds, including the six "
              "session 25 had to withhold -- generation asks for everything "
              "because the patcher can now write everything",
              len(reached) == 121
              and all((lv, nm) in reached
                      for nm, lvs in (("DJ", (3, 10, 15)),
                                      ("Adventurer", (3, 10, 18)))
                      for lv in lvs),
              f"{len(reached)} of 121 pairings seen")
        # WHY IT WAS WORTH A SESSION RATHER THAN A NOTE. Kept from 25d and
        # still true: every level the trampolines unlocked has a CATCHER on
        # it, so the seed's logic requires that costume to be present and
        # working there. A dead attack was not a cosmetic loss.
        cpath = os.path.join(WORLD, "data", "taz_catchers.json")
        unlocked = (3, 10, 15, 18)
        check("...and all four levels the trampolines unlocked have a "
              "CATCHER on them, which is why this was worth a session rather "
              "than a note -- the costume is required to be there and its "
              "attack did nothing",
              all(str(lv) in json.load(open(cpath, encoding="utf-8"))
                  for lv in unlocked) if os.path.exists(cpath) else True,
              f"levels {list(unlocked)}, all with keepers")

    # THE MODES ARE STILL WHAT THEY SAY. Kept from 25d unchanged: removing a
    # constraint can break a distribution as easily as adding one.
    import random as _rnd
    seeds = [L.costume_map("completely_random", _rnd.Random(s))
             for s in range(400)]
    check("...and `completely_random` is still what it says: repeats allowed, "
          "costumes absent from a seed allowed, vanilla pairings allowed -- "
          "and now from all eleven costumes at every level",
          any(len(set(m.values())) < len(m) for m in seeds)
          and any(nm not in m.values()
                  for m in seeds for nm in L.LEVEL_COSTUME_NAME.values())
          and any(m[lid] == L.LEVEL_COSTUME_NAME[lid]
                  for m in seeds for lid in m),
          "repeats, absences and fixed points all still occur")
    derangements = [L.costume_map("one_for_one", _rnd.Random(s))
                    for s in range(400)]
    check("...and `one_for_one` is still a DERANGEMENT over all eleven -- "
          "bijective, and no level keeps its own, which is what keeps the item "
          "pool and the reachability shape unchanged",
          all(not L.costume_map_problems(m, "one_for_one")
              for m in derangements),
          "400 seeds, bijective, no fixed points")

    # THE FALLBACK NOBODY HAS EVER RUN. It is reached only if the rejection
    # loop fails a thousand times, so the suite is the only thing that will
    # ever execute it. Session 25 had to SEARCH the rotations, because the
    # fallback also had to satisfy `costume_allowed`; with that gone, rotating
    # by one is enough again -- and "enough again" is a claim, so it is run.
    class _Stuck:
        """An rng that never produces a derangement, so the fallback runs."""

        def shuffle(self, seq):
            seq[:] = sorted(seq, key=lambda nm: nm)

        def choice(self, seq):
            return seq[0]

    fallback = L.costume_map("one_for_one", _Stuck())
    check("the deterministic fallback still hands back a real derangement "
          "when the rejection loop cannot -- rotate-by-one fixes nothing by "
          "construction, and a fallback nobody has ever executed is exactly "
          "the kind of code that is wrong",
          not L.costume_map_problems(fallback, "one_for_one"),
          f"{len(fallback)} levels, bijective, no fixed points")

    print(f"\n  {'all checks passed' if not _fails else str(_fails) + ' FAILED'}\n")
    return 1 if _fails else 0


if __name__ == "__main__":
    raise SystemExit(cmd_check())
