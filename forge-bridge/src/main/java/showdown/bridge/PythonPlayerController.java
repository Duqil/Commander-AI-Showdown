package showdown.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import forge.LobbyPlayer;
import forge.ai.AiCache;
import forge.ai.ComputerUtil;
import forge.ai.ComputerUtilAbility;
import forge.ai.ComputerUtilCombat;
import forge.ai.ComputerUtilCost;
import forge.ai.ComputerUtilMana;
import forge.ai.PlayerControllerAi;
import forge.game.Game;
import forge.game.GameEntity;
import forge.game.GameObject;
import forge.game.ability.AbilityUtils;
import forge.game.ability.ApiType;
import forge.game.card.Card;
import forge.game.card.CardCollection;
import forge.game.card.CardCollectionView;
import forge.game.combat.Combat;
import forge.game.combat.CombatUtil;
import forge.game.player.DelayedReveal;
import forge.game.player.Player;
import forge.game.spellability.SpellAbility;
import forge.game.trigger.WrappedAbility;
import forge.game.zone.ZoneType;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;

/**
 * A Forge player whose decisions are made in Python.
 *
 * Forge asks a "PlayerController" every time a player has to decide
 * something. There are about 150 different questions (pick targets, order
 * blockers, choose a mode, scry, ...). Answering all of them from Python on
 * day one would be a huge job, so we take a shortcut:
 *
 *   We EXTEND Forge's own AI controller (PlayerControllerAi) and override only
 *   the decisions we want Python to make. Every other question still gets
 *   answered by Forge's AI.
 *
 * Decisions Python makes today:
 *   1. mulligan       - keep or mulligan the opening hand
 *   2. choose_play    - with priority: which spell/ability/land to play, or pass
 *      choose_targets - the targets of the play Python just chose
 *   3. attack         - which creatures attack which player
 *      keyword_cost   - pay an optional extra cost (casualty, offspring...) or not
 *      choose_sacrifice - which creature a "sacrifice a creature" cost gives up
 *   4. pick_card      - cards you pick for yourself: lands from a library search
 *                       (any fetch land), or "look at the top N" (Drawn from Dreams)
 *
 *      scry           - which looked-at cards stay on top (Forge's pick as a hint)
 *      choose_discard - which cards from my own hand I discard (Forge's pick as a hint)
 *      confirm_trigger - use an optional ("you may") triggered ability or not.
 *                       Python may answer null to let Forge's AI decide.
 *      order_triggers - in which order my triggers that fire together go on
 *                       the stack (Forge's order as a hint; null keeps it).
 *      block          - which of my creatures block which attacker (Forge's
 *                       blocks as a hint; null keeps them).
 *      assign_damage  - my attacker is blocked by several creatures: which
 *                       ones get lethal damage first (Forge's split as a hint).
 *      choose_targets (trigger: true) - who or what a triggered ability aims at,
 *                       when it aims at players or permanents ("target opponent
 *                       creates a Treasure": Generous Plunderer; "suspect target
 *                       creature": Nelly Borca). Python may answer null to keep
 *                       Forge's pick.
 *
 * Other details of a chosen play (X, modes, how to pay mana) and the other
 * targets of triggered abilities are still filled in by Forge's AI. Moving more decisions to Python later means overriding more
 * methods here, one at a time.
 */
public class PythonPlayerController extends PlayerControllerAi {
    private final BridgeConnection bridge;
    private final LogCursor log;

    /** Protects against a play that Forge keeps refusing (e.g. no legal target). */
    private String lastPriorityKey = "";
    private int asksAtSamePriority = 0;
    private static final int MAX_ASKS_AT_SAME_PRIORITY = 15;

    /**
     * Protects against an endless "may" loop. Two cards can trigger each other
     * forever (Restoration Angel and Felidar Guardian blink each other: each
     * one entering lets you blink the other). Saying yes every time never ends
     * the turn and in the end runs Java out of memory. So after the same
     * card's optional trigger has said yes this many times in one turn, we say
     * no. 30 is far more than any normal turn needs.
     */
    private final Map<String, Integer> optionalTriggersThisTurn = new HashMap<>();
    private int optionalTriggerTurn = -1;
    private static final int MAX_SAME_OPTIONAL_TRIGGER_PER_TURN = 30;

    public PythonPlayerController(Game game, Player p, LobbyPlayer lp, BridgeConnection bridge, LogCursor log,
                                  boolean lookAhead) {
        super(game, p, lp);
        this.bridge = bridge;
        this.log = log;
        this.lookAhead = lookAhead;
    }

    // ------------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------------

    /** Build the common part of a decision message and send it to Python. */
    private JsonObject ask(String kind, JsonObject extra) {
        log.flush(getGame(), bridge);
        JsonObject msg = extra == null ? new JsonObject() : extra;
        msg.addProperty("kind", kind);
        msg.addProperty("player", getPlayer().getName());
        msg.add("state", StateSnapshot.of(getGame(), getPlayer()));
        GameLimits.beforeAsk(getGame()); // a game that never ends becomes a draw (GameLimits.java)
        try {
            return bridge.ask(msg);
        } finally {
            GameLimits.afterAsk();
        }
    }

    private static boolean isNull(JsonElement e) {
        return e == null || e.isJsonNull();
    }

    // ------------------------------------------------------------------
    // 1. Mulligan
    // ------------------------------------------------------------------

    /** Keep without asking once keeping would leave only 2 cards (7 - 5). */
    private static final int MAX_CARDS_TO_BOTTOM = 5;

    @Override
    public boolean mulliganKeepHand(Player firstPlayer, int cardsToReturn) {
        if (cardsToReturn >= MAX_CARDS_TO_BOTTOM) {
            // Forge lets you mulligan forever. A bot that always answers "mulligan"
            // (a Boy that learned to dislike keeping) would hang the game, so at
            // 2 cards left we keep, whatever the bot thinks.
            return true;
        }
        JsonObject extra = new JsonObject();
        extra.addProperty("cards_to_bottom_if_kept", cardsToReturn);
        extra.addProperty("going_first", firstPlayer == getPlayer());
        JsonObject reply = ask("mulligan", extra);
        JsonElement choice = reply.get("choice");
        if (isNull(choice)) {
            return super.mulliganKeepHand(firstPlayer, cardsToReturn); // Python said "you decide"
        }
        return choice.getAsBoolean(); // true = keep
    }

    // ------------------------------------------------------------------
    // 2. What to do with priority
    // ------------------------------------------------------------------

    /**
     * The moments where an instant can really change something, so the
     * look-ahead is worth its time (it copies the game, which is slow):
     *   - an opponent's spell or ability is on top of the stack (answer it),
     *   - a combat I'm part of, once attackers are declared (a trick, a Fog,
     *     removing an attacker),
     *   - the end of the turn right before mine (mana I kept open untaps next).
     * Not: my own main phase, my own spell on the stack, or an opponent's quiet
     * main phase, where nothing is happening yet.
     */
    private static boolean momentToReact(Game g, Player me) {
        if (!g.getStack().isEmpty()) {
            Player top = g.getStack().peekAbility().getActivatingPlayer();
            return top != null && !top.equals(me);
        }
        forge.game.phase.PhaseType phase = g.getPhaseHandler().getPhase();
        Player active = g.getPhaseHandler().getPlayerTurn();
        if (phase == forge.game.phase.PhaseType.COMBAT_DECLARE_ATTACKERS
                || phase == forge.game.phase.PhaseType.COMBAT_DECLARE_BLOCKERS) {
            Combat combat = g.getCombat();
            if (combat == null || combat.getAttackers().isEmpty()) {
                return false;
            }
            if (me.equals(active) || !combat.getAttackersOf(me).isEmpty()) {
                return true;
            }
            for (Card c : combat.getDefendersCreatures()) {
                if (me.equals(c.getController())) {
                    return true; // my planeswalker or battle is attacked
                }
            }
            return false;
        }
        return phase == forge.game.phase.PhaseType.END_OF_TURN && !me.equals(active)
                && me.equals(g.getNextPlayerAfter(active));
    }

    /** My own main phase with an empty stack: the only place we check whether an ability does anything. */
    private static boolean myQuietMain(Game g, Player me) {
        return g.getStack().isEmpty() && g.getPhaseHandler().isPlayerTurn(me)
                && g.getPhaseHandler().getPhase().isMain();
    }

    /** Which ability gets the "does this ability change anything?" check next (one per priority stop, in turn). */
    private int abilityTurn;

    /** Look-ahead limits per priority stop: at most this many plays, and stop starting new ones after this long. */
    private static final int MAX_WHAT_IFS = 8;
    private static final long WHAT_IF_BUDGET_NS = 1_500_000_000L;
    /** Set SHOWDOWN_NO_WHAT_IF=1 to switch the look-ahead off (to compare speed, or for old Boys). */
    private static final boolean WHAT_IF_ON = System.getenv("SHOWDOWN_NO_WHAT_IF") == null;
    /** This seat wants the look-ahead (Python says so per seat: old Boys never learned to use it). */
    private final boolean lookAhead;

    /** Every spell, ability and land drop this player could legally start right now. */
    private List<SpellAbility> legalPlays() {
        Player me = getPlayer();
        CardCollection available = playableCards(me);
        List<SpellAbility> result = new ArrayList<>();
        // "As an additional cost, sacrifice an artifact or discard a card"
        // (Demand Answers): Forge lists such a spell once, without the extra
        // cost. Its own AI swaps in one version per way of paying, and so do
        // we; otherwise the plain version gets cast and nobody pays anything.
        // (Only that step: Forge's helper for it would also recheck every
        // alternative cost again, which is slow with Anhelo on the table.)
        List<SpellAbility> all = new ArrayList<>();
        for (SpellAbility sa : candidateAbilities(available, me)) {
            sa.setActivatingPlayer(me);
            all.addAll(forge.game.GameActionUtil.getAdditionalCostSpell(sa));
        }
        for (SpellAbility sa : all) {
            try {
                if (sa.isManaAbility()) {
                    continue; // mana abilities are used while paying, not "played"
                }
                sa.setActivatingPlayer(me);
                if (!sa.canPlay()) {
                    continue;
                }
                if (!sa.isLandAbility() && !ComputerUtilCost.canPayCost(sa, me, false)) {
                    continue;
                }
                if (getAi().hasFailedToCast(sa)) {
                    continue; // Forge already tried this one this turn and it didn't work
                }
                if (sa.costHasManaX() && maxXCached(sa) < 1) {
                    continue; // X would be 0: a Ravenous 0/0 just dies, an X burn spell does nothing
                }
                if (lacksTargets(sa)) {
                    continue; // "destroy target artifact" with no artifact around: nothing would happen
                }
                result.add(sa);
            } catch (RuntimeException e) {
                // A few odd cards throw while being checked; just leave them out.
            }
        }
        return result;
    }

