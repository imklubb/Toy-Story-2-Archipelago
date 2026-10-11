from dataclasses import dataclass
from Options import (
    Choice, Toggle, DefaultOnToggle, Range, PerGameCommonOptions, OptionGroup,
    StartInventoryPool,
)


# ============================================================
# GAME
# ============================================================

class GameMode(Choice):
    """How would you like to experience Toy Story 2?
    Open Mode has all of the levels at your disposal at the very start.
    Find the level unlocks to gain access to them!
    Linear Mode has you playing the game in order. Each area is fully
    unlocked after defeating a boss to allow you more options and to keep
    you from getting stuck. In this mode you have to fight every boss."""
    display_name = "Game Mode"
    option_open = 0
    option_linear = 1
    default = 0


class Skips(Choice):
    """Determines the logic for certain checks.
    Easy is incredibly easy skips that anyone can do. They may require trial and error,
    but you won't have to try for too long.
    Hard is for the glitch hunters and rule breakers out there.
    Insane is for the most demanding tricks, on top of all Easy and Hard skips."""
    display_name = "Skips"
    option_off = 0
    option_easy = 1
    option_hard = 2
    option_insane = 3
    default = 0


# ============================================================
# PIZZA PLANET TOKENS
# ============================================================

class PizzaPlanetTokenPool(Range):
    """Determines how many Pizza Planet Tokens are in the item pool.
    Highly recommend adding more sanities the more tokens you add."""
    display_name = "Pizza Planet Token Pool"
    range_start = 30
    range_end = 99
    default = 50


# ============================================================
# OPEN MODE
# ============================================================

class StartingLevels(Range):
    """NOTE: This does nothing if you didn't select Open Mode.
    How many levels would you like to start your game with?"""
    display_name = "Starting Levels"
    range_start = 1
    range_end = 5
    default = 1


class OmitAirportInfiltration(Toggle):
    """NOTE: This does nothing if you didn't select Open Mode.
    Airport Infiltration has nothing going for it if you don't have Stomp.
    This makes it so you won't get it as a starting level."""
    display_name = "Omit Airport Infiltration From Pool"


class OmitElevatorHop(Toggle):
    """NOTE: This does nothing if you didn't select Open Mode.
    Elevator Hop has nothing going for it if you don't have Visor.
    This makes it so you won't get it as a starting level."""
    display_name = "Omit Elevator Hop From Pool"


class GoalConditions(Choice):
    """NOTE: This does nothing if you didn't select Open Mode.
    Determines what you need to save Woody. Options:
    Pizza Planet Tokens; Defeated Bosses; Level Unlock;
    Pizza Planet Tokens & Defeated Bosses;
    Pizza Planet Tokens & Level Unlock;
    Defeated Bosses & Level Unlock;
    Pizza Planet Tokens, Defeated Bosses, & Level Unlock."""
    display_name = "Goal Conditions"
    option_pizza_planet_tokens = 0
    option_defeated_bosses = 1
    option_level_unlock = 2
    option_pizza_planet_tokens_and_defeated_bosses = 3
    option_pizza_planet_tokens_and_level_unlock = 4
    option_defeated_bosses_and_level_unlock = 5
    option_pizza_planet_tokens_and_defeated_bosses_and_level_unlock = 6
    default = 0


class FinalShowdownTokenGate(Range):
    """NOTE: This does nothing if you didn't select it as your game mode
    or goal condition.
    Determines how many Pizza Planet Tokens are needed for your goal.
    Selecting a higher number than your total pool will force the pool to a
    higher number.
    Note: a gate can never require more tokens than there are check
    locations to hold them. If it would, the gate is automatically lowered
    to fit so the seed still generates and stays winnable. The number of
    available locations depends on which sanities you enable, so turn on
    more sanities (Coinsanity, Lifesanity, Batterysanity, etc.) if you want
    higher gates to stick."""
    display_name = "Final Showdown Token Gate"
    range_start = 10
    range_end = 99
    default = 20


