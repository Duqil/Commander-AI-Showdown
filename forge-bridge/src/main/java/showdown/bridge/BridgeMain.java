package showdown.bridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import forge.GuiDesktop;
import forge.ai.AiCache;
import forge.deck.Deck;
import forge.deck.io.DeckSerializer;
import forge.game.Game;
import forge.game.GameEndReason;
import forge.game.GameOutcome;
import forge.game.GameRules;
import forge.game.GameType;
import forge.game.Match;
import forge.game.player.Player;
import forge.game.player.RegisteredPlayer;
import forge.gui.GuiBase;
import forge.model.FModel;
import forge.player.GamePlayerUtil;
import forge.util.MyRandom;

import java.io.File;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.List;
import java.util.Random;

/**
 * Starts one Commander game in Forge, with no window, and connects to Python.
 *
 * Usage (Python normally runs this for you, see showdown/bridge/forge_process.py):
 *
 *   java ... showdown.bridge.BridgeMain --port 5555 [--seed 42]
 *        --seat path/to/zidane.dck=python
 *        --seat path/to/kuja.dck=forge
 *        ... (2 to 4 seats)
 *
 * "=python" seats ask Python for their decisions; "=forge" seats use Forge's
 * built-in AI, which is handy as an opponent and as a yardstick.
 *
 * After a game, Forge waits for Python to say what's next. Loading Forge's
 * rules takes seconds, so "Run many games" reuses one Forge for many games:
 *   {"type": "next_game", "seed": 43, "spectator": false, "seats": [{"deck": "...", "python": true}, ...]}
 *   ("spectator": false, or --no-spectator for the first game: nobody watches, send only log lines)
 *   {"type": "quit"}  (or Python closing the connection) ends the program.
 *
 * The working directory must be Forge's "forge-gui" folder, because Forge
 * loads its card scripts from the "res" folder there.
 */
public final class BridgeMain {
    private BridgeMain() { }

    /** lookAhead: run the "what happens if" look-ahead for this seat (off for Boys that never learned it). */
    private record Seat(String deckPath, boolean python, boolean lookAhead) { }

    public static void main(String[] args) throws Exception {
        // Never open a window: we run as a background process.
        System.setProperty("java.awt.headless", "true");

        int port = -1;
        Long seed = null;
        boolean spectator = true;
        List<Seat> seats = new ArrayList<>();
        for (int i = 0; i < args.length; i++) {
            switch (args[i]) {
                case "--port" -> port = Integer.parseInt(args[++i]);
                case "--seed" -> seed = Long.parseLong(args[++i]);
                // Nobody watches (training, tests): skip the viewer's table snapshots.
                case "--no-spectator" -> spectator = false;
                case "--seat" -> {
                    String[] parts = args[++i].split("=", 2);
                    // "python" = a Python bot with look-ahead, "python-nolook" = without it, else Forge's AI
                    String controller = parts.length > 1 ? parts[1].toLowerCase() : "forge";
                    seats.add(new Seat(parts[0], controller.startsWith("python"), !controller.equals("python-nolook")));
                }
                default -> throw new IllegalArgumentException("Unknown argument: " + args[i]);
            }
        }
        if (port < 0 || seats.size() < 2 || seats.size() > 4) {
            System.err.println("Need --port and 2 to 4 --seat arguments");
            System.exit(2);
        }

        try (BridgeConnection bridge = new BridgeConnection("127.0.0.1", port)) {
            // Forge needs a "GUI interface" even when nothing is shown; the desktop
            // one works fine headless. Then load cards, editions, AI profiles, ...
            // This is the slow part, and it happens only once per Forge.
            GuiBase.setInterface(new GuiDesktop());
            LoadingProgress.send(bridge, LoadingProgress.FROM, "Loading card rules");
            // Forge reports its loading steps to this progress bar, which passes
            // them on to Python (the viewer shows them as a percentage).
            FModel.initialize(new LoadingProgress(bridge), null);
            // Forge's own crash handler tries to open a bug-report window, which
            // can't work without a screen, so a crash used to vanish without a
            // trace. Print it to the log instead.
            Thread.setDefaultUncaughtExceptionHandler((thread, e) -> {
                System.err.println("Uncaught error in thread " + thread.getName() + ":");
                e.printStackTrace();
            });
            while (true) {
                boolean healthy = runGame(bridge, seats, seed, spectator);
                if (!healthy) {
                    break; // out of memory: quit, so Python starts a fresh Forge
                }
                JsonObject next = bridge.receive();
                if (next == null || !"next_game".equals(next.get("type").getAsString())) {
                    break;
                }
                seats = new ArrayList<>();
                for (JsonElement e : next.getAsJsonArray("seats")) {
                    JsonObject sj = e.getAsJsonObject();
                    boolean lookAhead = !sj.has("look_ahead") || sj.get("look_ahead").getAsBoolean();
                    seats.add(new Seat(sj.get("deck").getAsString(), sj.get("python").getAsBoolean(), lookAhead));
                }
                spectator = !next.has("spectator") || next.get("spectator").getAsBoolean();
                JsonElement nextSeed = next.get("seed");
                seed = nextSeed == null || nextSeed.isJsonNull() ? null : nextSeed.getAsLong();
            }
            System.exit(0);
        }
    }

