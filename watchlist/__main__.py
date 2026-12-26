"""Starts Watchlist, both as `python3 -m watchlist` and as `python3 /path/to/watchlist/watchlist`."""

import sys

if sys.version_info < (3, 9):
    sys.exit("Watchlist needs Python 3.9 or newer. This is Python {}.{}.".format(*sys.version_info[:2]))

if not __package__:
    # Started by its folder, as MCP clients do. Python then looks for modules inside the package
    # instead of next to it, so put that right.
    import os

    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from watchlist.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
