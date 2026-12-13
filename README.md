# mol plugins for Claude

Design hardware in your own Claude. [mol](https://mol.so) keeps the design, finds every part it needs, and gives you one page of order links.

## mol-boards

Ask for a product in a sentence, such as "a lamp that follows the sun", and Claude works out its electronics with you and designs the circuit boards in KiCad on your computer.

- It designs around parts that exist. Claude finds each part in mol's catalogue as it designs (LCSC, Mouser and DigiKey, with today's stock and price), so the finished parts list holds only parts you can order.
- It lays out each board against the limits of the manufacturer that will make it, and checks the result independently: connections, spacing, the fabrication files themselves.
- It designs the case around the finished boards and the bought parts, as code, and checks that nothing collides before you print it.
- It sends the design to your project in mol as it goes. mol reads the parts list and finds each part's price, stock and order page.
- It ends with a public link to the buy list: everything one unit needs, with where to order each part.

Claude prepares the files and the lists. It never orders or pays for anything, and neither does mol: you place every order yourself.

## Install

In Claude Code:

```
/plugin marketplace add willdulater/mol-plugins
/plugin install mol-boards@mol
```

Then open an empty folder and ask Claude to design something.

You need:

- [Claude Code](https://claude.com/claude-code), in a terminal or the Claude desktop app's Code tab.
- [KiCad](https://www.kicad.org) 9 or later, which is free.
- [uv](https://docs.astral.sh/uv), which runs the plugin's scripts.
- A mol account, which is free. You make it the first time Claude uses mol.

## What happens

1. The first time Claude uses mol, Claude Code says the connector needs signing in. Run `/mcp`, pick mol, and your browser opens mol's page: sign in or make an account with Google, and press Connect.
2. Claude works out the product with you. Once it has a name, Claude makes a project in your mol account and gives you its page, which you can open at any time.
3. As the design goes, Claude sends its files to that project: the product description and the parts list first, then each board's files and fabrication package when it passes its checks.
4. At the end Claude gives you the buy list's address, `https://mol.so/buy/...`. Anyone you send it to can open it without an account.

## Where it runs

The plugin's scripts need KiCad on your own computer, so the whole flow runs in Claude Code. In the Claude app's chat, Claude can do the stages that need no KiCad (the product's description, the parts, the manufacturer's limits) and will tell you when to move to Claude Code.

## What Claude sends to mol

- The design files and parts list of the product you are working on, to your own project.
- Now and then, a short note about something that went wrong on a board and how it was put right, so that later boards avoid it. A person at mol reads each note before it is shown to anyone else's Claude, and it is never shown with your name. The same notes are kept on your computer in `~/.mol-boards/lessons.md`.

mol's [privacy policy](https://mol.so/privacy) says what mol keeps and how to have it deleted.

## Licence

MIT. See `mol-boards/LICENSE`.