class DefeatedBossesRequired(Range):
    """NOTE: This does nothing if you didn't select it as your game mode
    or goal condition.
    Determines how many bosses you have to defeat to reach your goal."""
    display_name = "Defeated Bosses Required"
    range_start = 1
    range_end = 4
    default = 4


# ============================================================
# LINEAR MODE
# ============================================================

class BombsAwayTokenGate(Range):
    """NOTE: This does nothing if you didn't select Linear Mode.
    Determines how many Pizza Planet Tokens are needed to fight Bombs Away!
    Selecting a higher number than your total pool will force the pool to a
    higher number.
    Note: a gate can never require more tokens than there are check
    locations to hold them. If it would, the gate is automatically lowered
    to fit so the seed still generates and stays winnable. The number of
    available locations depends on which sanities you enable, so turn on
    more sanities (Coinsanity, Lifesanity, Batterysanity, etc.) if you want
    higher gates to stick."""
    display_name = "Bombs Away! Token Gate"
    range_start = 1
    range_end = 20
    default = 1


class SlimeTimeTokenGate(Range):
    """NOTE: This does nothing if you didn't select Linear Mode.
    Determines how many Pizza Planet Tokens are needed to fight Slime Time.
    Selecting a higher number than your total pool will force the pool to a
    higher number.
    Note: a gate can never require more tokens than there are check
    locations to hold them. If it would, the gate is automatically lowered
    to fit so the seed still generates and stays winnable. The number of
    available locations depends on which sanities you enable, so turn on
    more sanities (Coinsanity, Lifesanity, Batterysanity, etc.) if you want
    higher gates to stick."""
    display_name = "Slime Time Token Gate"
    range_start = 5
    range_end = 40
    default = 5


class ToyBarnEncounterTokenGate(Range):
    """NOTE: This does nothing if you didn't select Linear Mode.
    Determines how many Pizza Planet Tokens are needed to fight Toy Barn
    Encounter.
    Selecting a higher number than your total pool will force the pool to a
    higher number.
    Note: a gate can never require more tokens than there are check
    locations to hold them. If it would, the gate is automatically lowered
    to fit so the seed still generates and stays winnable. The number of
    available locations depends on which sanities you enable, so turn on
    more sanities (Coinsanity, Lifesanity, Batterysanity, etc.) if you want
    higher gates to stick."""
    display_name = "Toy Barn Encounter Token Gate"
    range_start = 10
    range_end = 60
    default = 10


class EvilEmperorZurgTokenGate(Range):
    """NOTE: This does nothing if you didn't select Linear Mode.
    Determines how many Pizza Planet Tokens are needed to fight The Evil
    Emperor Zurg.
    Selecting a higher number than your total pool will force the pool to a
    higher number.
    Note: a gate can never require more tokens than there are check
    locations to hold them. If it would, the gate is automatically lowered
    to fit so the seed still generates and stays winnable. The number of
    available locations depends on which sanities you enable, so turn on
    more sanities (Coinsanity, Lifesanity, Batterysanity, etc.) if you want
    higher gates to stick."""
    display_name = "The Evil Emperor Zurg Token Gate"
    range_start = 15
    range_end = 80
    default = 15


class LinearFinalShowdownTokenGate(Range):
    """NOTE: This does nothing if you didn't select Linear Mode.
    Determines how many Pizza Planet Tokens are needed for your goal.
    Selecting a higher number than your total pool will force the pool to a
    higher number.
    Note: a gate can never require more tokens than there are check
    locations to hold them. If it would, the gate is automatically lowered
    to fit so the seed still generates and stays winnable. The number of
    available locations depends on which sanities you enable, so turn on
    more sanities (Coinsanity, Lifesanity, Batterysanity, etc.) if you want
    higher gates to stick."""
    display_name = "Final Showdown Token Gate"
    range_start = 20
    range_end = 99
    default = 20


# ============================================================
# SANITY
# ============================================================

