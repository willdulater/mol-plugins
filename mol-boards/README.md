# mol-boards

Design the electronics of a product in your own Claude, and have [mol](https://mol.so) find every part it needs.

Ask for a product in a sentence, such as "a lamp that follows the sun". Claude works out its electronics with you, picks every part from mol's catalogue of parts in stock, and designs each circuit board in KiCad on your computer against the limits of the manufacturer that will make it. It checks the boards independently before writing the fabrication files, models the case around them and checks that nothing collides, keeps the design in your mol account as it goes, and finishes with a public buy list: everything one unit needs, with where to order each part.

Claude prepares the files and the lists. Neither it nor mol orders or pays for anything.

## Install

In Claude Code:

```
/plugin install mol-boards --marketplace willdulater/mol-plugins
```

## Needs

- Claude Code, in a terminal or the Claude desktop app's Code tab, for the stages that draw and check boards.
- [KiCad](https://www.kicad.org) 9 or later and [uv](https://docs.astral.sh/uv) on your computer.
- A free mol account, which you make the first time Claude uses mol.

## What it contains

- `skills/design-board/`: the stages of a design, the method behind them, and the scripts that check a board.
- `.mcp.json`: mol's connector at `https://api.mol.so/connector/mcp`. It signs you in to mol with OAuth, finds parts in stock, reads manufacturers' limits, and sends the design's files and parts list to your own mol project. mol's [privacy policy](https://mol.so/privacy) says what mol keeps.

## Licence

MIT. See `LICENSE`.
