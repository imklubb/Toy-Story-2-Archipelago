# Taz's state table, from the game's own binary

Regenerate with `python tools/taz_states.py md`. Do not hand-edit:
every row below is read out of the pointer array at **0x00473BB0**,
96 entries, index == the state id. The strings it points at are
packed with variable padding, so position in the string blob means
nothing -- only this array gives the numbering.

The third column is what `worlds/tazwanted/game.py` calls the same
id, so a constant that has drifted shows up as a row where the two
names disagree. `python tools/taz_states.py check` fails on that.

| id | the game's name | game.py calls it |
|---|---|---|
| `0x00` | `STATE_MOVE` | `MOVE_STATE` |
| `0x01` | `STATE_SKIDSTOP` |  |
| `0x02` | `STATE_TIPTOE` |  |
| `0x03` | `STATE_SLIDE` | `SLIDE_STATE` |
| `0x04` | `STATE_GETUPFROMSLIDE` | `GETUPFROMSLIDE_STATE` |
| `0x05` | `STATE_GETUPFROMWATER` | `LOAD_STATES` |
| `0x06` | `STATE_BIGFALL` |  |
| `0x07` | `STATE_SPLAT` |  |
| `0x08` | `STATE_JUMP` |  |
| `0x09` | `STATE_FALL` |  |
| `0x0A` | `STATE_IDLE` | `IDLE_STATE` |
| `0x0B` | `STATE_BITE` | `BITE_STATE` |
| `0x0C` | `STATE_SPINUP` | `NO_SPIN_STATES`, `SPINUP_STATE`, `SPIN_STATES` |
| `0x0D` | `STATE_SPIN` | `NO_SPIN_STATES`, `SPIN_STATE`, `SPIN_STATES` |
| `0x0E` | `STATE_SPINDOWN` | `SPINDOWN_STATE`, `SPIN_STATES` |
| `0x0F` | `STATE_SPINDOWNONWATER` |  |
| `0x10` | `STATE_RECOVER` |  |
| `0x11` | `STATE_COLLECTPOSTCARD` |  |
| `0x12` | `STATE_HOLDINGPOSTCARD` |  |
| `0x13` | `STATE_DESTROYPOSTCARD` |  |
| `0x14` | `STATE_KOIKFROMWATER` |  |
| `0x15` | `STATE_PROJECTILE` |  |
| `0x16` | `STATE_PROJECTILESLIDE` |  |
| `0x17` | `STATE_SWINGING` |  |
| `0x18` | `STATE_SPRUNG` |  |
| `0x19` | `STATE_VEHICLE` | `VEHICLE_STATE` |
| `0x1A` | `STATE_TRAPPED` |  |
| `0x1B` | `STATE_DEAD` |  |
| `0x1C` | `STATE_DONOTHING` |  |
| `0x1D` | `STATE_ELECTROCUTED` | `ELECTROCUTE_STATE` |
| `0x1E` | `STATE_GROUNDELECTROCUTED` |  |
| `0x1F` | `STATE_ONICE` | `ONICE_STATE` |
| `0x20` | `STATE_SPINONICE` | `SPINONICE_STATE` |
| `0x21` | `STATE_WATERSLIDE` |  |
| `0x22` | `STATE_PLAYANIMATION` |  |
| `0x23` | `STATE_SCARE` |  |
| `0x24` | `STATE_ENTERINGPHONEBOX` | `PHONEBOX_STATE` |
| `0x25` | `STATE_ONFOUNTAIN` |  |
| `0x26` | `STATE_FRONTENDUSE` | `FRONTEND_STATES` |
| `0x27` | `STATE_GOTOSLEEP` |  |
| `0x28` | `STATE_SLEEP` |  |
| `0x29` | `STATE_DANCE` |  |
| `0x2A` | `STATE_DEBUGMOVE` |  |
| `0x2B` | `STATE_SQUASHED` |  |
| `0x2C` | `STATE_CATATONIC` | `DEATH_STATES`, `DROWN_STATE` |
| `0x2D` | `STATE_CATATONICPHYS` | `DEATH_STATES`, `FALL_STATE` |
| `0x2E` | `STATE_MOVESQUASHED` | `SQUASH_STATE` |
| `0x2F` | `STATE_SHOCKED` |  |
| `0x30` | `STATE_CATATONICDELAY` |  |
| `0x31` | `STATE_INTRANSPORT` |  |
| `0x32` | `STATE_ATLASSPINUP` |  |
| `0x33` | `STATE_ATLASSPIN` |  |
| `0x34` | `STATE_ATLASSPINDOWN` |  |
| `0x35` | `STATE_ATLASSPHERES` |  |
| `0x36` | `STATE_LOOKAROUND` |  |
| `0x37` | `STATE_ENTERLOOKAROUND` |  |
| `0x38` | `STATE_EAT` |  |
| `0x39` | `STATE_SPIT` |  |
| `0x3A` | `STATE_BUBBLEGUM` | `BUBBLEGUM_STATE` |
| `0x3B` | `STATE_CHILLIPEPPER` |  |
| `0x3C` | `STATE_FRONTEND` | `FRONTEND_STATES` |
| `0x3D` | `STATE_RUNON` | `DEATH_STATES`, `VOID_STATE` |
| `0x3E` | `STATE_INIT` | `CRUSH_STATE`, `DEATH_STATES` |
| `0x3F` | `STATE_NINJAKICK` |  |
| `0x40` | `STATE_BURNT` |  |
| `0x41` | `STATE_SKATECHARGE` |  |
| `0x42` | `STATE_SPLATTED` |  |
| `0x43` | `STATE_SPLATRECOVER` |  |
| `0x44` | `STATE_SNOWBOARDATTACK` |  |
| `0x45` | `STATE_SURFBOARDATTACK` |  |
| `0x46` | `STATE_RAPPERATTACK` |  |
| `0x47` | `STATE_WEREWOLFATTACK` |  |
| `0x48` | `STATE_COWBOYSHOOT` |  |
| `0x49` | `STATE_TAZANYELL` |  |
| `0x4A` | `STATE_INDYROLL` |  |
| `0x4B` | `STATE_CHEESYATTACK` |  |
| `0x4C` | `STATE_MESMERISED` |  |
| `0x4D` | `STATE_ONMINECART` | `COASTER_STATE` |
| `0x4E` | `STATE_INPORTAL` |  |
| `0x4F` | `STATE_BADFOOD` | `EAT_BAD_FOOD_STATE`, `TNT_STATE` |
| `0x50` | `STATE_ENTERINGXDOOR` |  |
| `0x51` | `STATE_MOUSE` | `MOUSE_STATE`, `TRANSFORM_STATES` |
| `0x52` | `STATE_BALL` | `BALL_STATE`, `TRANSFORM_STATES` |
| `0x53` | `STATE_CRATE` |  |
| `0x54` | `STATE_CAGED` | `CAGED_STATE` |
| `0x55` | `STATE_CAGEDMOVE` | `CAGED_MOVE_STATE` |
| `0x56` | `STATE_SMASH` |  |
| `0x57` | `STATE_VEHICLEWATERKOIK` |  |
| `0x58` | `STATE_KOIKFROMDEATHPLANE` |  |
| `0x59` | `STATE_NET` | `CAUGHT_STATE`, `DEATH_STATES` |
| `0x5A` | `STATE_PLAYANIMANDFREEZE` | `BOSS_LOSS_STATE`, `BOSS_LOSS_STATES`, `DEATH_STATES` |
| `0x5B` | `STATE_LOSECOSTUME` |  |
| `0x5C` | `STATE_WAITFORTEXT` |  |
| `0x5D` | `STATE_ZAPPEDINTOMOUSE` | `ZAP_STATES` |
| `0x5E` | `STATE_ZAPPEDINTOBALL` | `ZAP_STATES` |
| `0x5F` | `STATE_ZAPPEDINTOTAZ` | `ZAP_STATES` |