class Movesanity(Choice):
    """Movesanity shuffles every single thing Buzz can do into the item pool,
    which means you START WITH NO MOVES and must find them as checks -- including
    Double Jump, Ledge Grab, and Pole Climb.
    Because almost every location needs those basic moves, you MUST pair this with
    other sanities (lifesanity, batterysanity, green_laser_sanity, rexsanity,
    hint_block_sanity, coinsanity) and/or more starting_levels so there are enough
    no-move locations at the start to place your first moves. If your settings are
    too sparse (e.g. Movesanity with no other sanities and a single starting level),
    generation will stop and tell you to enable more sanities or pick a LITE option.
    Movesanity LITE (Weapons) only shuffles Buzz's attack abilities:
    Laser, Spin, Stomp, and Visor. You still start with all movement moves.
    Movesanity LITE (Traversal) only shuffles Buzz's movement abilities:
    Double Jump, Pole Climb, Ledge Grab, Pole Vault, Push, and Rope Sliding.
    You still start with all attack abilities."""
    display_name = "Movesanity"
    option_off = 0
    option_on = 1
    option_lite_weapons = 2
    option_lite_traversal = 3
    default = 0


class Coinsanity(Toggle):
    """Coins send checks! They aren't individually id'd, it's based on the
    amount you gather in one go through a level. Keep that in mind when
    selecting your bundle amounts. You'll be gathering the same coins a lot.
    Your coins are also items that are sent to you based on your Coinsanity
    Received Bundle Size as well. Make Hamm proud and get him some coins!

    Note: enemies automatically drop coins, and those coins are automatically
    collected for you - you don't need to pick them up yourself."""
    display_name = "Coinsanity"


class CoinsanityChecksBundleSize(Choice):
    """If Coinsanity is not turned on, this does nothing.

    Choose the amount coins needed per level to send checks."""
    display_name = "Coinsanity Checks Bundle Size"
    option_1 = 1
    option_5 = 5
    option_10 = 10
    option_15 = 15
    option_20 = 20
    option_25 = 25
    option_all = 0
    default = 1


class CoinsanityReceivedBundleSize(Choice):
    """If Coinsanity is not turned on, this does nothing.

    Choose the amount coins received.

    This is the setting that decides how many Coin Bundle ITEMS exist: a level
    worth 99 coins sends 99 of them at size 1, but only 20 at size 5. Those items
    have to fit in your check locations alongside everything else, so a small
    size here is the most common reason a coin-heavy yaml fails to generate.

    With Hamm Checks set to Shopsanity, size 1 has a second cost: a shop slot
    priced at 40 coins needs 40 bundles in hand, so nearly every Coin Bundle
    becomes progression and generation slows to a crawl. 5 or higher is strongly
    recommended with a shop."""
    display_name = "Coinsanity Received Bundle Size"
    option_1 = 1
    option_5 = 5
    option_10 = 10
    option_15 = 15
    option_20 = 20
    option_25 = 25
    option_50 = 50
    default = 5


class CoinTotalPerLevel(Choice):
    """If Coinsanity is not turned on, this does nothing.

    How many coins each level is worth as far as Archipelago is concerned.

    Vanilla - each level is worth what it actually holds: 63 in Elevator Hop,
    99 in Andy's Neighborhood, and everything in between. Levels are uneven,
    which is faithful but means a small level's shop is a cheap shop.
    (Alleys and Gullies physically holds 103, but the coin counter is two
    digits, so it counts as 99 like everything else at the top.)

    Uniform 99 - every level is worth 99, whatever it physically contains. That
    evens out how much money each level is worth and puts every shop on the same
    footing.

    Uniform 99 ADDS items to the pool, because a level that holds 63 coins still
    has to be sent 99 coins' worth of bundles. How many depends on your received
    bundle size: at size 5 it is 200 Coin Bundle items instead of 168, which is
    nothing - but at size 1 it is 990 instead of 818, and those 172 extra items
    have to displace something. If generation complains it has nowhere to put
    them, raise the received bundle size first; that is far and away the biggest
    lever.

    Only the coins SENT to you change. The coins lying around in the level are
    the ones the game shipped with, so the "collect N coins" checks are still
    counted against what is really there - which is also why this does nothing
    without Coinsanity: with it off there is no way to hand you a coin that the
    level does not contain."""
    display_name = "Coin Total Per Level"
    option_vanilla = 0
    option_uniform_99 = 1
    default = 0


