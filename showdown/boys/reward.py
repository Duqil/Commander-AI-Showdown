"""How good was a finished game for a Boy? One number, higher is better.

Only rewarding wins would make learning very slow: in a 4-player game a
beginner wins maybe 1 game in 4, and every loss would look the same. So a
loss where you outlived two opponents scores better than dying first.

    win                       +1.0
    each opponent outlived    +0.5 / number of opponents   (all three = +0.5)
    draw                       0.0 extra (the outlived part still counts)

On top of that, each *turn of your own* earns a small bonus for what you did
to your opponents during it:

    each point of damage to opponents   +0.01, times 0.4 to 1.5 (see below)
    each opponent knocked out           +0.3
    each card you draw                  +0.01   (more cards = more options)
    each card thrown away to hand size  -0.03   (ending a turn with 8+ cards)

Damage counts more against a big threat: x1.5 against the most threatening
opponent, x1.35 against the second, x0.4 against the least (threat.threat_rank,
judged before the attack). When I lead the table myself it's x1.5 / x1.0 /
x0.75 instead (see DAMAGE_BY_RANK). Before this, every point counted the same, and the
Boys learned to pile onto the weakest player (no blockers, easy damage) while
the leader ran away. Knockouts still count in full: finishing a player off is
worth it whoever they are.

The turn bonus only goes to the choices made in that turn. So a good attack
gets credit right away, instead of waiting to see whether the whole game was
won. That gives the brain a much clearer signal about attacks and targets.

Attacks are judged one creature at a time (2026-11-30). Before, every attack
choice of a turn shared that whole turn's damage, so a 0-power creature sent
at the leader was praised for the damage its teammates did, and the Boys kept
throwing small creatures into blockers that killed them. Now each attack
choice gets only:

    the combat damage that creature dealt to players     (times 0.4 to 1.5, as above)
    a knockout, if that creature hit the player who went out that turn
    minus its value, if it died that turn                (CREATURE_LOST, below)

Staying home earns nothing and loses nothing. Other choices (spells, abilities,
targets) still share the whole turn's bonus, as before.

Losing a creature costs something too: CREATURE_LOST per point of its value.
Your creatures block, deal damage and fuel spells, so a board is worth keeping.
A creature's value is the biggest of: 1, its mana value, half its power plus
toughness, and the damage it dealt lately (a 0/1 token that pings the table
every turn is worth a lot more than it looks). Copies of the same card are
worth the same: "damage dealt lately" is the average over all my creatures
with that name, so a new Wizard token is worth as much as one that has been
pinging for three turns. A creature that dies attacking
charges that attack; one that dies some other way on your own turn (your own
board wipe, a sacrifice) charges that turn's choices. Creatures lost on other
players' turns aren't charged: blocks are still Forge's choice.

Damage you take costs a little too (2026-12-01): DAMAGE_TAKEN per point of
life you lose on other players' turns. It goes to the choices of your own turn
before it and to your choices on those other turns. Before this, nothing
rewarded stopping an attacker that was coming at you, so keeping mana open for
removal looked like wasted mana and the Boys learned to dislike it
(pass_keeping_instant_mana -2.3 in Prime-c28). Now holding up an answer and
using it on the attacker pays. It's half of what dealing a point earns, so a
Boy still prefers racing to turtling. Attack choices don't pay it: blocks are
still Forge's choice, and we don't want the Boys to stop attacking.

A good answer pays too (2026-12-05): GOOD_ANSWER per point of look-ahead
gain, when I cast something on another player's turn (a counterspell,
removal, a bounce) and the look-ahead says it clearly helped (gain of at
least GOOD_ANSWER_MIN; features.what_if_features, capped at 3). Like damage
taken, it goes to the choices of my own turn before it (where I chose to
keep mana open instead of tapping out) and to my choices on the other
players' turns after it (the answer itself). Before this, a counter that
stopped a big creature earned nothing until the end of the game, and
holding mana only paid when I was being attacked. Raised from 0.04 to 0.1
(2026-12-13): a good bounce (gain ~0.9) earned 0.036, about as much as 7
points of damage taken cost, so casting anything on another player's turn
had been learned as mostly bad (Prime-c43). Nothing here knows card
names: the gain is Forge's board score with and without the play.

Politics (deals) have their own small penalties, see "Politics" below, and
teaming up with the table's leader costs something, see "Teaming up with the
leader".

This is a good place to experiment. Ideas for later:
  * a bonus for keeping a deal,
  * a small penalty for very long games.
"""

from __future__ import annotations

WIN = 1.0
OUTLIVED = 0.5