    /**
     * The cards worth checking for plays: Forge's list, minus cards in exile,
     * graveyards or on top of a library that this player can't play anyway.
     *
     * Why: checking one card can be slow (Forge re-runs every static ability
     * for it when something changes spells on the stack). Forge's list has
     * EVERY exiled card at the table, and in long games exile can hold dozens
     * of cards (Virtue of Courage exiles a lot), which made one game take 45
     * minutes. Leaving out cards nobody may cast keeps every legal play.
     */
    /**
     * The spells and abilities of these cards, before checking if they can be
     * paid for or are allowed right now.
     *
     * Why not just ask Forge for all of them? For every card it also works out
     * "could this be cast in some other way?" (alternative costs). When a
     * permanent gives spells a keyword on the stack (Anhelo gives Casualty),
     * that question makes Forge recheck every static ability on the table,
     * twice, for every spell-shaped thing it looks at. A permanent on the
     * battlefield still carries its own "cast me" spell, and a land its own
     * "play me" land drop. Forge runs the slow question for those land drops,
     * so a board with 40 lands meant 80 full rechecks at every priority stop,
     * for land drops that can't happen from the battlefield anyway.
     *
     * So for ordinary face-up permanents we take their abilities directly and
     * skip their spells and land drops. Unusual permanents (face-down, Rooms, phased out) and
     * every card outside the battlefield still go the full Forge way, so
     * alternative costs like Gut Shot's "pay 2 life" are still found.
     */
    private static List<SpellAbility> candidateAbilities(CardCollection cards, Player me) {
        CardCollection fullCheck = new CardCollection();
        List<SpellAbility> result = new ArrayList<>();
        for (Card c : cards) {
            if (!c.isInPlay() || c.isFaceDown() || c.isPhasedOut() || isRoomState(c)) {
                fullCheck.add(c);
                continue;
            }
            for (SpellAbility sa : c.getSpellAbilities()) {
                if (sa.isSpell() || sa.isLandAbility()) {
                    continue; // "cast me" / "play me as my land drop": not from here
                }
                result.add(sa);
                // Only cheap non-spell extras here (e.g. Piracy mana).
                result.addAll(forge.game.GameActionUtil.getAlternativeCosts(sa, me, false));
            }
        }
        result.addAll(ComputerUtilAbility.getSpellAbilities(fullCheck, me));
        return result;
    }

    /** Rooms (split-door enchantments) get unlock abilities Forge adds separately. */
    private static boolean isRoomState(Card c) {
        forge.card.CardStateName s = c.getCurrentStateName();
        return s == forge.card.CardStateName.LeftSplit || s == forge.card.CardStateName.RightSplit
                || s == forge.card.CardStateName.EmptyRoom;
    }

    private CardCollection playableCards(Player me) {
        CardCollection result = new CardCollection();
        boolean sorcerySpeed = me.canCastSorcery(); // my main phase, empty stack
        for (Card c : ComputerUtilAbility.getAvailableCards(getGame(), me)) {
            ZoneType zone = c.getZone() == null ? null : c.getZone().getZoneType();
            boolean hidden = zone == ZoneType.Exile || zone == ZoneType.Library || zone == ZoneType.Graveyard;
            if (hidden && !mayCastFrom(c, me, zone)) {
                continue;
            }
            if (!sorcerySpeed && zone != ZoneType.Battlefield && !usableAtInstantSpeed(c, me)) {
                continue;
            }
            result.add(c);
        }
        return result;
    }

    /**
     * Outside my own main phase, could anything on this card (in hand, the
     * command zone, exile...) be used right now?
     *
     * Why: checking a card is slow when something changes spells on the stack
     * (Anhelo gives spells casualty: Forge then re-runs every static ability
     * for each card). We check every player at every priority stop, so on big
     * tables games took minutes. A creature or sorcery in hand can't be cast
     * on someone else's turn anyway, so we skip it there.
     *
     * Kept: instants, flash, cards given flash by another card, and abilities
     * that work from the hand (cycling, ninjutsu, channel...). Mana isn't
     * checked here, so a spell you can pay for with life still counts.
     * Abilities of permanents on the battlefield are always checked.
     */
    private static boolean usableAtInstantSpeed(Card c, Player me) {
        for (SpellAbility sa : c.getAllSpellAbilities()) { // every face: adventures, split and MDFC cards
            if (sa.isManaAbility()) {
                continue;
            }
            if (!sa.isSpell() && !sa.isLandAbility()) {
                return true; // an ability (cycling, ninjutsu...): Forge checks its timing later
            }
            if (sa.isSpell() && sa.withFlash(c, me)) {
                return true;
            }
        }
        return false;
    }

    /** Could this player cast or play this card from its graveyard, exile or library? */
    private static boolean mayCastFrom(Card c, Player me, ZoneType zone) {
        if (!c.mayPlay(me).isEmpty()) {
            return true; // "you may play/cast it" effects: Virtue of Courage, adventures, impulse draw...
        }
        if (!me.equals(c.getOwner())) {
            return false;
        }
        if (c.isForetold() || c.isPlotted()) {
            return true;
        }
        for (SpellAbility sa : c.getSpellAbilities()) {
            if (sa.getRestrictions().getZone() == zone) {
                return true; // the card itself says it can be used from there (Unearth, ...)
            }
        }
        // Flashback, Escape, Retrace... are keywords, also when another card grants them.
        return zone == ZoneType.Graveyard && !c.getKeywords().isEmpty();
    }

    @Override
    public List<SpellAbility> chooseSpellAbilityToPlay() {
        // Forge's AI keeps a shared cache of answers (AiCache) and empties it
        // each time *its* players choose a play. With Python choosing instead,
        // nobody emptied it: it grew all game long, held on to every finished
        // game, slowed down lookups (they scan the whole list) and in the end
        // ran Java out of memory, which killed the game. Empty it here, the
        // same spot Forge's AI does.
        AiCache.clear();
        maxXThisStop.clear();
        List<SpellAbility> plays = legalPlays();
        if (plays.isEmpty()) {
            return null; // nothing to do: pass priority without bothering Python
        }

        // Loop guard: if we keep being asked in the exact same spot, a play is
        // failing silently. Pass instead of looping forever.
        Game g = getGame();
        String key = g.getPhaseHandler().getTurn() + "|" + g.getPhaseHandler().getPhase() + "|"
                + g.getStack().size() + "|" + g.getGameLog().size();
        asksAtSamePriority = key.equals(lastPriorityKey) ? asksAtSamePriority + 1 : 0;
        lastPriorityKey = key;
        if (asksAtSamePriority >= MAX_ASKS_AT_SAME_PRIORITY) {
            return null;
        }

        // Forge's AI also judges each play (forgeWouldPlay). For a modal spell
        // (Charm: "choose one or more", Spree, Escalate) that check is also
        // where the modes get picked, and Forge's AI picks them again at cast
        // time. If it finds no mode worth choosing, the spell would resolve
        // doing nothing (Collective Resistance cast with no mode), so it isn't
        // offered at all.
        //
        // Outside my own main phase (an opponent's turn, a combat, something on
        // the stack) we also look ahead: what would the board look like after
        // this play, compared to passing? See WhatIf.java. Not in my main
        // phase: there every spell would "win" against passing, and holding
        // mana is a different question.
        boolean lookAhead = WHAT_IF_ON && this.lookAhead && momentToReact(g, getPlayer());
        Integer passScore = null;
        long lookAheadStart = System.nanoTime();
        int lookedAhead = 0;
        List<SpellAbility> offered = new ArrayList<>();
        List<Boolean> forgeOk = new ArrayList<>();
        List<Integer> whatIf = new ArrayList<>();
        // In my own main phase we look ahead only for activated abilities, to
        // see whether one would change anything at all (Nesting Grounds with
        // no counters around: Adam's replay notes, 2026-12-16). Python gets
        // that as "ability_what_if", apart from "what_if": a side effect such
        // as a Treasure from a crime trigger still counts as a change.
        // Only there: checking every ability at every quiet priority stop (an
        // opponent's upkeep, my draw step...) made games about 4x slower (c49).
        boolean abilityCheck = WHAT_IF_ON && this.lookAhead && !lookAhead && myQuietMain(g, getPlayer());
        List<Boolean> isAbilityCheck = new ArrayList<>();
        // One ability per stop, taking turns: each copy of the game is slow, and
        // Prime gets priority many times per main phase, so testing every ability
        // every time cost ~45% of training time (c49). The others stay normal
        // options at this stop, just without the "does it do anything?" input.
        SpellAbility abilityToCheck = null;
        if (abilityCheck) {
            List<SpellAbility> abilities = new ArrayList<>();
            for (SpellAbility sa : plays) {
                if (!sa.isSpell() && !sa.isLandAbility()) {
                    abilities.add(sa);
                }
            }
            if (!abilities.isEmpty()) {
                abilityToCheck = abilities.get(abilityTurn++ % abilities.size());
            }
        }
        for (SpellAbility sa : plays) {
            boolean ability = sa == abilityToCheck;
            boolean worth = (lookAhead || ability) && !sa.isLandAbility() && lookedAhead < MAX_WHAT_IFS
                    && System.nanoTime() - lookAheadStart < WHAT_IF_BUDGET_NS;
            if (worth && passScore == null) {
                passScore = WhatIf.passScore(g, getPlayer());
                worth = passScore != null;
            }
            boolean ok = forgeWouldPlay(sa, worth ? passScore : null);
            if (worth) {
                lookedAhead++;
            }
            if (isModal(sa) && (sa.getChosenList() == null || sa.getChosenList().isEmpty())) {
                continue;
            }
            offered.add(sa);
            forgeOk.add(ok);
            whatIf.add(lastWhatIf);
            isAbilityCheck.add(ability);
        }
        plays = offered;
        if (plays.isEmpty()) {
            return null;
        }

        JsonArray options = new JsonArray();
        for (int i = 0; i < plays.size(); i++) {
            SpellAbility sa = plays.get(i);
            JsonObject o = new JsonObject();
            o.addProperty("index", i);
            JsonObject card = StateSnapshot.card(sa.getHostCard());
            card.addProperty("oracle", sa.getHostCard().getOracleText()); // rules text, for features like "counter booster"
            o.add("card", card);
            o.addProperty("description", sa.toString());
            o.addProperty("is_land", sa.isLandAbility());
            o.addProperty("is_spell", sa.isSpell());
            o.addProperty("is_ability", !sa.isSpell() && !sa.isLandAbility());
            if (sa.getApi() != null) {
                o.addProperty("api", sa.getApi().name()); // e.g. "ChangeZone" for Evolving Wilds
            }
            o.addProperty("forge_would_play", forgeOk.get(i));
            if (whatIf.get(i) != null) {
                // Look-ahead: board score after this play minus after passing
                // (Forge's scale: a card in hand ~5, a life point 2, a 5/5 ~225).
                o.addProperty(isAbilityCheck.get(i) ? "ability_what_if" : "what_if", whatIf.get(i));
            }
            // Everything the play does, step by step (for "role" labels in Python):
            // Lightning Bolt = [DealDamage], a Charm = the modes Forge's AI picked.
            o.add("effects", effects(sa));
            if (isModal(sa)) {
                o.add("modes_chosen", modeNames(sa.getChosenList()));
                o.add("modes_all", modeNames(sa.getAdditionalAbilityList("Choices")));
            }
            if (sa.isSpell() && sa.getHostCard().isPermanent() && etbHasNoTarget(sa)) {
                // A creature whose "when this enters, destroy target ..." has
                // nothing to hit right now: it would only be its body.
                o.addProperty("etb_no_target", true);
            }
            if (sa.isSpell() && !sa.getHostCard().isPermanent() && spellHitsNothing(sa)) {
                // An instant or sorcery whose "up to" targets have nothing to
                // aim at right now: legal to cast, but it would do nothing.
                o.addProperty("hits_nothing", true);
            }
            if (sa.getHostCard().getZone() != null) {
                // Where the card is: "Hand", "Exile" (impulse draw: playable for a short time), "Graveyard"...
                o.addProperty("zone", sa.getHostCard().getZone().getZoneType().name());
            }
            if (sa.costHasManaX()) {
                o.addProperty("max_x", maxXCached(sa)); // the biggest X we could pay right now
            }
            JsonObject sacrifice = sacrificePrice(sa);
            if (sacrifice != null) {
                // The play costs a creature (or another permanent): which ones could
                // pay, and which one Forge's AI would give up. Python sees the price.
                o.add("sacrifice_cost", sacrifice);
            }
            options.add(o);
        }
        JsonObject extra = new JsonObject();
        extra.add("options", options);

        JsonElement choice = ask("choose_play", extra).get("choice");
        if (isNull(choice)) {
            return null; // pass priority
        }
        int index = choice.getAsInt();
        if (index < 0 || index >= plays.size()) {
            System.err.println("[bridge] Python chose option " + index + " which does not exist; passing.");
            return null;
        }
        SpellAbility sa = plays.get(index);
        if (usesTargeting(sa) && !chooseTargets(sa)) {
            return null; // no legal targets after all: pass instead of a cast that fails
        }
        if (sa.costHasManaX() && !chooseX(sa)) {
            return null; // can't pay any X after all
        }
        List<SpellAbility> chosen = new ArrayList<>();
        chosen.add(sa);
        return chosen; // Forge then calls playChosenSpellAbility(), which the AI handles
    }