class HammChecks(Choice):
    """What Hamm does with your coins.

    Off - Hamm takes no coins and sends no checks. Nothing gates on coins any
    more, so every Coin Bundle item becomes pure filler.

    Vanilla - the original behaviour. Handing Hamm 50 coins in a level sends
    that level's "Hamm's 50 Coins Token" check. Ten checks in all.

    Shopsanity - Hamm opens a shop instead. Each slot is its own check, so a coin
    level is worth up to ten checks, and coins turn from a one-time toll into a
    ladder of thresholds.

    A PRICE IS WHAT YOU MUST BE HOLDING, NOT WHAT YOU HAND OVER. Nothing is
    bought and nothing is spent. Talk to Hamm and he counts your coins, hands you
    everything you already qualify for, and you keep every one of them. So no
    slot can ever cost you another, there is no order to get wrong, and once you
    can reach a number every slot at or under it is yours.

    Claimed slots leave the page, so what you are reading is always what is left.

    Shopsanity works with or without Coinsanity. With Coinsanity on it counts
    the coins AP sends you; with it off it counts the coins you pick up in the
    level, which are kept between visits and cannot be farmed again.

    Shopsanity replaces the 50-coin token entirely - you cannot have both."""
    display_name = "Hamm Checks"
    option_off = 0
    option_vanilla = 1
    option_shopsanity = 2
    default = 1


class HammShopItems(Range):
    """If Hamm Checks is not set to Shopsanity, this does nothing.

    How many items Hamm stocks per coin level - so ten times this many checks
    in total."""
    display_name = "Hamm's Shop Items"
    range_start = 1
    range_end = 6
    default = 5


class HammShopPricePressure(Range):
    """If Hamm Checks is not set to Shopsanity, this does nothing.

    How high the DEAREST slot in a level asks you to climb, as a percentage of
    that level's coins. At 70% the most expensive item wants about seven tenths
    of everything the level holds and the other slots sit below that; at 100%
    one slot asks for every coin in the level. A level's coins means its real
    total - 63 in Elevator Hop, 99 in Andy's Neighborhood - so each shop is
    priced to the level it sits in.

    Since prices are thresholds you are never asked to hand over, this sets how
    much of a level you have to comb rather than how much you have to give up.
    No price is ever set above what the level can actually yield."""
    display_name = "Hamm's Shop Price Pressure"
    range_start = 25
    range_end = 100
    default = 70


class HammShopPriceSpread(Choice):
    """If Hamm Checks is not set to Shopsanity, this does nothing.

    How the slots sit underneath the price pressure.

    Escalating - an even staircase up to the ceiling, slot 1 cheapest. Hands you
    items steadily as you comb the level and turns the last one into a goal.
    Shuffled - thresholds rolled with the seed and dealt out at random. The
    dearest slot is still at the ceiling, but you will not know which it is
    until you look.

    With a large Coinsanity Received Bundle Size there are only a few bundles
    per level to climb with, so several slots open together and the spread
    matters less."""
    display_name = "Hamm's Shop Price Spread"
    option_escalating = 0
    option_shuffled = 1
    default = 0


class HammShopHints(Toggle):
    """If Hamm Checks is not set to Shopsanity, this does nothing.

    Off (the default) keeps his stock private. The page shows each slot's CLASS
    instead of its name - "progressive item", "useful item", "filler item" -
    which is still enough to judge whether a slot is worth combing the level for,
    without telling you what it is.

    Turn it on and talking to Hamm for the first time in a level hints everything
    he is holding there, so the whole multiworld can see it and not just the
    player standing in front of him.

    The recipient is shown either way, so you can see whose item a slot is
    holding even when you cannot see what it is."""
    display_name = "Hamm's Shop Hints"