## The transition gate

0x002C4110(taz, wanted) answers whether Taz may leave the state he is
in for the one being asked for, and returns zero for no. Its caller
0x002C44D8 installs a state handler only when that answer was yes;
the client's `transition_ok` is a port of it.

Requesting `STATE_BUBBLEGUM` dispatches through a jump table at
0x004B45E0 indexed by the CURRENT state minus 3. These refuse:

- `0x03` STATE_SLIDE
- `0x06` STATE_BIGFALL
- `0x15` STATE_PROJECTILE
- `0x16` STATE_PROJECTILESLIDE
- `0x17` STATE_SWINGING
- `0x18` STATE_SPRUNG
- `0x19` STATE_VEHICLE
- `0x1D` STATE_ELECTROCUTED
- `0x1E` STATE_GROUNDELECTROCUTED
- `0x1F` STATE_ONICE
- `0x20` STATE_SPINONICE
- `0x21` STATE_WATERSLIDE
- `0x25` STATE_ONFOUNTAIN
- `0x27` STATE_GOTOSLEEP
- `0x28` STATE_SLEEP
- `0x2B` STATE_SQUASHED
- `0x2E` STATE_MOVESQUASHED
- `0x2F` STATE_SHOCKED
- `0x38` STATE_EAT
- `0x3A` STATE_BUBBLEGUM
- `0x3B` STATE_CHILLIPEPPER
- `0x40` STATE_BURNT
- `0x41` STATE_SKATECHARGE
- `0x42` STATE_SPLATTED
- `0x43` STATE_SPLATRECOVER
- `0x44` STATE_SNOWBOARDATTACK
- `0x45` STATE_SURFBOARDATTACK
- `0x46` STATE_RAPPERATTACK
- `0x47` STATE_WEREWOLFATTACK
- `0x48` STATE_COWBOYSHOOT
- `0x49` STATE_TAZANYELL
- `0x4A` STATE_INDYROLL
- `0x4B` STATE_CHEESYATTACK
- `0x4C` STATE_MESMERISED
- `0x51` STATE_MOUSE
- `0x52` STATE_BALL

And while Taz is ALREADY chewing gum, 0x004B44A0 indexed by the
REQUESTED state minus 3 refuses these:

- `0x03` STATE_SLIDE
- `0x07` STATE_SPLAT
- `0x15` STATE_PROJECTILE
- `0x16` STATE_PROJECTILESLIDE
- `0x17` STATE_SWINGING
- `0x18` STATE_SPRUNG
- `0x1F` STATE_ONICE
- `0x21` STATE_WATERSLIDE
- `0x25` STATE_ONFOUNTAIN
- `0x4C` STATE_MESMERISED
- `0x4D` STATE_ONMINECART
- `0x4F` STATE_BADFOOD
- `0x50` STATE_ENTERINGXDOOR
- `0x51` STATE_MOUSE
- `0x52` STATE_BALL

`0x03 STATE_SLIDE` at the top of the first list is the whole of the
1.0.1 Bubble Gum bug: the engine refuses gum out of a slip, and the
client wrote the request field anyway.

## State handlers installed through 0x002C44D8

| state | name | handler |
|---|---|---|
| `0x15` | `STATE_PROJECTILE` | `0x0018E2A0` |
| `0x1F` | `STATE_ONICE` | `0x00218F30` |
| `0x4F` | `STATE_BADFOOD` | `0x0024B8D0` |
| `0x5F` | `STATE_ZAPPEDINTOTAZ` | `0x00226AC8` |
