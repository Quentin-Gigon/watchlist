# Watchlist

A small app for the films, series and documentaries you want to watch, are watching and have watched. It runs on your own computer and fits your phone. Claude can use it too: ask "what should I watch tonight, under two hours?" and the answer comes from your own list and ratings.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/list-dark.png">
  <img src="docs/list-light.png" alt="The list: a wall of title cards in plain colours, each with the title in large letters and the director in small ones.">
</picture>

- **Tonight.** Say how much time you have and what you feel like. You get three titles from your list, each with a reason that comes from your data, such as "You gave Spirited Away 10. Same director."
- **Your list.** Want to watch, watching, watched or dropped, with a rating from 1 to 10, a date, a note and a link. Tick off episodes and see which one is next.
- **Something new.** Films you have not listed yet, by directors you rate highly.
- **In and out.** Import from Letterboxd, IMDb or a CSV file, and export everything whenever you like.

There is no account, no key and nothing to install besides Python.

## Start

You need Python 3.9 or newer. On a Mac, typing `python3` in the Terminal offers to install it. On Windows, get it from [python.org](https://www.python.org/downloads/) and type `py` wherever it says `python3` below.

1. Get the code, or [download it as a ZIP file](https://github.com/Quentin-Gigon/watchlist/archive/refs/heads/main.zip) and unpack that:

   ```sh
   git clone https://github.com/Quentin-Gigon/watchlist.git
   ```

2. Start it. If you took the ZIP file, the folder is called `watchlist-main`:

   ```sh
   cd watchlist
   python3 -m watchlist
   ```

3. Open <http://localhost:8420>. Import your list, or start with an empty one.

To look around first, run `python3 -m watchlist --demo`. It shows an example list and throws it away at the end.

Watchlist runs until you close the window or press Ctrl+C. It can also [start by itself](docs/start-by-itself.md) with your computer.

## Import

Choose Settings, then Import a file. Watchlist looks up every title and shows you what it found, what it is unsure about and what it could not find. Nothing is saved before you have seen that. You can import the same file again later: nothing is added twice, and your ratings stay as they are.

- **Letterboxd:** Settings, Data, Export your data. Choose the ZIP file as it is. If your Mac has unpacked it already, right-click the folder and choose Compress.
- **IMDb:** open your ratings, your watchlist or a list, and choose Export. That gives you a CSV file.
- **Anything else:** a CSV file with a `Title` column. These help to find the right one: `imdbID`, `Year`, `Directors`, `Type` (film, series or documentary), `Status` (want to watch, watching, watched or dropped) and `Rating` (1 to 10).

To go back to Letterboxd, take the two files under Settings, Export: one for the films you watched and one for your watchlist there.

## Claude

Watchlist is also an [MCP](https://modelcontextprotocol.io) server. Claude can look through your list, suggest something for tonight, and add, rate or tick off titles when you say so.

**Claude Code**, while Watchlist is running:

```sh
claude mcp add --scope user --transport http watchlist http://localhost:8420/mcp
```

If you set a password, add `--header "Authorization: Bearer YOUR-PASSWORD"` at the end.

**Claude Desktop** starts Watchlist when it needs it, whether or not the app is running. Open Settings, Developer, Edit Config, add this to `claude_desktop_config.json` with the full path to your folder, and restart Claude:

```json
{
  "mcpServers": {
    "watchlist": {
      "command": "python3",
      "args": ["/full/path/to/watchlist/watchlist", "mcp"]
    }
  }
}
```

The path ends in `watchlist/watchlist`: the folder inside the one you downloaded. On Windows, write `"py"` as the command and double every backslash in the path: `"C:\\Users\\you\\watchlist\\watchlist"`.

Then ask, for example:

- What should I watch tonight, under two hours?
- I just finished Heat. 9 out of 10.
- Add the films of this list that I don't have yet.
- Which directors do I rate highest, and what have I missed by them?

Other programs that speak MCP work too, over HTTP at `/mcp` or with the command above.

## On your phone

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/phone-dark.png">
  <img src="docs/phone-light.png" alt="Three phone screens: suggestions for tonight, one title with its rating, and the page for rating what you have watched.">
</picture>

Your computer has to be on, with Watchlist running. By default only that computer can open it. There are two ways to let your phone in:

- **From anywhere, with [Tailscale](https://tailscale.com).** Install it on both. Then run `tailscale serve --bg 8420` on the computer, and start Watchlist with the name Tailscale shows you: `python3 -m watchlist --allow-host my-computer.my-network.ts.net`. Only your own devices can open that address.
- **At home, over your Wi-Fi.** Choose a password with `python3 -m watchlist password`, then start Watchlist with `python3 -m watchlist --host 0.0.0.0`. It shows the address for your phone. This connection is not encrypted, so use it only in a network you trust.

On the phone, choose Share, then Add to Home Screen. Watchlist then opens like any other app.

## Docker

```sh
echo "WATCHLIST_PASSWORD=at-least-10-characters" > .env
# Optional: WATCHLIST_TMDB_TOKEN=your-TMDB-Read-Access-Token
docker compose up -d
```

Open <http://localhost:8420> and sign in with that password. Your list is in the volume `data` and survives updates.

## Your data

Everything is in one folder outside the code. `--data` or `WATCHLIST_DATA` moves it somewhere else.

| System  | Folder                                    |
| ------- | ----------------------------------------- |
| macOS   | `~/Library/Application Support/Watchlist` |
| Linux   | `~/.local/share/watchlist`                |
| Windows | `%LOCALAPPDATA%\Watchlist`                |

**Backup.** Watchlist copies your list to `backups` in that folder every day and keeps the last 14 copies. Settings, Export, Everything gives you a file to keep somewhere else, and Restore a backup reads it again. In the Terminal, use `python3 -m watchlist backup my-list.db` and `python3 -m watchlist restore my-list.db`.

**Update.** Run `git pull` and start Watchlist again. Without git, download the ZIP file again and replace the folder. With Docker, run `git pull` and `docker compose up -d --build`. If the format of the list has changed, Watchlist makes a copy first and then converts it.

**Settings.** The command line comes first, then environment variables, then a file named `config.json` in the data folder.

| Option         | Variable                                          | In `config.json` | Default     |
| -------------- | ------------------------------------------------- | ---------------- | ----------- |
| `--port`       | `WATCHLIST_PORT`                                  | `port`           | `8420`      |
| `--host`       | `WATCHLIST_HOST`                                  | `host`           | `127.0.0.1` |
| `--allow-host` | `WATCHLIST_ALLOWED_HOSTS`, separated by commas    | `allowed_hosts`  | none        |
| `password`     | `WATCHLIST_PASSWORD` or `WATCHLIST_PASSWORD_FILE` | `password_hash`  | none        |
| TMDB access | `WATCHLIST_TMDB_TOKEN` | `tmdb_read_access_token` | off |

The TMDB Read Access Token is optional. Set `WATCHLIST_TMDB_TOKEN` in the environment, or put
`tmdb_read_access_token` in the private `config.json` in the data folder. The token is never needed
for the rest of Watchlist. With TMDB enabled, exact TMDB IDs already stored for a title are used;
otherwise its IMDb ID is resolved through TMDB. Watchlist does not guess TMDB matches from names.

## Privacy

Your list stays on your computer. Nobody counts visits or collects anything.

To find titles and their details, Watchlist asks Wikidata, Wikipedia, Wikimedia Commons and TVmaze. If you configure TMDB, it also asks TMDB for details using the title's saved TMDB ID or IMDb ID. Those services see your internet address, the identifiers or titles you look up, and the name, version and GitHub address of this program. Something new looks up the directors you rate highly. Your ratings, dates and notes themselves are never sent.

If you connect Claude, whatever Claude reads from your list becomes part of your conversation with it.

## Where the details come from

- **Films:** [Wikidata](https://www.wikidata.org/), [CC0](https://creativecommons.org/publicdomain/zero/1.0/).
- **Their descriptions:** [Wikipedia](https://en.wikipedia.org/), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- **Series, with their episodes and posters:** [TVmaze](https://www.tvmaze.com/), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- **Film posters:** [Wikimedia Commons](https://commons.wikimedia.org/), only where one is free to use. Its author and licence are on the page of the title. All other films get a card with their title on it.
- **Optional details and posters:** [TMDB](https://www.themoviedb.org/), when a private Read Access Token is configured. API responses are cached locally for at most 60 days and title details refresh on Watchlist's existing schedule. TMDB only fills fields its existing sources did not provide.

Every title links to its own sources. If something is wrong there, you can correct it for everyone.

In Settings, Watchlist shows the required TMDB logo and attribution notice when this integration is available. The bundled logo is the official TMDB logo from [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Tmdb.new.logo.svg), licensed [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).

## Licence

[MIT](LICENSE). The typeface is [Archivo](https://github.com/Omnibus-Type/Archivo), under the [SIL Open Font License](watchlist/static/fonts/OFL.txt). The details above keep their own licences.

To change something, see [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, see [SECURITY.md](SECURITY.md).
