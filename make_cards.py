#!/usr/bin/env python3
"""Writes the cards into firmware/cards.h and console/cards.js.

The public card is in cards/. Cards without a licence live outside the repository,
in ../private-cards or in the folder that KEYWAY_CARDS names. They are optional, and
they only go into files that .gitignore lists.
"""
import base64
import json
import os
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
PRIVATE = pathlib.Path(os.environ.get("KEYWAY_CARDS", HERE.parent / "private-cards"))
ORDER = ["teamgroup-6000", "teamgroup-8000", "corsair-5600", "crucial-5600", "geil-8000", "gskill-6000"]


def put(path, text):
    with open(HERE / path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def page(cards):
    return "".join(f'{{file:"{n}",data:"{base64.b64encode(b).decode()}"}},\n' for n, b in cards)


def find(folder):
    """The cards of the show first, then any others by name."""
    cards = {p.stem: p.read_bytes() for p in sorted(folder.glob("*.spd"))}
    names = sorted(cards, key=lambda n: (ORDER.index(n) if n in ORDER else len(ORDER), n))
    return [(n, cards[n]) for n in names if len(cards[n]) == 1024]


public = find(HERE / "cards")
private = find(PRIVATE)[:6 - len(public)]  # the F-RAM keeps six places for them
rows = "".join(f"/* {n} */ {{{','.join(map(str, b))}}},\n" for n, b in public + private)
put("firmware/cards.h", "/* Made by make_cards.py. Never commit it: it can hold private cards. */\n"
    f"#define CARDS {len(public + private)}\nstatic const uint8_t cards[CARDS][1024] = {{\n{rows}}};\n")
box = json.dumps((HERE / "cards" / "teamgroup-6000.ofp.toml").read_text("utf-8"))
put("console/cards.js", "/* Made by make_cards.py: the public card, and the numbers on its box as an Open Fast Profile file.\n   The card's bytes: MIT, copyright Ubihazard, see LICENSES/MIT-ubihazard.txt. */\n"
    f"var KW_CARDS=[\n{page(public)}];\nvar KW_BOX={box};\n")
extra = HERE / "console" / "cards-private.js"
if private:
    put(extra, f"/* Made by make_cards.py. Never commit it. */\nKW_CARDS.push(\n{page(private)});\n")
else:
    extra.unlink(missing_ok=True)
print(f"{len(public)} public and {len(private)} private cards")