def game_reward(won: bool, opponents_outlived: int, opponents: int) -> float:
    reward = WIN if won else 0.0
    if opponents:
        reward += OUTLIVED * opponents_outlived / opponents
    return reward


DAMAGE = 0.01
KNOCKOUT = 0.3


# How much a point of damage counts, by the target's threat rank (0.0 = the
# biggest threat among my opponents, 0.5 = the middle one, 1.0 = the smallest).
# Two tables (Adam 2027-01-01, "attack the leader or the 2nd biggest threat,
# save the weakest for last"):
#   * I'm NOT leading: the top two are both good targets (1.5 and 1.35), the
#     weakest is worth little (0.4). Two good targets instead of one, so the
#     Boys don't just pile onto the single marked leader.
#   * I AM leading (threat.i_lead): my biggest threat is the table's second-
#     biggest, so it still pays most, but picking off weaker players is fine too.
# Before 2027-01-01 it was 1.5 / 1.0 / 0.5 for everyone.
DAMAGE_BY_RANK = {False: (1.5, 1.35, 0.4), True: (1.5, 1.0, 0.75)}


def damage_weight(threat_rank: float, i_lead: bool = False) -> float:
    """Damage multiplier for a target at this threat rank (see DAMAGE_BY_RANK)."""
    top, middle, bottom = DAMAGE_BY_RANK[i_lead]
    rank = min(1.0, max(0.0, threat_rank))
    if rank <= 0.5:  # straight lines between the three points
        return top + (middle - top) * rank / 0.5
    return middle + (bottom - middle) * (rank - 0.5) / 0.5


CARD_DRAWN = 0.01
DAMAGE_TAKEN = -0.005   # per point of life lost on other players' turns (see the notes above)
DISCARDED = -0.03
GOOD_ANSWER = 0.1       # per point of look-ahead gain (0..3) of an answer cast on another player's turn
                        # (0.04 until 2026-12-13: too small to beat the blame for damage taken that turn)
GOOD_ANSWER_MIN = 0.5   # smaller gains don't count: "clearly helped" only


# A card lost to a mulligan (Commander's first mulligan is free, every one
# after that puts a card on the bottom). Bigger than a discard on purpose:
# a mulligan is one choice per game, so its signal must stand out from the
# noise of winning and losing.
MULLIGAN_CARD = -0.1


def mulligan_bonus(cards_lost: int) -> float:
    """Bonus for one mulligan choice: negative for each card it cost."""
    return MULLIGAN_CARD * cards_lost


# --- Politics ---------------------------------------------------------------------
#
# Deals are mostly flavor for whoever is watching, so we don't want a table
# where every turn starts with an offer that gets broken a turn later. Before
# these two penalties, breaking a deal cost a Boy nothing (only the victim's
# trust, for one game) and accepting one cost nothing either, so the Boys
# learned to offer, accept everything (98%) and break freely.
#
#   BROKE_A_DEAL         goes to the attack choice that broke a deal. Breaking
#                        still pays when the attack is worth more than this
#                        (a knockout is +0.3), so a Boy learns to break only
#                        for something big.
#   PARTNER_BROKE_MY_DEAL goes to the "accept" choice of a deal the partner
#                        then broke. Boys learn to decline offers from players
#                        who break deals (they see trust and grudges), which
#                        makes offering-to-break pay less.
#
# Both are the size of one card lost to a mulligan.
#
# Night 3 (2026-11-14) showed that wasn't enough: offering was still free, so
# the Boys offered every turn (17-45 offers a game, from turn 1). Two more:
#
#   OFFER_MADE      goes to the "offer a deal this turn?" choice whenever the
#                   answer was yes. A small fee: a deal has to be worth more
#                   than this to be worth asking for.
#   OFFER_DECLINED  goes to the same choice, and to the "which deal" choice,
#                   when the other player says no. Asking someone who won't
#                   say yes (low trust, a pointless deal) costs more.
#
# To turn politics down further, make these more negative; set all four to
# 0.0 to switch them off. Where they're applied: BoyBot.deal_broken and
# BoyBot.offer_answered in showdown/bots/boy_bot.py. The starting weights
# that make low trust and pointless gang-ups unattractive are in
# showdown/boys/brain.py (DEFAULT_WEIGHTS, the "deals" lines).
BROKE_A_DEAL = -0.1
PARTNER_BROKE_MY_DEAL = -0.1
OFFER_MADE = -0.02
OFFER_DECLINED = -0.05


