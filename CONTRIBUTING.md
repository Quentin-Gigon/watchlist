# Contributing

Bug reports and small improvements are welcome. For anything larger, open an issue first, so that nobody works for nothing.

Watchlist should stay easy to start and easy to read. That gives a few rules:

- Python 3.9 or newer, standard library only. HTML, CSS and JavaScript as they are, without a build step. Nothing is loaded from other sites.
- It must run on macOS, Linux and Windows.
- No personal data in the repository: no lists, keys, addresses or home folders. `--demo` has an example list for screenshots.
- Never change a released migration in `watchlist/db.py`. Add a new one.
- Text in the app is short, plain English.

## Try a change

```sh
python3 -m watchlist --demo
python3 -m unittest
```

The tests take a few seconds and never use the network. `tests/pretend.py` plays the part of Wikidata, Wikipedia and TVmaze.

Python is formatted and checked with [Ruff](https://docs.astral.sh/ruff/): `ruff format` and `ruff check`. JavaScript is formatted with [Prettier](https://prettier.io): `prettier --print-width 120 watchlist/static/js`.

## Where things are

| Folder or file                                        | What it does                                   |
| ----------------------------------------------------- | ---------------------------------------------- |
| `watchlist/library.py`                                | The list: titles, statuses, ratings, episodes  |
| `watchlist/taste.py`                                  | Picks for tonight and what the owner likes     |
| `watchlist/sources/`                                  | Where the details come from                    |
| `watchlist/importers.py`, `matching.py`, `imports.py` | Reading files, finding the right title, saving |
| `watchlist/server.py`, `api.py`                       | The web server and its JSON addresses          |
| `watchlist/mcp.py`, `mcp_tools.py`                    | The MCP protocol and the tools                 |
| `watchlist/static/`                                   | The pages                                      |

To add another source of details, write a class with the methods of `Source` in `watchlist/sources/__init__.py`. Check first that its terms allow use together with AI applications.