    // ------------------------------------------------------------------
    // 2c. Sacrifice as a cost ("Sacrifice a creature: ...")
    // ------------------------------------------------------------------

    /**
     * The price of a play whose cost sacrifices something that isn't the card
     * itself (Jinxed Idol: "Sacrifice a creature: ..."). Python used to see
     * such an ability as free, and Forge's AI then gave up its "worst"
     * creature, which was often the commander (its only creature).
     *
     * {"amount": 1, "candidates": [cards], "forge_pick": card id}, or null
     * when the play sacrifices nothing (or only itself, like a Treasure).
     */
    private JsonObject sacrificePrice(SpellAbility sa) {
        if (sa.getPayCosts() == null || sa.isLandAbility()) {
            return null;
        }
        for (forge.game.cost.CostPart part : sa.getPayCosts().getCostParts()) {
            if (!(part instanceof forge.game.cost.CostSacrifice sac) || sac.payCostFromSource()
                    || "All".equals(sac.getAmount()) || "OriginalHost".equals(sac.getType())) {
                continue;
            }
            try {
                int amount = sac.getAbilityAmount(sa);
                CardCollection cands = new CardCollection(forge.game.card.CardLists.getValidCards(
                        getPlayer().getCardsIn(ZoneType.Battlefield), sac.getType().split(";"),
                        getPlayer(), sa.getHostCard(), sa));
                if (cands.isEmpty()) {
                    return null;
                }
                JsonObject out = new JsonObject();
                out.addProperty("amount", amount);
                JsonArray list = new JsonArray();
                for (Card c : cands) {
                    list.add(StateSnapshot.card(c));
                }
                out.add("candidates", list);
                Card pick = forgeSacrificePick(cands, sa);
                if (pick != null) {
                    out.addProperty("forge_pick", pick.getId());
                }
                return out;
            } catch (RuntimeException e) {
                return null; // an odd cost: no price shown, as before
            }
        }
        return null;
    }

    /** The card Forge's AI would sacrifice from this list: its "SacCost" preference, else its least valuable one. */
    private Card forgeSacrificePick(CardCollection cands, SpellAbility sa) {
        Card pref = ComputerUtil.getCardPreference(getPlayer(), sa.getHostCard(), "SacCost", cands, sa);
        return pref != null ? pref : forge.ai.ComputerUtilCard.getWorstAI(cands);
    }

    /** The play being put on the stack right now (for the sacrifice question). */
    private SpellAbility playing;

    /**
     * Forge's AI pays the costs of the play Python chose. For "sacrifice a
     * creature" it asks its simulation picker, which asks an "interceptor"
     * first when there is one. We put one in place while our play is paid:
     * Python (choose_sacrifice) picks which creature goes, with Forge's pick
     * as a hint. Python may answer null: then Forge's pick stays (old Boys,
     * SimpleBot). Casualty's sacrifice is paid here too.
     */
    @Override
    public boolean playChosenSpellAbility(SpellAbility sa) {
        if (sa.isLandAbility()) {
            return super.playChosenSpellAbility(sa);
        }
        forge.ai.simulation.SpellAbilityPicker picker = getAi().getSimulationPicker();
        if (picker == null) {
            return super.playChosenSpellAbility(sa);
        }
        playing = sa;
        picker.setInterceptor(new SacrificeAsker(picker));
        try {
            return super.playChosenSpellAbility(sa);
        } finally {
            picker.setInterceptor(null);
            playing = null;
        }
    }

    /**
     * Answers the picker's "which card?" while our play is paid. Only
     * sacrifices reach it (the picker asks for hidden zone changes only in
     * Forge's full simulation mode, which we don't use). Modes go back to
     * Forge's normal choice.
     */
    private final class SacrificeAsker extends forge.ai.simulation.SpellAbilityChoicesIterator {
        private final forge.ai.simulation.SpellAbilityPicker picker;

        SacrificeAsker(forge.ai.simulation.SpellAbilityPicker picker) {
            super(null);
            this.picker = picker;
        }

        @Override
        public List<forge.game.spellability.AbilitySub> chooseModesForAbility(SpellAbility sa,
                List<forge.game.spellability.AbilitySub> choices, int min, int num, boolean allowRepeat) {
            picker.setInterceptor(null);
            try {
                return picker.chooseModeForAbility(sa, choices, min, num, allowRepeat);
            } finally {
                picker.setInterceptor(this);
            }
        }

        @Override
        public Card chooseCard(CardCollection fetchList) {
            SpellAbility sa = playing;
            Card suggestion = sa == null ? forge.ai.ComputerUtilCard.getWorstAI(fetchList)
                    : forgeSacrificePick(fetchList, sa);
            if (sa == null) {
                return suggestion;
            }
            return askSacrifice(sa, fetchList, suggestion);
        }
    }

    /** Ask Python which card to sacrifice; Forge's pick if it answers null or something odd. */
    private Card askSacrifice(SpellAbility sa, CardCollection cands, Card suggestion) {
        List<Card> list = new ArrayList<>(cands);
        JsonObject extra = new JsonObject();
        extra.add("spell", StateSnapshot.card(sa.getHostCard()));
        extra.addProperty("description", sa.toString());
        JsonArray arr = new JsonArray();
        for (int i = 0; i < list.size(); i++) {
            JsonObject c = StateSnapshot.card(list.get(i));
            c.addProperty("index", i);
            arr.add(c);
        }
        extra.add("candidates", arr);
        if (suggestion != null && list.contains(suggestion)) {
            extra.addProperty("suggested", list.indexOf(suggestion));
        }
        JsonElement choice = ask("choose_sacrifice", extra).get("choice");
        if (isNull(choice)) {
            return suggestion;
        }
        int i = choice.getAsInt();
        return i >= 0 && i < list.size() ? list.get(i) : suggestion;
    }

    /**
     * maxX answers for the current priority stop: legalPlays and the options
     * list both ask, and the mana can't change in between. Emptied at the
     * start of every chooseSpellAbilityToPlay.
     */
    private final Map<SpellAbility, Integer> maxXThisStop = new IdentityHashMap<>();

    /** maxX, asked at most once per ability per priority stop. */
    private int maxXCached(SpellAbility sa) {
        Integer known = maxXThisStop.get(sa);
        if (known == null) {
            known = maxX(sa);
            maxXThisStop.put(sa, known);
        }
        return known;
    }

    /** The biggest X this player could pay for the ability right now (0 if none). */
    private int maxX(SpellAbility sa) {
        Integer old = sa.getXManaCostPaid();
        try {
            return ComputerUtilMana.determineLeftoverMana(sa, getPlayer(), false);
        } catch (RuntimeException e) {
            return 0;
        } finally {
            sa.setXManaCostPaid(old); // the check may change X; put it back
        }
    }

    /**
     * Pick X for an X spell Python chose.
     *
     * Forge's AI only picks X while it is deciding to make a play itself.
     * When Python picked the play instead, X was never set and the spell was
     * cast with X = 0 (a Ravenous creature entered as a 0/0 and died).
     *
     * Now Forge's AI picks X first, the way it would for itself. That matters:
     * for Starstorm (X damage to every creature) it tries every X and keeps
     * the one that kills the most enemy creatures for the fewest of ours,
     * which is often not the biggest X. Targeted spells already got Forge's X
     * together with the targets.
     *
     * If Forge's AI wouldn't cast it at any X: a creature or other permanent
     * (Tervigon, Hydroid Krasis...) still gets the biggest X we can pay,
     * because bigger is simply better there. Anything else isn't cast:
     * Starstorm with no good X would only hurt us.
     *
     * @return false if the spell shouldn't be cast
     */
    private boolean chooseX(SpellAbility sa) {
        Integer chosen = sa.getXManaCostPaid();
        if (!usesTargeting(sa)) {
            sa.setXManaCostPaid(null);
            try {
                getAi().canPlaySa(sa); // sets X the way Forge's AI likes it
            } catch (RuntimeException e) {
                // a few cards throw here; fall back below
            }
            chosen = sa.getXManaCostPaid();
        }
        if (chosen == null || chosen < 1) {
            chosen = sa.isSpell() && sa.getHostCard().isPermanent() ? maxX(sa) : 0;
        }
        if (chosen < 1) {
            sa.setXManaCostPaid(null);
            return false;
        }
        sa.setXManaCostPaid(Math.min(chosen, maxX(sa)));
        return true;
    }

    /**
     * Would Forge's own AI make this play right now? A hint for Python: it
     * knows things like "fetch a land with Evolving Wilds" or "don't pump a
     * creature that isn't in combat". Land drops always count as yes.
     */
    private boolean forgeWouldPlay(SpellAbility sa) {
        return forgeWouldPlay(sa, null);
    }

    /** Look-ahead result of the last forgeWouldPlay call (null: not asked or not possible). */
    private Integer lastWhatIf;