# --- Teaming up with the leader ---------------------------------------------------
#
# Adam (2026-12-27): a gang-up WITH the player who leads the table isn't
# interesting to watch (it just helps the leader win), so steer away from it.
# A starting dislike alone wasn't enough: the "kingmaking" dislikes in
# brain.py are only where a Boy starts, and Prime learned his way back to
# teaming up with the leader twice (gang_to_is_leader went from -0.3 in
# Prime-c50 to +2.4 in Prime-c61). Nothing in the rewards pushed back.
#
# So these are lasting rewards, paid in every game, not starting weights:
#
#   GANG_WITH_LEADER       goes to the "which deal" choice when a Boy offers a
#   GANG_WITH_LEADER_LEAD  gang-up to the table's leader, and to the "accept"
#                          choice when he says yes to the leader's gang-up.
#                          The cost is GANG_WITH_LEADER, plus
#                          GANG_WITH_LEADER_LEAD times the leader's lead
#                          (threat.table_lead: 0 when close at the top, 1 when
#                          their threat is twice the next player's). So -0.05
#                          when it's close, up to -0.2 for a runaway leader:
#                          about what 10-20 points of damage earn. Still not a
#                          ban: a gang-up with the leader that wins the game
#                          can still be worth it. Free when the other two
#                          players already have a gang-up together: then the
#                          leader and I are the two left out, and teaming up
#                          makes it a 2v2 (Adam likes that, 2026-12-28).
#                          Except against a runaway leader (features.
#                          runaway_leader, 1.5x the next threat): then the
#                          cost stays, so the fourth player leans toward
#                          joining the other two against them (a 1v3).
#   GANG_HIT_LEADER        per point of combat damage a Boy's creature deals to
#                          the table's leader while he has a gang-up AGAINST
#                          them (on top of the usual damage reward). Keeping the
#                          promise against the leader pays a bit extra.
#
# Set all three to 0.0 to switch this off. Where they're applied:
# BoyBot.offer_deal, BoyBot.answer_deal and BoyBot._attack_bonus in
# showdown/bots/boy_bot.py.
GANG_WITH_LEADER = -0.05
GANG_WITH_LEADER_LEAD = -0.15
GANG_HIT_LEADER = 0.005


def gang_with_leader_cost(lead: float) -> float:
    """Cost of one gang-up offered to, or accepted from, the table's leader."""
    return GANG_WITH_LEADER + GANG_WITH_LEADER_LEAD * lead


# --- A 2v2 ------------------------------------------------------------------------
#
# Adam (2026-12-28) likes 2v2s: A and B gang up on L, then D teams up with L
# against one of them, and now it's two against two. Both sides then see the
# whole other side as the enemy (deals.DealBook.enemy_side), not just the one
# player their own deal names. Starting likings alone wear off (by Prime-c63
# attack_gang_target and attack_push_back had both turned negative), so this
# is a lasting reward, paid in every game, for an interesting scenario rather
# than a penalty for a ruthless one:
#
#   TWO_V_TWO_HIT   per point of combat damage an attacking creature deals to
#                   anyone on the other side of a 2v2 I'm in (my gang-up's
#                   target or whoever joined them against us). Goes to that
#                   creature's attack choice, on top of the usual damage
#                   reward. Half of DAMAGE: a nudge, not a new game plan.
#                   Hits that already earn GANG_HIT_LEADER (above) don't get
#                   this too: the two don't stack.
TWO_V_TWO_HIT = 0.005


# A creature's value is about 1 (a token) to 7 (a big spell): a 3-mana creature
# that dies costs about as much as 4-5 points of damage to an average opponent earn.
CREATURE_LOST = -0.015


def creature_value(card: dict, copies: list[dict] | None = None) -> float:
    """How much a creature is worth keeping, in "mana" (see the notes above).

    ``copies``: my creatures with the same name (this one included). Their
    average recent damage counts, so identical cards are worth the same."""
    body = (card.get("power", 0) + card.get("toughness", 0)) / 2
    same = copies or [card]
    damage = sum(c.get("recent_damage", 0) for c in same) / len(same)
    return float(max(1, card.get("cmc", 0), body, damage))


def turn_bonus(damage: int, knockouts: int, drawn: int = 0, discarded: int = 0,
               lost_value: float = 0.0) -> float:
    """Bonus for one of your own turns."""
    return (DAMAGE * damage + KNOCKOUT * knockouts + CARD_DRAWN * drawn + DISCARDED * discarded
            + CREATURE_LOST * lost_value)


def attack_bonus(damage: float, knockouts: int, lost_value: float, leader_damage: float = 0.0) -> float:
    """Bonus for one attack choice: what that creature did, and whether it died.

    ``leader_damage``: the part of its damage that went to the table's leader
    while I had a gang-up against them (GANG_HIT_LEADER, raw points)."""
    return DAMAGE * damage + KNOCKOUT * knockouts + CREATURE_LOST * lost_value + GANG_HIT_LEADER * leader_damage