class Lifesanity(Toggle):
    """All lives are checks now! That means lives will no longer grant you a
    life, but a check instead! They also don't respawn so play carefully!"""
    display_name = "Lifesanity"


class Batterysanity(Toggle):
    """All batteries are checks now! Batteries will still give health, but
    they won't respawn."""
    display_name = "Batterysanity"


class GreenLaserSanity(Toggle):
    """Green Lasers are checks now! But just like the other sanities, these
    won't respawn. Use them wisely!"""
    display_name = "Green Laser Sanity"


class Rexsanity(Toggle):
    """Hey Buzz! Need a hint? Talking to Rex now gives checks!"""
    display_name = "Rexsanity"


class HintBlockSanity(Toggle):
    """Hints? Who needs them? I'd rather get a useful item! This turns all hint blocks into checks!"""
    display_name = "Hint Block Sanity"


# ============================================================
# TRAPS AND FILLER
# ============================================================

class MissingToyBundleSize(Choice):
    """How the missing toys are RECEIVED. 1 = each toy arrives individually (five
    separate "Sheep" / "Soldier" / etc. items per level, the original behaviour).
    5 = each level's toys arrive together as a single item (e.g. one "5 Sheep")
    that grants all five at once. The in-level toy CHECK locations are identical
    either way; only the received items change."""
    display_name = "Missing Toy Bundle Size"
    option_1 = 1
    option_5 = 5
    default = 1


class MissingToyRewardHint(Toggle):
    """The character who wants the missing toys tells you what you will get.

    Every seed already replaces the "pizza planet token" in their dialog with
    who the reward is for and what KIND of thing it is -- "progressive item",
    "useful item", "filler item" -- so it is always worth knowing whether the
    five toys are worth chasing yet.

    Turn this on and they name the item outright instead of its class, and
    talking to them hints it for the whole multiworld, exactly as Hamm does with
    his shop under Shopsanity. Off, the reward stays a surprise and nothing is
    hinted.

    As in the shop, a trap always claims to be a "progressive item"."""
    display_name = "Missing Toy Reward Hint"


class FillerReplacedWithTraps(Range):
    """Determines the percentage of filler items that will be replaced
    with traps."""
    display_name = "Filler Replaced With Traps"
    range_start = 0
    range_end = 100
    default = 0


class TrapWeight(Choice):
    """Base class for trap weights."""
    option_off = 0
    option_low = 1
    option_medium = 2
    option_high = 3
    default = 1


class CutsceneTrapWeight(TrapWeight):
    """Hope you like Toy Story 2, because you're gonna be watching it a lot!"""
    display_name = "Cutscene Trap Weight"


class NarrowVisionTrapWeight(TrapWeight):
    """I can't see! I can't see!"""
    display_name = "Narrow Vision Trap Weight"


class DamageBuzzTrapWeight(TrapWeight):
    """Ouch!"""
    display_name = "Damage Buzz Trap Weight"


class FreezeBuzzTrapWeight(TrapWeight):
    """Buzz must have run out of batteries!"""
    display_name = "Freeze Buzz Trap Weight"


class InvincibleEnemiesTrapWeight(TrapWeight):
    """I swear I hit him!"""
    display_name = "Invincible Enemies Trap Weight"


class DizzyBuzzTrapWeight(TrapWeight):
    """I don't feel so good..."""
    display_name = "Dizzy Buzz Trap Weight"


class FillerWeight(Choice):
    """Base class for filler weights. Set to 'off' to never see this filler. If
    EVERY filler (including Determination to Save Woody) is set to 'off',
    Determination to Save Woody is forced to High automatically, since Archipelago
    must always have filler available to fill empty locations."""
    option_off = 0
    option_low = 1
    option_medium = 2
    option_high = 3
    default = 1


