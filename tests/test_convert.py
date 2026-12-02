"""Tests for the deck list reader (showdown/decks/convert.py). No Forge or internet needed."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from showdown.decks import convert


class DeckListTest(unittest.TestCase):
    def test_commander_section_holds_both_partners(self):
        text = ("Commander\n1 Alisaie Leveilleur (FIC) 9\n1 Alphinaud Leveilleur (FIC) 33\n\n"
                "Deck\n1 Opt (TDC) 158\n8 Island (EOE) 269\n")
        plain = "1 Zidane, Tantalus Thief (FIN) 405\n1 Opt (TDC) 158\n"
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "two.txt").write_text(text)
            (Path(d) / "one.txt").write_text(plain)
            cmdrs, main = convert.read_deck(Path(d) / "two.txt")
            self.assertEqual([c.name for c in cmdrs], ["Alisaie Leveilleur", "Alphinaud Leveilleur"])
            self.assertEqual([(c.count, c.name) for c in main], [(1, "Opt"), (8, "Island")])
            cmdrs, main = convert.read_deck(Path(d) / "one.txt")
            self.assertEqual([c.name for c in cmdrs], ["Zidane, Tantalus Thief"])
            self.assertEqual([c.name for c in main], ["Opt"])


if __name__ == "__main__":
    unittest.main()
