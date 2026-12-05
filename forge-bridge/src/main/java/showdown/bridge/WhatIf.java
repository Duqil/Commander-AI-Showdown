package showdown.bridge;

import forge.ai.simulation.GameSimulator;
import forge.ai.simulation.GameStateEvaluator;
import forge.ai.simulation.PossibleTargetSelector;
import forge.game.Game;
import forge.game.player.Player;
import forge.game.spellability.SpellAbility;

/**
 * Look-ahead: "what happens if I play this now, compared to passing?"
 *
 * Forge has a built-in simulator (the one its "simulated AI" uses). It copies
 * the whole game, spells on the stack included, plays a spell in the copy and
 * lets everything on the stack resolve. Then it scores the board for one
 * player: cards in hand, life, every creature and permanent (mine count plus,
 * opponents' count minus). If a combat is still coming this turn, the score
 * is taken after that combat too, so a Fog or a pump spell shows up.
 *
 * We do that twice: once passing (the stack just resolves) and once casting
 * the spell. The difference is the "what-if gain" Python gets for that play.
 * It knows nothing about card names: a Counterspell scores well when the spell
 * it stops would have put something big on the board, a removal spell when it
 * kills something that matters, a cantrip about zero.
 *
 * In the copies, every player is played by Forge's simple heuristics (no
 * Python, no deep search), so a what-if costs a game copy or two.
 */
final class WhatIf {

    private WhatIf() {
    }

    /** Board score if I pass and the stack resolves; null if the copy failed. */
    static Integer passScore(Game game, Player me) {
        try {
            GameSimulator sim = copy(game, me);
            Game copy = sim.getSimulatedGameState();
            Player myCopy = sim.getSimulatedAiPlayer();
            GameSimulator.resolveStack(copy, myCopy.getWeakestOpponent());
            return score(copy, myCopy);
        } catch (RuntimeException | StackOverflowError e) {
            return null;
        }
    }

    /**
     * Board score if I play {@code sa} now and the stack resolves; null if it
     * couldn't be simulated (e.g. a targeted spell with no targets picked yet).
     */
    static Integer playScore(Game game, Player me, SpellAbility sa) {
        try {
            GameSimulator sim = copy(game, me);
            if (!sim.applySpellAbility(sa, true)) {
                return null;
            }
            return score(sim.getSimulatedGameState(), sim.getSimulatedAiPlayer());
        } catch (RuntimeException | StackOverflowError e) {
            return null;
        }
    }

    /**
     * A copy of the game (stack included) where every player is played by
     * Forge's heuristics.
     *
     * Forge's copier can fail on commander damage: the damage is remembered
     * with the commander as it was when it hit (say Kuja, before it died and
     * went back to the command zone), and the copier can't find that old
     * version of the card ("Couldn't map Kuja"). Then we copy once more with
     * the commander damage set aside, and put it back right after. The copy
     * only misses who is close to 21 commander damage, which hardly changes
     * a look-ahead; the real game is left exactly as it was.
     */
    /**
     * True while this thread is copying a game for a look-ahead. Our seats are
     * {@link PythonLobbyPlayer}s, and Forge's copier keeps them (they extend
     * Forge's AI lobby player), so without this the copy's players would be
     * Python players too: the copy would ask Python for attacks and targets
     * (imaginary choices the Boy then learns from) and send the copy's game log
     * to the viewer. While copying, PythonLobbyPlayer makes plain Forge AI
     * players instead. Scoring a board copies the game too (Forge plays out a
     * coming combat in another copy), so {@link #score} sets it as well.
     */
    private static final ThreadLocal<Boolean> COPYING = ThreadLocal.withInitial(() -> false);

    static boolean copying() {
        return COPYING.get();
    }

    private static GameSimulator copy(Game game, Player me) {
        boolean was = COPYING.get();
        COPYING.set(true);
        try {
            return copyOnce(game, me);
        } finally {
            COPYING.set(was);
        }
    }

    private static GameSimulator copyOnce(Game game, Player me) {
        try {
            return GameSimulator.forRollout(game, me, true);
        } catch (RuntimeException e) {
            if (e.getMessage() == null || !e.getMessage().startsWith("Couldn't map")) {
                throw e;
            }
        }
        java.util.Map<Player, java.util.Map<forge.game.card.Card, Integer>> stash = new java.util.HashMap<>();
        for (Player p : game.getPlayers()) {
            java.util.Map<forge.game.card.Card, Integer> damage = new java.util.LinkedHashMap<>();
            java.util.Iterator<java.util.Map.Entry<forge.game.card.Card, Integer>> it = p.getCommanderDamage().iterator();
            while (it.hasNext()) {
                java.util.Map.Entry<forge.game.card.Card, Integer> en = it.next();
                damage.put(en.getKey(), en.getValue());
                it.remove();
            }
            stash.put(p, damage);
        }
        try {
            return GameSimulator.forRollout(game, me, true);
        } finally {
            for (java.util.Map.Entry<Player, java.util.Map<forge.game.card.Card, Integer>> en : stash.entrySet()) {
                for (java.util.Map.Entry<forge.game.card.Card, Integer> d : en.getValue().entrySet()) {
                    en.getKey().addCommanderDamage(d.getKey(), d.getValue());
                }
            }
        }
    }

    /** At most this many target choices are tried for one play. */
    private static final int MAX_TARGET_TRIES = 4;

    /**
     * Board score of the best way to play {@code sa} now. If Forge's AI
     * already picked targets (it does when it likes the play), just those.
     * If not (it didn't like it, so it didn't aim), try up to
     * MAX_TARGET_TRIES targets ourselves and keep the best: "what's the most
     * this card could do right now?". Targets are cleared again afterwards;
     * the real targets are picked later, by Python.
     */
    static Integer bestPlayScore(Game game, Player me, SpellAbility sa) {
        SpellAbility aiming = firstTargeting(sa);
        if (aiming == null || (!aiming.getTargets().isEmpty() && aiming.isTargetNumberValid())) {
            return playScore(game, me, sa);
        }
        Integer best = null;
        try {
            PossibleTargetSelector targets = new PossibleTargetSelector(sa, aiming, 0);
            for (int i = 0; i < MAX_TARGET_TRIES && targets.selectNextTargets(); i++) {
                Integer s = playScore(game, me, sa);
                if (s != null && (best == null || s > best)) {
                    best = s;
                }
            }
        } catch (RuntimeException e) {
            // some odd targeting: keep what we have
        } finally {
            aiming.resetTargets();
        }
        return best;
    }

    /** The first part of this play that picks targets, or null. */
    private static SpellAbility firstTargeting(SpellAbility sa) {
        for (SpellAbility a = sa; a != null; a = a.getSubAbility()) {
            if (a.usesTargeting()) {
                return a;
            }
        }
        return null;
    }

    private static Integer score(Game copy, Player myCopy) {
        boolean was = COPYING.get();
        COPYING.set(true); // the evaluator copies the game to play out a coming combat
        int value;
        try {
            value = new GameStateEvaluator().getScoreForGameState(copy, myCopy).value;
        } finally {
            COPYING.set(was);
        }
        if (value == Integer.MIN_VALUE) {
            return null; // Forge's "could not simulate"
        }
        // Winning or losing in the copy: Forge uses huge numbers; keep them
        // big but finite so a difference can't overflow.
        return Math.max(-100000, Math.min(100000, value));
    }
}