class OneLifeFillerWeight(FillerWeight):
    """How often 1 Life appears among the filler items."""
    display_name = "1 Life Filler Weight"
    default = 1  # Low


class ExtraBatteryFillerWeight(FillerWeight):
    """How often Extra Battery appears among the filler items."""
    display_name = "Extra Battery Filler Weight"
    default = 2  # Medium


class InvincibleBuzzFillerWeight(FillerWeight):
    """How often Invincible Buzz appears among the filler items.
    Grants Buzz 15 seconds of invincibility. Can't touch this!"""
    display_name = "Invincible Buzz Filler Weight"
    default = 1  # Low


class DeterminationFillerWeight(Choice):
    """How often "Determination to Save Woody" appears among the filler items.
    It does absolutely nothing when received — pure flavor filler. Set to 'off'
    if you'd rather never see it. Defaults high so seeds heavy on useful filler
    get diluted with something that gives no advantage."""
    display_name = "Determination to Save Woody Filler Weight"
    option_off = 0
    option_low = 1
    option_medium = 2
    option_high = 3
    default = 3  # High


class LocalFiller(DefaultOnToggle):
    """Force THIS slot's own dynamic filler (1 Life, Extra Battery, Invincible
    Buzz, Determination to Save Woody) to be placed in your own world instead of
    being sent to other players. Handy when this game produces a lot of filler and
    you'd rather find more of it yourself, or when sharing a multiworld with games
    that have far fewer locations. Traps are unaffected and still travel normally."""
    display_name = "Local Filler"


# ============================================================
# QOL
# ============================================================

class SkipCutscenes(DefaultOnToggle):
    """Sets all the cutscene flags to 'watched' when starting the game.
    This does not bypass the Cutscene Trap."""
    display_name = "Skip Cutscenes"


class QuickLoads(DefaultOnToggle):
    """Fast-forwards the loading screens into and out of every level, pressing
    X for you where the game waits for it. After a boss win it also skips the
    victory screen and answers the save screen with "don't save". Sound is
    muted while it fast-forwards. The final fight's ending and cutscenes always
    play at normal speed, and your own emulator speed and sound come back as
    soon as the load is done.

    You can turn it on or off at any time while playing by typing /speedup in
    the Toy Story 2 Client ("/speedup on" or "/speedup off" also work). The
    client says which state it is in each time."""
    display_name = "Quick Loads"


class DisableFallingAnimation(Toggle):
    """Makes it so Buzz always lands on his feet!"""
    display_name = "Disable Falling Animation"


class DiscLauncherFillPockets(DefaultOnToggle):
    """When you pick up Disc Launchers they will
    now go to the maximum you can hold!"""
    display_name = "Disc Launcher Pick Ups Fill Pockets"


class StartEveryLevelWithFullHealth(DefaultOnToggle):
    """I feel like this should have been in the vanilla game!"""
    display_name = "Start Every Level With Full Health"


class NeverGameOver(DefaultOnToggle):
    """No longer forces the game to reset on game over. Instead if you're one
    hit away with no lives, you're booted back to the map with 5 lives. Highly
    recommended for Coinsanity!"""
    display_name = "Never Game Over"


class OnScreenItemFeed(Choice):
    """Show Archipelago item activity on-screen (top-left) in BizHawk.
    Off shows nothing. Sent shows checks you send out. Received shows items you
    get. Both shows everything. Pressing Select will cycle this feature's modes."""
    display_name = "On-Screen Item Feed"
    option_off = 0
    option_sent = 1
    option_received = 2
    option_both = 3
    default = 3


# ============================================================
# MUSIC RANDOMIZER
# ============================================================