    private static boolean runGame(BridgeConnection bridge, List<Seat> seats, Long seed, boolean spectator) {
        if (seed != null) {
            MyRandom.setRandom(new Random(seed));
        }

        GameRules rules = new GameRules(GameType.Commander);
        rules.setAppliedVariants(EnumSet.of(GameType.Commander));

        PythonPlayerController.LogCursor log = new PythonPlayerController.LogCursor(spectator);
        List<RegisteredPlayer> players = new ArrayList<>();
        JsonArray seatInfo = new JsonArray();
        for (int i = 0; i < seats.size(); i++) {
            Seat seat = seats.get(i);
            // 80% -> 92% while reading the decks (Forge looks up each card's rules now).
            LoadingProgress.send(bridge, LoadingProgress.TO + 3 * i,
                    "Reading deck " + (i + 1) + " of " + seats.size() + ": " + new File(seat.deckPath()).getName());
            Deck deck = DeckSerializer.fromFile(new File(seat.deckPath()));
            if (deck == null) {
                throw new IllegalArgumentException("Could not read deck " + seat.deckPath());
            }
            // Player names must be unique; the deck name makes logs readable.
            String name = (i + 1) + "-" + deck.getName();
            RegisteredPlayer rp = RegisteredPlayer.forCommander(deck);
            if (seat.python()) {
                rp.setPlayer(new PythonLobbyPlayer(name, bridge, log, seat.lookAhead()));
            } else {
                rp.setPlayer(GamePlayerUtil.createAiPlayer(name, i));
            }
            players.add(rp);

            JsonObject sj = new JsonObject();
            sj.addProperty("seat", i);
            sj.addProperty("name", name);
            sj.addProperty("deck", deck.getName());
            sj.addProperty("controller", seat.python() ? "python" : "forge");
            seatInfo.add(sj);
        }

        JsonObject start = new JsonObject();
        start.addProperty("type", "game_start");
        start.add("seats", seatInfo);
        bridge.send(start);

        LoadingProgress.send(bridge, 94, "Shuffling and dealing opening hands");
        Match match = new Match(rules, players, "Commander AI Showdown");
        Game game = match.createGame();
        game.setNoGUIUser();
        game.subscribeToEvents(new SpectatorFeed(game, bridge, log)); // live feed for the viewer
        String error = null;
        boolean healthy = true;
        GameLimits.startGame();
        try {
            match.startGame(game); // runs the whole game on this thread
        } catch (GameLimits.Reached e) {
            // Too long (an endless loop, a board too big to play on): call it a draw.
            System.err.println("Game stopped as a draw: " + e.getMessage());
            if (!game.isGameOver()) {
                game.setGameOver(GameEndReason.Draw);
            }
        } catch (Throwable e) {
            // Not just RuntimeException: Forge's AI can also throw Errors (e.g.
            // StackOverflowError), and those used to end the whole program.
            System.err.println("Game crashed:");
            e.printStackTrace();
            error = e.toString();
            healthy = !(e instanceof OutOfMemoryError);
            if (!game.isGameOver()) {
                game.setGameOver(GameEndReason.Draw);
            }
        }

        log.flush(game, bridge);
        JsonObject over = new JsonObject();
        over.addProperty("type", "game_over");
        GameOutcome outcome = game.getOutcome();
        // A game stopped by GameLimits is a draw, whatever Forge's outcome says
        // (Forge would otherwise name a player who hasn't lost as the winner).
        boolean draw = outcome == null || outcome.isDraw() || GameLimits.reached() != null;
        over.addProperty("draw", draw);
        if (error != null) {
            over.addProperty("error", error); // Python counts this game as crashed, not as a draw
        }
        if (GameLimits.reached() != null) {
            over.addProperty("limit", GameLimits.reached()); // a draw because the game went on too long
        }
        over.addProperty("winner", draw ? null : outcome.getWinningLobbyPlayer().getName());
        over.addProperty("turns", outcome == null ? game.getPhaseHandler().getTurn() : outcome.getLastTurnNumber());
        JsonArray life = new JsonArray();
        for (Player p : game.getRegisteredPlayers()) {
            JsonObject pj = new JsonObject();
            pj.addProperty("name", p.getName());
            pj.addProperty("life", p.getLife());
            pj.addProperty("lost", p.hasLost());
            life.add(pj);
        }
        over.add("players", life);
        bridge.send(over);
        AiCache.clear(); // don't carry this game's cached AI answers into the next game
        return healthy;
    }
}