    /**
     * As above; with a pass score, also look ahead (WhatIf) and leave the
     * gain in lastWhatIf. Done here because Forge's check picks the targets
     * and X its AI would use, and the simulation needs those.
     */
    private boolean forgeWouldPlay(SpellAbility sa, Integer passScore) {
        lastWhatIf = null;
        if (sa.isLandAbility()) {
            return true;
        }
        Integer oldX = sa.getXManaCostPaid();
        try {
            boolean ok = getAi().canPlaySa(sa).willingToPlay();
            if (passScore != null) {
                Integer played = WhatIf.bestPlayScore(getGame(), getPlayer(), sa);
                if (played != null) {
                    lastWhatIf = played - passScore;
                }
            }
            return ok;
        } catch (RuntimeException e) {
            return false; // a few cards throw here; call it a no
        } finally {
            sa.setXManaCostPaid(oldX); // the check picks an X as a side effect too
            for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
                a.resetTargets(); // the check picks targets as a side effect; forget them
            }
        }
    }

    // ------------------------------------------------------------------
    // 2b. Targets for the play Python just chose
    // ------------------------------------------------------------------

    /** Params worth passing to Python: how big, from where to where, who may be targeted. */
    private static final String[] EFFECT_PARAMS = {"NumAtt", "NumDef", "Origin", "Destination", "CounterType", "ValidTgts"};

    /**
     * What a play does, one entry per step: {"api": "DealDamage", "params": {...}}.
     * For a modal spell the steps of the modes Forge's AI chose (the Charm
     * itself is only "choose a mode", it does nothing on its own).
     */
    private static JsonArray effects(SpellAbility sa) {
        JsonArray out = new JsonArray();
        List<SpellAbility> starts = new ArrayList<>();
        if (isModal(sa)) {
            if (sa.getChosenList() != null) {
                starts.addAll(sa.getChosenList());
            }
        } else {
            starts.add(sa);
        }
        for (SpellAbility start : starts) {
            addEffects(start, out);
        }
        return out;
    }

    /** One entry per step of ``start`` and its sub-abilities ("then ..."). */
    private static void addEffects(SpellAbility start, JsonArray out) {
        for (SpellAbility a = start; a != null; a = a.getSubAbility()) {
            if (a.getApi() == null) {
                continue;
            }
            JsonObject e = new JsonObject();
            e.addProperty("api", a.getApi().name());
            e.addProperty("targets", a.usesTargeting());
            JsonObject params = new JsonObject();
            for (String key : EFFECT_PARAMS) {
                if (a.hasParam(key)) {
                    params.addProperty(key, a.getParam(key));
                }
            }
            e.add("params", params);
            out.add(e);
        }
    }

    private static JsonArray modeNames(List<? extends SpellAbility> modes) {
        JsonArray out = new JsonArray();
        if (modes != null) {
            for (SpellAbility m : modes) {
                out.add(m.getDescription());
            }
        }
        return out;
    }

    /**
     * Forge's AI picks the modes of a modal spell or trigger. We keep its
     * pick, but log it ("Detail: ... modes ...") so we can see how good its
     * choices are before deciding whether the Boys should learn to pick.
     */
    @Override
    public List<forge.game.spellability.AbilitySub> chooseModeForAbility(SpellAbility sa,
            List<forge.game.spellability.AbilitySub> possible, int min, int num, boolean allowRepeat) {
        List<forge.game.spellability.AbilitySub> chosen = super.chooseModeForAbility(sa, possible, min, num, allowRepeat);
        chosen = askModes(sa, possible, min, num, allowRepeat, chosen);
        try {
            List<String> picked = new ArrayList<>();
            List<String> skipped = new ArrayList<>();
            for (forge.game.spellability.AbilitySub m : possible) {
                (chosen != null && chosen.contains(m) ? picked : skipped).add(m.getDescription());
            }
            getGame().getGameLog().add(forge.game.GameLogEntryType.INFORMATION,
                    "Detail: " + getPlayer().getName() + " modes for " + sa.getHostCard().getName()
                    + ": chose " + (picked.isEmpty() ? "nothing" : String.join(" + ", picked))
                    + (skipped.isEmpty() ? "" : " (not: " + String.join(" / ", skipped) + ")"));
        } catch (RuntimeException e) {
            // logging only; never break the game over it
        }
        return chosen;
    }

    /**
     * Ask Python which modes to choose ("choose up to X" triggers like Riku's,
     * charms...). Forge's AI pick is sent along as a hint; null, or an answer
     * that doesn't fit the rules (too few, too many, repeats), keeps it.
     */
    private List<forge.game.spellability.AbilitySub> askModes(SpellAbility sa,
            List<forge.game.spellability.AbilitySub> possible, int min, int num, boolean allowRepeat,
            List<forge.game.spellability.AbilitySub> forgePick) {
        if (possible == null || possible.isEmpty() || sa.hasParam("Pawprint")) {
            // Pawprint charms (the Seasons) spend a budget of pawprints, not a
            // count of modes: Forge's AI keeps those for now.
            return forgePick;
        }
        try {
            JsonObject extra = new JsonObject();
            extra.add("source", StateSnapshot.card(sa.getHostCard()));
            extra.addProperty("description", sa.getDescription());
            extra.addProperty("min", min);
            extra.addProperty("max", num);
            JsonArray modes = new JsonArray();
            JsonArray suggested = new JsonArray();
            for (int i = 0; i < possible.size(); i++) {
                forge.game.spellability.AbilitySub m = possible.get(i);
                JsonObject mj = new JsonObject();
                mj.addProperty("index", i);
                mj.addProperty("description", m.getDescription());
                JsonArray eff = new JsonArray();
                addEffects(m, eff);
                mj.add("effects", eff);
                // Can this mode work right now? A mode whose target doesn't
                // exist (no artifact to destroy, no spell in my graveyard), or
                // whose extra Spree cost I can't pay, makes the cast fail and
                // the card bounces back to hand (seen 16 times in 11 replays).
                if (m.getActivatingPlayer() == null) {
                    m.setActivatingPlayer(getPlayer()); // "your graveyard" needs to know who "you" is
                }
                mj.addProperty("has_targets", modeHasTargets(m));
                mj.addProperty("extra_cost", modeExtraCost(m));
                modes.add(mj);
                if (forgePick != null && forgePick.contains(m)) {
                    suggested.add(i);
                }
            }
            extra.add("modes", modes);
            extra.add("suggested", suggested);
            // Mana I can spend on extra mode costs: what I could make right now
            // minus the spell's own cost. Not sent for triggers (nothing to pay).
            int budget = modeManaBudget(sa);
            if (budget >= 0) {
                extra.addProperty("mana_budget", budget);
            }
            // Can I still play a land this turn? (An exiled card that turns out to be a land.)
            Player me = getPlayer();
            boolean myTurn = getGame().getPhaseHandler().isPlayerTurn(me);
            extra.addProperty("land_drop_left", myTurn
                    && (me.getMaxLandPlaysInfinite() || me.getLandsPlayedThisTurn() < me.getMaxLandPlays()));
            JsonElement choice = ask("choose_mode", extra).get("choice");
            if (isNull(choice) || !choice.isJsonArray()) {
                return forgePick;
            }
            List<forge.game.spellability.AbilitySub> picked = new ArrayList<>();
            for (JsonElement e : choice.getAsJsonArray()) {
                int i = e.getAsInt();
                if (i < 0 || i >= possible.size() || (!allowRepeat && picked.contains(possible.get(i)))) {
                    return forgePick;
                }
                picked.add(possible.get(i));
            }
            if (picked.size() < min || picked.size() > num) {
                return forgePick;
            }
            if (!modesCanWork(picked, budget)) {
                return forgePick; // a mode with no target, or more than I can pay
            }
            if (!fillModeTargets(sa, picked)) {
                return forgePick;
            }
            return picked;
        } catch (RuntimeException e) {
            return forgePick; // never break the game over a mode choice
        }
    }

    /**
     * Forge's AI only picked targets for the modes it would have chosen. A mode
     * the bot chose instead has none yet, and the cast would fail: "Couldn't
     * add to stack, failed to target" (Prismari Command's Treasure mode,
     * replays 2026-12-07). So the bot picks targets for those parts too.
     *
     * @return false if some part still has no legal targets
     */
    private boolean fillModeTargets(SpellAbility sa, List<forge.game.spellability.AbilitySub> picked) {
        for (forge.game.spellability.AbilitySub m : picked) {
            for (SpellAbility a = m; a != null; a = a.getSubAbility()) {
                if (!a.usesTargeting() || a.isTargetNumberValid() && !a.getTargets().isEmpty()) {
                    continue;
                }
                List<GameEntity> candidates = new ArrayList<>(a.getTargetRestrictions().getAllCandidates(a));
                if (candidates.isEmpty()) {
                    if (a.getMinTargets() > 0) {
                        return false;
                    }
                    continue;
                }
                if (a.getActivatingPlayer() == null) {
                    a.setActivatingPlayer(getPlayer());
                }
                a.resetTargets();
                askTargets(sa, a, candidates, false);
                if (a.getTargets().isEmpty() && a.getMinTargets() > 0) {
                    a.getTargets().add(candidates.get(0)); // the bot kept "no pick": the first legal one
                }
                if (!a.isTargetNumberValid()) {
                    return false;
                }
            }
        }
        return true;
    }

    /** Does every part of this mode that must target have something to target? */
    private static boolean modeHasTargets(SpellAbility mode) {
        for (SpellAbility a = mode; a != null; a = a.getSubAbility()) {
            if (a.usesTargeting() && a.getMinTargets() > 0
                    && a.getTargetRestrictions().getAllCandidates(a).isEmpty()) {
                return false;
            }
        }
        return true;
    }

    /** A Spree mode's extra cost ("+ {3} — ..."), as mana value. 0 for other modes. */
    private static int modeExtraCost(SpellAbility mode) {
        if (!mode.hasParam("ModeCost")) {
            return 0;
        }
        try {
            return new forge.game.cost.Cost(mode.getParam("ModeCost"), false).getTotalMana().getCMC();
        } catch (RuntimeException e) {
            return 0;
        }
    }

    /**
     * Mana left for extra mode costs when casting this spell: the mana I could
     * make right now minus the spell's own mana value. -1 when there's nothing
     * to pay for (a trigger) or it can't be worked out.
     */
    private int modeManaBudget(SpellAbility sa) {
        if (!sa.isSpell()) {
            return -1;
        }
        try {
            int have = forge.ai.ComputerUtilMana.getAvailableManaEstimate(getPlayer(), false);
            int cost = sa.getPayCosts() == null || sa.getPayCosts().getTotalMana() == null
                    ? 0 : sa.getPayCosts().getTotalMana().getCMC();
            return Math.max(0, have - cost);
        } catch (RuntimeException e) {
            return -1;
        }
    }

    /** Every picked mode has its targets, and their extra costs fit the budget (-1 = don't check). */
    private static boolean modesCanWork(List<forge.game.spellability.AbilitySub> picked, int budget) {
        int extra = 0;
        for (forge.game.spellability.AbilitySub m : picked) {
            if (!modeHasTargets(m)) {
                return false;
            }
            extra += modeExtraCost(m);
        }
        return budget < 0 || extra <= budget;
    }

    /** A "choose one or more" spell or ability (Charm, Spree, Escalate...). */
    private static boolean isModal(SpellAbility sa) {
        return sa.getApi() == forge.game.ability.ApiType.Charm && !sa.isTrigger();
    }

    /**
     * Does some part of this play need a target that doesn't exist right now?
     * Then casting it would do nothing (or fail), so it isn't offered.
     * Modal spells pick their targets per mode later: see isModal.
     */
    private static boolean lacksTargets(SpellAbility sa) {
        try {
            for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
                if (a.usesTargeting() && a.getMinTargets() > 0
                        && a.getTargetRestrictions().getAllCandidates(a).isEmpty()) {
                    return true;
                }
            }
        } catch (RuntimeException e) {
            // odd cards: assume it has targets
        }
        return false;
    }

    /**
     * An instant or sorcery that would do nothing right now: it has parts with
     * targets, none of them has anything legal to aim at (only "up to" targets
     * can be empty and still be cast), and its other parts only act on those
     * targets or move the spell itself. Reconstruct History with no artifact,
     * enchantment, instant, sorcery or planeswalker card in my graveyard: all
     * five "up to one target" parts are empty, and "exile it" is all that is left.
     * A part that does something on its own (draw a card, deal damage to each
     * opponent) means the spell does something, so no flag.
     */
    private static boolean spellHitsNothing(SpellAbility sa) {
        boolean targets = false;
        try {
            for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
                if (a.usesTargeting()) {
                    targets = true;
                    if (!a.getTargetRestrictions().getAllCandidates(a).isEmpty()) {
                        return false;
                    }
                } else if (!actsOnTargetsOrItself(a)) {
                    return false;
                }
            }
        } catch (RuntimeException e) {
            return false; // odd cards: say nothing
        }
        return targets;
    }

    /** A part without targets that only works on earlier targets, or moves the spell card itself. */
    private static boolean actsOnTargetsOrItself(SpellAbility a) {
        String defined = String.valueOf(a.getParam("Defined"));
        if (defined.startsWith("Targeted") || defined.startsWith("Parent") || defined.startsWith("Remembered")
                || defined.equals("Self")) {
            return true;
        }
        // "Exile CARDNAME" after the spell resolves: a move from the stack.
        return a.getApi() == forge.game.ability.ApiType.ChangeZone && "Stack".equals(a.getParam("Origin"));
    }

    /**
     * A permanent spell whose "when this enters" trigger needs a target, and
     * there is none right now (Witch Enchanter with no opposing artifact or
     * enchantment). The spell is still worth its body; Python decides.
     */
    private boolean etbHasNoTarget(SpellAbility sa) {
        try {
            for (forge.game.trigger.Trigger t : sa.getHostCard().getTriggers()) {
                if (t.getMode() != forge.game.trigger.TriggerType.ChangesZone
                        || !"Battlefield".equals(t.getParam("Destination"))
                        || !String.valueOf(t.getParam("ValidCard")).contains("Card.Self")) {
                    continue;
                }
                SpellAbility effect = t.ensureAbility();
                if (effect == null) {
                    continue;
                }
                effect.setActivatingPlayer(getPlayer());
                if (effect.usesTargeting()) {
                    return lacksTargets(effect);
                }
            }
        } catch (RuntimeException e) {
            // odd cards: say nothing
        }
        return false;
    }

    /**
     * Ask Python for the targets of one targeting part ``a`` of ``sa``.
     * Forge's AI has already picked targets; they go along as "suggested", and
     * Python can keep them (answer null) or pick others from ``candidates``.
     */
    private void askTargets(SpellAbility sa, SpellAbility a, List<GameEntity> candidates, boolean trigger) {
        JsonArray candJson = new JsonArray();
        JsonArray suggested = new JsonArray();
        for (int i = 0; i < candidates.size(); i++) {
            GameEntity e = candidates.get(i);
            JsonObject cj;
            if (e instanceof Card c) {
                cj = StateSnapshot.card(c);
                cj.addProperty("is_player", false);
                if (c.getZone() != null) {
                    cj.addProperty("zone", c.getZone().getZoneType().name()); // "Battlefield", "Graveyard", ...
                }
            } else {
                Player p = (Player) e;
                cj = new JsonObject();
                cj.addProperty("name", p.getName());
                cj.addProperty("life", p.getLife());
                cj.addProperty("is_player", true);
            }
            cj.addProperty("index", i);
            candJson.add(cj);
            if (a.getTargets().contains(e)) {
                suggested.add(i);
            }
        }
        JsonObject extra = new JsonObject();
        extra.add("source", StateSnapshot.card(sa.getHostCard()));
        extra.addProperty("description", a.getDescription());
        // What the ability does, in Forge's own terms, e.g. "Destroy", "DealDamage", "Pump".
        extra.addProperty("api", a.getApi() == null ? null : a.getApi().name());
        // What happens next ("suspect target creature. Then goad ..."): the sub-abilities' apis.
        JsonArray subApis = new JsonArray();
        for (SpellAbility s = a.getSubAbility(); s != null; s = s.getSubAbility()) {
            if (s.getApi() != null) {
                subApis.add(s.getApi().name());
            }
        }
        extra.add("sub_apis", subApis);
        JsonObject params = new JsonObject();
        // Attributes ("Suspected") and KW ("Flying") say what the effect gives,
        // so Python can see a target that already has it (redundant.py).
        for (String key : new String[] {"NumAtt", "NumDef", "Origin", "Destination", "CounterType", "ValidTgts",
                "Attributes", "KW"}) {
            if (a.hasParam(key)) {
                params.addProperty(key, a.getParam(key)); // e.g. NumAtt "-2" = a shrink; ValidTgts "Creature.YouCtrl" = your own
            }
        }
        extra.add("params", params);
        extra.addProperty("min", a.getMinTargets());
        extra.addProperty("max", Math.min(a.getMaxTargets(), candidates.size()));
        extra.add("candidates", candJson);
        extra.add("suggested", suggested); // what Forge's AI would pick
        extra.addProperty("trigger", trigger); // a triggered ability ("target opponent creates a Treasure")
        JsonElement choice = ask("choose_targets", extra).get("choice");

        if (!isNull(choice)) {
            a.resetTargets();
            for (JsonElement idx : choice.getAsJsonArray()) {
                int i = idx.getAsInt();
                if (i >= 0 && i < candidates.size() && a.canTarget(candidates.get(i))
                        && !a.getTargets().contains(candidates.get(i)) && a.canAddMoreTarget()) {
                    a.getTargets().add(candidates.get(i));
                } else {
                    System.err.println("[bridge] Ignoring illegal target " + i + " for " + a);
                }
            }
            divideEvenly(a);
        }
    }

    /**
     * "Distribute three +1/+1 counters among one, two or three targets":
     * after Python picks the targets, say how much each one gets. Forge's
     * AI does this while picking its own targets; when Python picks other
     * targets nothing is split yet, and Forge crashes when the ability
     * resolves (getDividedValue is null). We split the total as evenly as
     * we can (any leftover goes to the first targets), and drop targets
     * that would get nothing.
     */
    static void divideEvenly(SpellAbility a) {
        if (!a.isDividedAsYouChoose() || a.getTargets().isEmpty()) {
            return;
        }
        Integer total = a.getDividedValue();
        if (total == null) {
            total = AbilityUtils.calculateAmount(a.getHostCard(), a.getParam("DividedAsYouChoose"), a);
        }
        List<GameObject> targets = new ArrayList<>();
        a.getTargets().forEach(targets::add);
        if (total <= 0) {
            return;
        }
        if (targets.size() > total) {
            targets = targets.subList(0, total); // 2 counters can't go on 3 creatures
        }
        a.resetTargets();
        int n = targets.size();
        for (int i = 0; i < n; i++) {
            a.getTargets().add(targets.get(i));
            a.addDividedAllocation(targets.get(i), total / n + (i < total % n ? 1 : 0));
        }
    }

    /**
     * Triggered abilities going on the stack. Forge's AI picks their targets
     * first; then Python may change any part that aims at players or
     * permanents ("target opponent creates a tapped Treasure" from Generous
     * Plunderer goes to whoever a deal says; Nelly's "suspect target creature,
     * then goad it" can go at an opponent's creature instead of her own).
     * Everything else goes through Forge's AI unchanged.
     */
    @Override
    public void orderAndPlaySimultaneousSa(List<SpellAbility> activePlayerSAs) {
        for (SpellAbility sa : orderSimultaneousSa(activePlayerSAs)) {
            boolean plain = sa.isTrigger() && !sa.isCopied() && sa.getApi() != ApiType.Charm
                    && !sa.hasParam("TargetingPlayer");
            if (!plain || !pythonPicksTriggerTargets(sa)) {
                super.orderAndPlaySimultaneousSa(List.of(sa));
                continue;
            }
            if (getAi().doTrigger(sa, true)) {
                for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
                    if (!a.usesTargeting()) {
                        continue;
                    }
                    List<GameEntity> candidates = new ArrayList<>(a.getTargetRestrictions().getAllCandidates(a));
                    if (candidates.isEmpty() || (candidates.size() < 2 && !ownGraveyardOnly(candidates))) {
                        continue; // nothing to choose (but "up to one card from your graveyard" can be 0 or 1)
                    }
                    List<GameEntity> before = new ArrayList<>();
                    a.getTargets().getTargetEntities().forEach(before::add);
                    askTargets(sa, a, candidates, true);
                    if (!a.isTargetNumberValid()) {
                        a.resetTargets(); // Python's answer didn't work: keep Forge's pick
                        for (GameEntity e : before) {
                            a.getTargets().add(e);
                        }
                        divideEvenly(a);
                    }
                }
                ComputerUtil.playStack(sa, getPlayer(), getGame());
            }
        }
    }

    /**
     * An optional triggered ability ("At the beginning of your upkeep, you may
     * create a Treasure token. When you do, target opponent creates..."):
     * Python may say yes or no; null leaves it to Forge's AI. Forge's AI never
     * gives an opponent a Treasure, which a deal or a sharing plan can need.
     */
    @Override
    public boolean confirmTrigger(WrappedAbility wrapper) {
        if (wrapper.isMandatory()) {
            return true;
        }
        int turn = getGame().getPhaseHandler().getTurn();
        if (turn != optionalTriggerTurn) {
            optionalTriggerTurn = turn;
            optionalTriggersThisTurn.clear();
        }
        String loopKey = wrapper.getHostCard().getName() + "|" + wrapper.getWrappedAbility().getDescription();
        if (optionalTriggersThisTurn.getOrDefault(loopKey, 0) >= MAX_SAME_OPTIONAL_TRIGGER_PER_TURN) {
            return false; // loop guard (see optionalTriggersThisTurn)
        }
        boolean yes = askConfirmTrigger(wrapper);
        if (yes) {
            optionalTriggersThisTurn.merge(loopKey, 1, Integer::sum);
        }
        return yes;
    }

    /**
     * Several of my abilities trigger at once: which goes on the stack first?
     * (Forge handover step 5, trigger order: Adam, 2026-12-21.) Forge's AI
     * orders them first; Python gets that order as a hint and may answer a
     * new order, or null to keep Forge's.
     */
    @Override
    public List<SpellAbility> orderSimultaneousSa(List<SpellAbility> activePlayerSAs) {
        List<SpellAbility> forgeOrder = super.orderSimultaneousSa(activePlayerSAs);
        if (forgeOrder.size() < 2) {
            return forgeOrder;
        }
        JsonObject extra = new JsonObject();
        JsonArray cands = new JsonArray();
        for (int i = 0; i < forgeOrder.size(); i++) {
            SpellAbility sa = forgeOrder.get(i);
            JsonObject c = StateSnapshot.card(sa.getHostCard());
            c.addProperty("index", i);
            c.addProperty("description", sa.getDescription());
            c.addProperty("trigger", sa.isTrigger());
            cands.add(c);
        }
        extra.add("candidates", cands);  // in Forge's order: index 0 goes on the stack first
        JsonElement choice = ask("order_triggers", extra).get("choice");
        if (isNull(choice) || !choice.isJsonArray() || choice.getAsJsonArray().size() != forgeOrder.size()) {
            return forgeOrder;
        }
        List<SpellAbility> order = new ArrayList<>();
        boolean[] used = new boolean[forgeOrder.size()];
        for (JsonElement e : choice.getAsJsonArray()) {
            int i = e.getAsInt();
            if (i < 0 || i >= forgeOrder.size() || used[i]) {
                return forgeOrder;
            }
            used[i] = true;
            order.add(forgeOrder.get(i));
        }
        return order;
    }

    private boolean askConfirmTrigger(WrappedAbility wrapper) {
        JsonObject extra = new JsonObject();
        extra.add("source", StateSnapshot.card(wrapper.getHostCard()));
        extra.addProperty("description", wrapper.getWrappedAbility().getDescription());
        // Forge's own answer first: the hint for a Boy who decides himself
        // ("may" handover, step 5), and the answer when Python says null.
        // Forge's AI puts back any targets it tried (PlayerControllerAi).
        boolean forgeYes = super.confirmTrigger(wrapper);
        extra.addProperty("suggested", forgeYes);
        JsonElement choice = ask("confirm_trigger", extra).get("choice");
        if (isNull(choice)) {
            return forgeYes;
        }
        return choice.getAsBoolean();
    }

    /**
     * Some part of this ability targets, and every such part can only target
     * players, permanents, or cards in my own graveyard. Forge's AI never
     * picks any of "exile up to X target instant cards from your graveyard"
     * (Zethi / Chun-Li): it treats exiling as removal, even of your own cards.
     */
    private boolean pythonPicksTriggerTargets(SpellAbility sa) {
        boolean any = false;
        try {
            for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
                if (!a.usesTargeting()) {
                    continue;
                }
                for (GameEntity e : a.getTargetRestrictions().getAllCandidates(a)) {
                    if (!(e instanceof Player) && !(e instanceof Card c && (c.isInPlay() || inMyGraveyard(c)))) {
                        return false; // a spell on the stack, an opponent's graveyard card...: Forge's AI
                    }
                }
                any = true;
            }
        } catch (RuntimeException e) {
            return false; // odd cards: leave them to Forge's AI
        }
        return any;
    }

    /** A card in my own graveyard. */
    private boolean inMyGraveyard(Card c) {
        return c.isInZone(ZoneType.Graveyard) && c.getOwner() == getPlayer();
    }

    /** Every candidate is a card in my own graveyard. */
    private boolean ownGraveyardOnly(List<GameEntity> candidates) {
        for (GameEntity e : candidates) {
            if (!(e instanceof Card c && inMyGraveyard(c))) {
                return false;
            }
        }
        return true;
    }

    /** Whether the ability or any of its sub-abilities ("then ...") has targets. */
    private static boolean usesTargeting(SpellAbility sa) {
        for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
            if (a.usesTargeting()) {
                return true;
            }
        }
        return false;
    }

    /**
     * Fill in the targets of a play Python chose.
     *
     * First Forge's AI picks targets the way it would for itself; that is
     * sent to Python as "suggested". Then Python is asked for each part of the
     * ability that targets: it can keep the suggestion (answer null) or pick
     * other targets from the list of legal ones.
     *
     * @return false if the play can't get legal targets, so it shouldn't be cast
     */
    private boolean chooseTargets(SpellAbility sa) {
        for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
            a.resetTargets();
        }
        try {
            getAi().canPlaySa(sa); // the AI's check fills in the targets it likes (its verdict is ignored)
        } catch (RuntimeException e) {
            // a few cards throw here; Python can still choose
        }

        for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
            if (!a.usesTargeting()) {
                continue;
            }
            List<GameEntity> candidates = new ArrayList<>(a.getTargetRestrictions().getAllCandidates(a));
            if (candidates.isEmpty() && a.getMinTargets() > 0) {
                return false; // nothing to target: no need to ask
            }
            askTargets(sa, a, candidates, false);
            if (!a.isTargetNumberValid() || (a.getMinTargets() > 0 && a.getTargets().isEmpty())) {
                return false;
            }
        }
        return getGame().getStack().hasLegalTargeting(sa);
    }

    // ------------------------------------------------------------------
    // 3. Attacks
    // ------------------------------------------------------------------

    /** Which turn we last asked Python to attack, and how often this turn. */
    private int attackAskTurn = -1;
    private int attackAsksThisTurn = 0;

    @Override
    public void declareAttackers(Player attacker, Combat combat) {
        // Forge asks again when an attack can't be paid for ("can't attack you
        // unless its controller pays {2}": Summon: Yojimbo, Ghostly Prison).
        // Python would pick the same attack forever, so from the third ask in a
        // turn (an extra combat is the second) Forge's AI declares, and it
        // knows how to pay or skip the tax.
        int turn = getGame().getPhaseHandler().getTurn();
        attackAsksThisTurn = turn == attackAskTurn ? attackAsksThisTurn + 1 : 1;
        attackAskTurn = turn;
        if (attackAsksThisTurn > 2) {
            super.declareAttackers(attacker, combat);
            try {
                // Say so in the main log: otherwise the bot's attack line above
                // looks like an attack that did nothing (Ghostly Prison, replay 2026-12-07).
                getGame().getGameLog().add(forge.game.GameLogEntryType.INFORMATION,
                        getPlayer().getName() + " couldn't pay the attack tax for that attack; Forge's AI"
                        + " chose the attack instead (" + combat.getAttackers().size() + " attacking).");
            } catch (RuntimeException e) {
                // logging only
            }
            return;
        }
        List<Card> possible = new ArrayList<>();
        for (Card c : attacker.getCreaturesInPlay()) {
            if (CombatUtil.canAttack(c)) {
                possible.add(c);
            }
        }
        if (possible.isEmpty()) {
            return; // nobody can attack, no need to ask
        }

        // Who can be attacked: opponents, their planeswalkers and battles.
        List<GameEntity> defenders = new ArrayList<>(combat.getDefenders());
        JsonArray defendersJson = new JsonArray();
        for (int i = 0; i < defenders.size(); i++) {
            GameEntity d = defenders.get(i);
            JsonObject dj = new JsonObject();
            dj.addProperty("index", i);
            dj.addProperty("name", d.getName());
            dj.addProperty("is_player", d instanceof Player);
            defendersJson.add(dj);
        }

        JsonArray attackersJson = new JsonArray();
        for (Card c : possible) {
            JsonObject aj = StateSnapshot.card(c);
            JsonArray legal = new JsonArray();
            for (int i = 0; i < defenders.size(); i++) {
                if (CombatUtil.canAttack(c, defenders.get(i))) {
                    legal.add(i);
                }
            }
            aj.add("can_attack", legal);
            // Mana it costs to attack each defender ("can't attack you unless
            // its controller pays {2}": Ghostly Prison, Propaganda). Only taxed
            // defenders are listed.
            JsonObject tax = new JsonObject();
            for (int i = 0; i < defenders.size(); i++) {
                try {
                    forge.game.cost.Cost cost = CombatUtil.getAttackCost(getGame(), c, defenders.get(i));
                    int mana = cost == null || cost.getTotalMana() == null ? 0 : cost.getTotalMana().getCMC();
                    if (mana > 0) {
                        tax.addProperty(String.valueOf(i), mana);
                    }
                } catch (RuntimeException e) {
                    // no tax info for this one
                }
            }
            if (tax.size() > 0) {
                aj.add("attack_tax", tax);
            }
            attackersJson.add(aj);
        }

        JsonObject extra = new JsonObject();
        extra.add("attackers", attackersJson);
        extra.add("defenders", defendersJson);
        try {
            // Mana I could spend on attack taxes right now.
            extra.addProperty("mana_open", forge.ai.ComputerUtilMana.getAvailableManaEstimate(getPlayer(), false));
        } catch (RuntimeException e) {
            // leave it out: Python then counts its untapped mana sources
        }
        JsonElement choice = ask("attack", extra).get("choice");
        if (isNull(choice)) {
            super.declareAttackers(attacker, combat); // Python said "you decide"
            return;
        }

        // choice looks like {"<card id>": <defender index>, ...}
        Map<Integer, Card> byId = new HashMap<>();
        for (Card c : possible) {
            byId.put(c.getId(), c);
        }
        for (Map.Entry<String, JsonElement> e : choice.getAsJsonObject().entrySet()) {
            Card c = byId.get(Integer.parseInt(e.getKey()));
            int d = e.getValue().getAsInt();
            if (c == null || d < 0 || d >= defenders.size() || !CombatUtil.canAttack(c, defenders.get(d))) {
                System.err.println("[bridge] Ignoring illegal attack " + e.getKey() + " -> " + d);
                continue;
            }
            combat.addAttacker(c, defenders.get(d));
        }

        // Forge checks rules like "must attack" or "can't attack alone".
        // If Python's attack breaks one, fall back to Forge's AI for this combat.
        if (!CombatUtil.validateAttackers(combat)) {
            System.err.println("[bridge] Python's attack broke an attack rule; Forge AI attacks instead.");
            combat.clearAttackers();
            super.declareAttackers(attacker, combat);
        }
    }

    // ------------------------------------------------------------------
    // 1b. Blocking: Forge's AI blocks first (the hint, and the fallback);
    //     Python may answer its own blocks (handover step 3, Adam 2026-12-21).
    // ------------------------------------------------------------------

    @Override
    public void declareBlockers(Player defender, Combat combat) {
        super.declareBlockers(defender, combat);
        if (defender != getPlayer()) {
            return;
        }
        List<Card> attackers = new ArrayList<>();
        for (Card a : combat.getAttackers()) {
            if (combat.getDefenderPlayerByAttacker(a) == defender) {
                attackers.add(a);
            }
        }
        List<Card> blockers = new ArrayList<>();
        CardCollection forgeBlockers = combat.getAllBlockers();
        for (Card b : defender.getCreaturesInPlay()) {
            if (CombatUtil.canBlock(b) || forgeBlockers.contains(b)) {
                blockers.add(b);
            }
        }
        if (attackers.isEmpty() || blockers.isEmpty()) {
            return;
        }
        // Forge's blocks: kept to send as the hint and to put back if
        // Python's blocks break a rule (menace, "must be blocked"...).
        List<Card[]> forgeBlocks = new ArrayList<>();
        JsonArray attackersJson = new JsonArray();
        for (Card a : attackers) {
            JsonObject aj = StateSnapshot.card(a);
            JsonArray can = new JsonArray();
            for (Card b : blockers) {
                if (CombatUtil.canBlock(a, b)) {
                    can.add(b.getId());
                }
            }
            JsonArray forgeIds = new JsonArray();
            for (Card b : combat.getBlockers(a)) {
                if (b.getController() == defender) {
                    forgeIds.add(b.getId());
                    forgeBlocks.add(new Card[] {a, b});
                }
            }
            aj.add("can_block", can);
            aj.add("forge_blockers", forgeIds);
            attackersJson.add(aj);
        }
        JsonArray blockersJson = new JsonArray();
        for (Card b : blockers) {
            blockersJson.add(StateSnapshot.card(b));
        }
        JsonObject extra = new JsonObject();
        extra.add("attackers", attackersJson);
        extra.add("blockers", blockersJson);
        JsonElement choice = ask("block", extra).get("choice");
        if (isNull(choice) || !choice.isJsonObject()) {
            return; // keep Forge's blocks
        }
        Map<Integer, Card> byId = new HashMap<>();
        for (Card c : attackers) byId.put(c.getId(), c);
        for (Card c : blockers) byId.put(c.getId(), c);
        clearMyBlocks(defender, combat);
        // choice looks like {"<blocker id>": <attacker id>, ...}
        for (Map.Entry<String, JsonElement> e : choice.getAsJsonObject().entrySet()) {
            Card b = byId.get(Integer.parseInt(e.getKey()));
            Card a = byId.get(e.getValue().getAsInt());
            if (a == null || b == null || !attackers.contains(a) || !blockers.contains(b)
                    || combat.getAllBlockers().contains(b) || !CombatUtil.canBlock(a, b, combat)) {
                System.err.println("[bridge] Ignoring illegal block " + e.getKey() + " -> " + e.getValue());
                continue;
            }
            combat.addBlocker(a, b);
        }
        if (CombatUtil.validateBlocks(combat, defender) != null) {
            System.err.println("[bridge] Python's blocks broke a block rule; Forge's blocks instead.");
            clearMyBlocks(defender, combat);
            for (Card[] ab : forgeBlocks) {
                combat.addBlocker(ab[0], ab[1]);
            }
        }
    }

    /**
     * My attacker is blocked by two or more creatures: which of them does its
     * damage kill? (Blocking handover, Adam 2026-12-21.) Only under today's
     * rules, where the attacker splits damage freely (overrideOrder). Forge's
     * split goes to Python as the hint; Python answers the blockers to kill,
     * in order, or null to keep Forge's split. The rest of the damage goes
     * to the player with trample, else to the first blocker it couldn't kill.
     */
    @Override
    public Map<Card, Integer> assignCombatDamage(Card attacker, forge.game.card.CardCollectionView blockers,
            forge.game.card.CardCollectionView remaining, int damageDealt, GameEntity defender, boolean overrideOrder) {
        Map<Card, Integer> forgeSplit = super.assignCombatDamage(attacker, blockers, remaining, damageDealt, defender, overrideOrder);
        if (forgeSplit == null || !overrideOrder || defender == null || blockers.size() < 2
                || attacker.getController() != getPlayer() || !attacker.isAttacking()) {
            return forgeSplit;
        }
        JsonArray cands = new JsonArray();
        Map<Integer, Card> byId = new HashMap<>();
        for (Card b : blockers) {
            JsonObject bj = StateSnapshot.card(b);
            bj.addProperty("lethal", ComputerUtilCombat.getEnoughDamageToKill(b, damageDealt, attacker, true));
            Integer f = forgeSplit.get(b);
            bj.addProperty("forge_damage", f == null ? 0 : f);
            cands.add(bj);
            byId.put(b.getId(), b);
        }
        JsonObject extra = new JsonObject();
        extra.add("attacker", StateSnapshot.card(attacker));
        extra.add("candidates", cands);
        extra.addProperty("damage", damageDealt);
        extra.addProperty("trample", attacker.hasKeyword(forge.game.keyword.Keyword.TRAMPLE));
        JsonElement choice = ask("assign_damage", extra).get("choice");
        if (isNull(choice) || !choice.isJsonArray()) {
            return forgeSplit;
        }
        Map<Card, Integer> split = new HashMap<>();
        int left = damageDealt;
        for (JsonElement e : choice.getAsJsonArray()) {
            Card b = byId.get(e.getAsInt());
            if (b == null || split.containsKey(b)) {
                return forgeSplit;
            }
            int need = ComputerUtilCombat.getEnoughDamageToKill(b, damageDealt, attacker, true);
            if (need > left) {
                break;
            }
            split.put(b, need);
            left -= need;
        }
        if (left > 0) {
            boolean trample = attacker.hasKeyword(forge.game.keyword.Keyword.TRAMPLE);
            boolean allDead = split.size() == blockers.size();
            if (trample && allDead) {
                split.put(null, left);
            } else {
                Card rest = null;
                for (Card b : blockers) {
                    if (!split.containsKey(b)) { rest = b; break; }
                }
                if (rest == null) rest = blockers.getFirst();
                split.merge(rest, left, Integer::sum);
            }
        }
        return split;
    }

    private static void clearMyBlocks(Player defender, Combat combat) {
        for (Card b : new ArrayList<>(combat.getAllBlockers())) {
            if (b.getController() == defender) {
                combat.undoBlockingAssignment(b);
            }
        }
    }

    // ------------------------------------------------------------------
    // 2a. Scry: Python decides (Forge's pick is the hint). Surveil: Forge's
    //     AI decides. We write down what happened either way.
    // ------------------------------------------------------------------

    /**
     * Forge's log only says "scry 2", not which cards went where. Add a
     * "Detail:" line to the game log (the viewer shows those in the
     * "Phases & mana" tab, not the main log), e.g.
     * "Detail: 1-Riku scry: [Island] on top, [Shock] to the bottom".
     */
    @Override
    public org.apache.commons.lang3.tuple.ImmutablePair<CardCollection, CardCollection> arrangeForScry(CardCollection topN) {
        org.apache.commons.lang3.tuple.ImmutablePair<CardCollection, CardCollection> result = super.arrangeForScry(topN);
        result = askScry(topN, result);
        logDetail("scry", result.getLeft(), result.getRight(), "the bottom");
        return result;
    }

    /**
     * Forge handover step 5, scry first (Adam, 2026-12-18): Python says for
     * each card whether it stays on top. Forge's AI only looks at a card's
     * front face, so it bottomed a spell with a land on the back while its
     * player was stuck on two lands. Python answers a list of the indexes to
     * keep on top, in order (first = drawn first), or null for Forge's pick.
     */
    private org.apache.commons.lang3.tuple.ImmutablePair<CardCollection, CardCollection> askScry(
            CardCollection topN, org.apache.commons.lang3.tuple.ImmutablePair<CardCollection, CardCollection> forge) {
        List<Card> list = new ArrayList<>(topN);
        if (list.isEmpty()) {
            return forge;
        }
        JsonObject extra = new JsonObject();
        JsonArray arr = new JsonArray();
        JsonArray suggested = new JsonArray();
        for (int i = 0; i < list.size(); i++) {
            JsonObject c = StateSnapshot.card(list.get(i));
            c.addProperty("index", i);
            arr.add(c);
            if (forge.getLeft() != null && forge.getLeft().contains(list.get(i))) {
                suggested.add(i); // Forge's AI keeps this one on top
            }
        }
        extra.add("candidates", arr);
        extra.add("suggested", suggested);
        JsonElement choice = ask("scry", extra).get("choice");
        if (isNull(choice) || !choice.isJsonArray()) {
            return forge;
        }
        CardCollection top = new CardCollection();
        for (JsonElement idx : choice.getAsJsonArray()) {
            int i = idx.getAsInt();
            if (i >= 0 && i < list.size() && !top.contains(list.get(i))) {
                top.add(list.get(i));
            }
        }
        CardCollection bottom = new CardCollection();
        for (Card c : list) {
            if (!top.contains(c)) {
                bottom.add(c);
            }
        }
        return org.apache.commons.lang3.tuple.ImmutablePair.of(top, bottom);
    }

    // ------------------------------------------------------------------
    // 2b. Discards from my own hand: Python decides (Forge's pick is the hint)
    // ------------------------------------------------------------------

    /**
     * "Discard a card", a looter, "discard two unless...": when I discard from
     * my own hand, Python may pick the cards (Forge handover step 4, Adam
     * 2026-12-21). Python answers a list of indexes, or null for Forge's pick
     * (the old Boys, and Prime until "discard" is switched on in his brain).
     * Someone else making me discard, or me choosing from another player's
     * hand, stays with Forge.
     */
    @Override
    public CardCollection chooseCardsToDiscardFrom(Player p, SpellAbility sa, CardCollection validCards, int min,
            int max, CardCollectionView visibleToChooser) {
        CardCollection forgePick = super.chooseCardsToDiscardFrom(p, sa, validCards, min, max, visibleToChooser);
        if (p != getPlayer()) {
            return forgePick;
        }
        return askDiscard(validCards, forgePick, min, max, sa);
    }

    /** The hand-size limit at the end of my turn: same question, Forge's pick as the hint. */
    @Override
    public CardCollectionView chooseCardsToDiscardToMaximumHandSize(int numDiscard) {
        CardCollectionView forgePick = super.chooseCardsToDiscardToMaximumHandSize(numDiscard);
        CardCollection hand = new CardCollection(getPlayer().getCardsIn(forge.game.zone.ZoneType.Hand));
        return askDiscard(hand, new CardCollection(forgePick), numDiscard, numDiscard, null);
    }

    /** Ask Python which cards to discard; Forge's pick if it answers null or a wrong count. */
    private CardCollection askDiscard(CardCollection cands, CardCollection forgePick, int min, int max, SpellAbility sa) {
        List<Card> list = new ArrayList<>(cands);
        if (list.isEmpty() || forgePick == null) {
            return forgePick;
        }
        JsonObject extra = new JsonObject();
        JsonArray arr = new JsonArray();
        JsonArray suggested = new JsonArray();
        for (int i = 0; i < list.size(); i++) {
            JsonObject c = StateSnapshot.card(list.get(i));
            c.addProperty("index", i);
            arr.add(c);
            if (forgePick.contains(list.get(i))) {
                suggested.add(i); // Forge's AI would discard this one
            }
        }
        extra.add("candidates", arr);
        extra.add("suggested", suggested);
        extra.addProperty("min", min);
        extra.addProperty("max", max);
        if (sa != null && sa.getHostCard() != null) {
            extra.add("spell", StateSnapshot.card(sa.getHostCard()));
        }
        JsonElement choice = ask("choose_discard", extra).get("choice");
        if (isNull(choice) || !choice.isJsonArray()) {
            return forgePick;
        }
        CardCollection out = new CardCollection();
        for (JsonElement idx : choice.getAsJsonArray()) {
            int i = idx.getAsInt();
            if (i >= 0 && i < list.size() && !out.contains(list.get(i))) {
                out.add(list.get(i));
            }
        }
        return out.size() >= min && out.size() <= max ? out : forgePick;
    }

    @Override
    public org.apache.commons.lang3.tuple.ImmutablePair<CardCollection, CardCollection> arrangeForSurveil(CardCollection topN) {
        org.apache.commons.lang3.tuple.ImmutablePair<CardCollection, CardCollection> result = super.arrangeForSurveil(topN);
        logDetail("surveil", result.getLeft(), result.getRight(), "the graveyard");
        return result;
    }

    private void logDetail(String what, CardCollection top, CardCollection away, String awayName) {
        List<String> parts = new ArrayList<>();
        if (top != null && !top.isEmpty()) {
            parts.add(names(top) + " on top");
        }
        if (away != null && !away.isEmpty()) {
            parts.add(names(away) + " to " + awayName);
        }
        if (parts.isEmpty()) {
            return;
        }
        getGame().getGameLog().add(forge.game.GameLogEntryType.INFORMATION,
                "Detail: " + getPlayer().getName() + " " + what + ": " + String.join(", ", parts));
    }

    /** "[Island] and [Shock]": brackets show where each card name starts and ends. */
    private static String names(CardCollection cards) {
        List<String> out = new ArrayList<>();
        for (Card c : cards) {
            out.add("[" + c.getName() + "]");
        }
        return String.join(" and ", out);
    }

    // ------------------------------------------------------------------
    // 2b. Optional extra costs on a spell (casualty, offspring, ...)
    // ------------------------------------------------------------------

    /**
     * "As you cast this, you may pay an extra cost": casualty (sacrifice a
     * creature to copy the spell), offspring, conspire... Forge's AI pays
     * whenever it can, even if that means sacrificing its best creature.
     * Python gets to say no, or pay fewer times. It can't pay more than Forge
     * found payable. For sacrifice costs Python sees the creatures that could
     * be sacrificed (Forge picks its least valuable one when paying).
     */
    // Which spell's extra costs we're being asked about, which keywords of it
    // we've already seen, and for each sacrifice cost we agreed to pay, the
    // creatures that could pay it. See enoughCreaturesFor.
    private SpellAbility keywordCostSpell = null;
    private final java.util.Set<String> keywordCostsSeen = new java.util.HashSet<>();
    private final java.util.List<java.util.List<Card>> promisedSacrifices = new java.util.ArrayList<>();

    /**
     * Two casualties are fine (Flawless Forgery's own Casualty 3 plus Casualty 2
     * from Anhelo), but each needs its own creature. Forge's AI checks each
     * casualty on its own, so with a single big creature it said yes to both.
     * We only agree to another sacrifice cost when every sacrifice we've
     * agreed to for this cast can get a different creature.
     *
     * Forge asks about every keyword of the spell in a row, so seeing a new
     * spell, or the same keyword again, means a new cast.
     */
    private boolean enoughCreaturesFor(SpellAbility sa, forge.game.cost.Cost cost,
            forge.game.keyword.KeywordInterface keyword) {
        String key = keyword.getOriginal();
        if (sa != keywordCostSpell || keywordCostsSeen.contains(key)) {
            keywordCostSpell = sa;
            keywordCostsSeen.clear();
            promisedSacrifices.clear();
        }
        keywordCostsSeen.add(key);
        java.util.List<Card> candidates = sacrificeCandidates(sa, cost);
        if (candidates.isEmpty()) {
            return true; // no sacrifice in this cost
        }
        java.util.List<java.util.List<Card>> all = new java.util.ArrayList<>(promisedSacrifices);
        all.add(candidates);
        return distinctPicks(all, 0, new java.util.HashSet<>());
    }

    /** Can each list get its own card, no card used twice? (Tiny lists: just try.) */
    private static boolean distinctPicks(java.util.List<java.util.List<Card>> lists, int i, java.util.Set<Card> used) {
        if (i == lists.size()) {
            return true;
        }
        for (Card c : lists.get(i)) {
            if (used.add(c)) {
                if (distinctPicks(lists, i + 1, used)) {
                    return true;
                }
                used.remove(c);
            }
        }
        return false;
    }

    /** The creatures (or other permanents) that could pay this cost's sacrifice. */
    private java.util.List<Card> sacrificeCandidates(SpellAbility sa, forge.game.cost.Cost cost) {
        java.util.List<Card> result = new java.util.ArrayList<>();
        for (forge.game.cost.CostPart part : cost.getCostParts()) {
            if (part instanceof forge.game.cost.CostSacrifice sac) {
                result.addAll(forge.game.card.CardLists.getValidCards(getPlayer().getCardsIn(ZoneType.Battlefield),
                        sac.getType().split(";"), getPlayer(), sa.getHostCard(), sa));
            }
        }
        return result;
    }

    @Override
    public int chooseNumberForKeywordCost(SpellAbility sa, forge.game.cost.Cost cost,
            forge.game.keyword.KeywordInterface keyword, String prompt, int max) {
        if (!enoughCreaturesFor(sa, cost, keyword)) {
            return 0; // every creature that could pay is already promised to another casualty
        }
        int payable = chooseNumberForKeywordCostPython(sa, cost, keyword, prompt, max);
        java.util.List<Card> candidates = sacrificeCandidates(sa, cost);
        if (payable > 0 && !candidates.isEmpty()) {
            promisedSacrifices.add(candidates);
        }
        return payable;
    }

    private int chooseNumberForKeywordCostPython(SpellAbility sa, forge.game.cost.Cost cost,
            forge.game.keyword.KeywordInterface keyword, String prompt, int max) {
        int payable = super.chooseNumberForKeywordCost(sa, cost, keyword, prompt, max);
        if (payable < 1) {
            return payable; // nothing Python could choose
        }
        JsonObject extra = new JsonObject();
        extra.addProperty("keyword", keyword.getOriginal()); // e.g. "Casualty:2"
        extra.addProperty("cost", cost.toSimpleString());
        extra.addProperty("max", payable);
        extra.add("spell", StateSnapshot.card(sa.getHostCard()));
        JsonArray sacrifice = new JsonArray();
        for (Card c : sacrificeCandidates(sa, cost)) {
            sacrifice.add(StateSnapshot.card(c));
        }
        extra.add("sacrifice_candidates", sacrifice);
        JsonElement choice = ask("keyword_cost", extra).get("choice");
        if (isNull(choice)) {
            return payable;
        }
        return Math.max(0, Math.min(choice.getAsInt(), payable));
    }

    // ------------------------------------------------------------------
    // 4. Picking cards for yourself (land searches, "look at the top N")
    // ------------------------------------------------------------------

    /**
     * Searching your library for lands, with ANY card that does it (Evolving
     * Wilds, Terramorphic Expanse, Myriad Landscape, ...). Forge's AI only
     * fixes colors when it has no land in hand and can't cast anything, so a
     * three-color deck could fetch Island after Island. Cards that fetch
     * several lands ask once per land. Other library searches (tutors for
     * any card) still go to Forge's AI.
     */
    @Override
    public Card chooseSingleCardForZoneChange(ZoneType destination, List<ZoneType> origin, SpellAbility sa,
            CardCollection fetchList, DelayedReveal delayedReveal, String selectPrompt, boolean isOptional,
            Player decider) {
        Card suggestion = super.chooseSingleCardForZoneChange(destination, origin, sa, fetchList,
                delayedReveal, selectPrompt, isOptional, decider);
        boolean landSearch = origin != null && origin.contains(ZoneType.Library) && !fetchList.isEmpty()
                && fetchList.stream().allMatch(Card::isLand) && decider == getPlayer();
        if (!landSearch) {
            return suggestion;
        }
        return askPick(new ArrayList<>(fetchList), suggestion, sa, isOptional, "library_search");
    }

    /**
     * "Look at the top N cards, put some into your hand" (Drawn from Dreams,
     * Impulse, ...): every Dig effect that puts the cards you pick into your
     * hand or onto the battlefield. Python picks one card at a time.
     * Everything else that uses this question (sacrifice a creature, pick an
     * opponent's card, ...) still goes to Forge's AI.
     */
    @Override
    public <T extends GameEntity> T chooseSingleEntityForEffect(forge.util.collect.FCollectionView<T> optionList,
            DelayedReveal delayedReveal, SpellAbility sa, String title, boolean isOptional, Player targetedPlayer,
            Map<String, Object> params) {
        T suggestion = super.chooseSingleEntityForEffect(optionList, delayedReveal, sa, title, isOptional,
                targetedPlayer, params);
        if (!isDigForMe(sa, optionList)) {
            return suggestion;
        }
        List<Card> cards = new ArrayList<>();
        for (T e : optionList) {
            cards.add((Card) e);
        }
        Card picked = askPick(cards, (Card) suggestion, sa, isOptional, "look_at_top");
        @SuppressWarnings("unchecked")
        T result = (T) picked;
        return result;
    }

    private <T extends GameEntity> boolean isDigForMe(SpellAbility sa, Iterable<T> options) {
        if (sa == null || sa.getApi() != forge.game.ability.ApiType.Dig) {
            return false;
        }
        String dest = sa.hasParam("DestinationZone") ? sa.getParam("DestinationZone") : "Hand";
        if (!dest.equals("Hand") && !dest.equals("Battlefield")) {
            return false; // e.g. "put one on top of your library": not a pick for your hand
        }
        boolean any = false;
        for (T e : options) {
            if (!(e instanceof Card c) || c.getOwner() != getPlayer()) {
                return false;
            }
            any = true;
        }
        return any;
    }

    /** Ask Python to pick one of ``cards``. Falls back to Forge's suggestion. */
    private Card askPick(List<Card> cards, Card suggestion, SpellAbility sa, boolean isOptional, String how) {
        JsonArray candJson = new JsonArray();
        int suggested = -1;
        for (int i = 0; i < cards.size(); i++) {
            JsonObject cj = StateSnapshot.card(cards.get(i));
            cj.addProperty("index", i);
            candJson.add(cj);
            if (cards.get(i) == suggestion) {
                suggested = i;
            }
        }
        JsonObject extra = new JsonObject();
        extra.add("source", StateSnapshot.card(sa.getHostCard()));
        extra.addProperty("how", how);             // "library_search" or "look_at_top"
        extra.add("candidates", candJson);
        extra.addProperty("suggested", suggested); // what Forge's AI would pick (-1: nothing)
        extra.addProperty("optional", isOptional);
        JsonElement choice = ask("pick_card", extra).get("choice");
        if (isNull(choice)) {
            return suggestion;
        }
        int i = choice.getAsInt();
        if (i < 0) {
            return isOptional ? null : suggestion; // "take nothing" is only allowed when optional
        }
        if (i >= cards.size()) {
            System.err.println("[bridge] Ignoring illegal pick " + i);
            return suggestion;
        }
        return cards.get(i);
    }

    /**
     * Keeps track of how much of the game log Python has already seen, and
     * sends Python an "event" message whenever something new happened.
     *
     * Each event carries the new log lines and, for the browser viewer, a
     * spectator snapshot of the whole table. Identical snapshots are not
     * sent twice, which keeps saved games small.
     */
    public static final class LogCursor {
        private int sent = 0;
        private String lastState = "";
        /**
         * false when nobody watches (training and test games): then only the
         * plain log lines go to Python, which is all the bots read. Building a
         * snapshot of the whole table after every log line took about 4% of a
         * game's time.
         */
        private final boolean spectator;

        public LogCursor() {
            this(true);
        }

        public LogCursor(boolean spectator) {
            this.spectator = spectator;
        }

        /** Send new log lines (if any), plus the table state if it changed. */
        public synchronized void flush(Game game, BridgeConnection bridge) {
            flush(game, bridge, false);
        }

        /**
         * @param checkState also send an event when only the table changed
         *                   (no new log lines), e.g. at the start of a phase
         */
        public synchronized void flush(Game game, BridgeConnection bridge, boolean checkState) {
            int size = game.getGameLog().size();
            if (size < sent) {
                sent = size; // Forge undid something (AI rollback) and shortened the log
            }
            boolean newLines = size > sent;
            if (!spectator) {
                if (newLines) {
                    JsonObject event = new JsonObject();
                    event.addProperty("type", "event");
                    event.add("log", StateSnapshot.logLines(game, sent));
                    sent = size;
                    bridge.send(event);
                }
                return;
            }
            if (!newLines && !checkState) {
                return;
            }
            JsonObject state = StateSnapshot.spectator(game);
            String stateText = state.toString();
            boolean stateChanged = !stateText.equals(lastState);
            if (!newLines && !stateChanged) {
                return; // nothing new to tell
            }
            JsonObject event = new JsonObject();
            event.addProperty("type", "event");
            event.add("log", StateSnapshot.logLines(game, sent));       // plain text, as before
            event.add("entries", StateSnapshot.logEntries(game, sent)); // same lines with their category
            if (stateChanged) {
                event.add("state", state);
                lastState = stateText;
            }
            sent = size;
            bridge.send(event);
        }
    }
}