class MusicRandomizerMode(Choice):
    """Normal: Randomizes the game's music one to one! Note, minigame,
    miniboss, title screen, and map aren't randomized.
    Chaos: You never know what you're going to get! You could be listening
    to the Game Over music on loop for all I know!
    Oops All Bangers: What's your favorite song? What if you heard that for
    every single level in the game?"""
    display_name = "Music Randomizer Mode"
    option_off = 0
    option_normal = 1
    option_chaos = 2
    option_oops_all_bangers = 3
    default = 0


class OopsAllBangersSong(Choice):
    """Better choose wisely, you're gonna be hearing this for a while."""
    display_name = "Oops All Bangers Song"
    option_andys_house = 0
    option_andys_neighborhood = 1
    option_bombs_away = 2
    option_construction_yard = 3
    option_alleys_and_gullies = 4
    option_slime_time = 5
    option_als_toy_barn = 6
    option_als_space_land = 7
    option_toy_barn_encounter = 8
    option_elevator_hop = 9
    option_als_penthouse = 10
    option_the_evil_emperor_zurg = 11
    option_airport_infiltration = 12
    option_tarmac_trouble = 13
    option_prospector_showdown = 14
    option_miniboss_theme = 15
    option_minigame_theme = 16
    option_game_over = 17
    option_credits = 18
    option_youve_got_a_friend_in_me = 19
    option_title_screen = 20
    option_level_complete = 21
    default = 19


class SkipSong(DefaultOnToggle):
    """Man this song sucks. Wouldn't it be nice if you could skip it?
    Well now you can! If you're in a level, you can hold Triangle and press
    L2 and R2 to change the song! Unless you're in Oops All Bangers Mode.
    You dug your grave and now you have to lay in it."""
    display_name = "Skip Song"


# ============================================================
# DEATH LINK
# ============================================================

class DeathLink(Toggle):
    """If Buzz dies you kill everyone else that has Death Link on and vice
    versa. Highly recommended to turn on Never Game Over if you play with
    Death Link."""
    display_name = "Death Link"


# ============================================================
# PER GAME OPTIONS
# ============================================================

@dataclass
class ToyStory2Options(PerGameCommonOptions):
    # Item & Location (opt-in: not auto-added by AP, must be declared to work)
    start_inventory_from_pool:          StartInventoryPool
    # Game
    game_mode:                          GameMode
    skips:                              Skips
    missing_toy_bundle_size:            MissingToyBundleSize
    missing_toy_reward_hint:           MissingToyRewardHint
    # Pizza Planet Tokens
    pizza_planet_token_pool:            PizzaPlanetTokenPool
    # Open Mode
    starting_levels:                    StartingLevels
    omit_airport_infiltration:          OmitAirportInfiltration
    omit_elevator_hop:                  OmitElevatorHop
    goal_conditions:                    GoalConditions
    final_showdown_token_gate:          FinalShowdownTokenGate
    defeated_bosses_required:           DefeatedBossesRequired
    # Linear Mode
    bombs_away_token_gate:              BombsAwayTokenGate
    slime_time_token_gate:              SlimeTimeTokenGate
    toy_barn_encounter_token_gate:      ToyBarnEncounterTokenGate
    evil_emperor_zurg_token_gate:       EvilEmperorZurgTokenGate
    linear_final_showdown_token_gate:   LinearFinalShowdownTokenGate
    # Sanity
    movesanity:                         Movesanity
    coinsanity:                         Coinsanity
    coinsanity_checks_bundle_size:      CoinsanityChecksBundleSize
    coinsanity_received_bundle_size:    CoinsanityReceivedBundleSize
    coin_total_per_level:               CoinTotalPerLevel
    hamm_checks:                        HammChecks
    hamm_shop_items:                    HammShopItems
    hamm_shop_price_pressure:           HammShopPricePressure
    hamm_shop_price_spread:             HammShopPriceSpread
    hamm_shop_hints:                    HammShopHints
    lifesanity:                         Lifesanity
    batterysanity:                      Batterysanity
    green_laser_sanity:                 GreenLaserSanity
    rexsanity:                          Rexsanity
    hint_block_sanity:                  HintBlockSanity
    # Traps and Filler
    filler_replaced_with_traps:         FillerReplacedWithTraps
    cutscene_trap_weight:               CutsceneTrapWeight
    narrow_vision_trap_weight:          NarrowVisionTrapWeight
    damage_buzz_trap_weight:            DamageBuzzTrapWeight
    freeze_buzz_trap_weight:            FreezeBuzzTrapWeight
    invincible_enemies_trap_weight:     InvincibleEnemiesTrapWeight
    dizzy_buzz_trap_weight:             DizzyBuzzTrapWeight
    one_life_filler_weight:             OneLifeFillerWeight
    extra_battery_filler_weight:        ExtraBatteryFillerWeight
    invincible_buzz_filler_weight:      InvincibleBuzzFillerWeight
    determination_filler_weight:        DeterminationFillerWeight
    local_filler:                       LocalFiller
    # QOL
    skip_cutscenes:                     SkipCutscenes
    quick_loads:                        QuickLoads
    disc_launcher_fill_pockets:         DiscLauncherFillPockets
    on_screen_item_feed:                OnScreenItemFeed
    disable_falling_animation:          DisableFallingAnimation
    start_every_level_with_full_health: StartEveryLevelWithFullHealth
    never_game_over:                    NeverGameOver
    # Music Randomizer
    music_randomizer_mode:              MusicRandomizerMode
    oops_all_bangers_song:              OopsAllBangersSong
    skip_song:                          SkipSong
    # Death Link
    death_link:                         DeathLink


# ============================================================
# OPTION GROUPS (launcher GUI categories)
# ============================================================

ts2_option_groups = [
    OptionGroup("Game", [
        GameMode,
        Skips,
        MissingToyBundleSize,
        MissingToyRewardHint,
    ]),
    OptionGroup("Pizza Planet Tokens", [
        PizzaPlanetTokenPool,
    ]),
    OptionGroup("Open Mode", [
        StartingLevels,
        OmitAirportInfiltration,
        OmitElevatorHop,
        GoalConditions,
        FinalShowdownTokenGate,
        DefeatedBossesRequired,
    ]),
    OptionGroup("Linear Mode", [
        BombsAwayTokenGate,
        SlimeTimeTokenGate,
        ToyBarnEncounterTokenGate,
        EvilEmperorZurgTokenGate,
        LinearFinalShowdownTokenGate,
    ]),
    OptionGroup("Sanity", [
        Movesanity,
        Lifesanity,
        Batterysanity,
        GreenLaserSanity,
        Rexsanity,
        HintBlockSanity,
    ]),
    OptionGroup("Coinsanity", [
        Coinsanity,
        CoinsanityChecksBundleSize,
        CoinsanityReceivedBundleSize,
        CoinTotalPerLevel,
        HammChecks,
        HammShopItems,
        HammShopPricePressure,
        HammShopPriceSpread,
        HammShopHints,
    ]),
    OptionGroup("Traps", [
        FillerReplacedWithTraps,
        CutsceneTrapWeight,
        NarrowVisionTrapWeight,
        DamageBuzzTrapWeight,
        FreezeBuzzTrapWeight,
        InvincibleEnemiesTrapWeight,
        DizzyBuzzTrapWeight,
    ]),
    OptionGroup("Filler", [
        OneLifeFillerWeight,
        ExtraBatteryFillerWeight,
        InvincibleBuzzFillerWeight,
        DeterminationFillerWeight,
        LocalFiller,
    ]),
    OptionGroup("QOL", [
        SkipCutscenes,
        QuickLoads,
        DisableFallingAnimation,
        DiscLauncherFillPockets,
        StartEveryLevelWithFullHealth,
        NeverGameOver,
        OnScreenItemFeed,
    ]),
    OptionGroup("Music Randomizer", [
        MusicRandomizerMode,
        OopsAllBangersSong,
        SkipSong,
    ]),
    OptionGroup("Death Link", [
        DeathLink,
    ]),
]