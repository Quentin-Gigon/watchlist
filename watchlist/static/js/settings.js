// Import, export, Claude and everything else that is needed once.

import { get, post, upload } from "./api.js";
import { attempt, h, outside, toast } from "./dom.js";
import { day } from "./parts.js";

export default async function settings({ go }) {
  const [state, removed] = await Promise.all([get("state"), get("removed")]);
  const { counts } = state;
  const command =
    `claude mcp add --scope user --transport http watchlist ${location.origin}/mcp` +
    (state.password ? ' --header "Authorization: Bearer YOUR-PASSWORD"' : "");
  const parts = [`${counts.status.want_to_watch} to watch`, `${counts.status.watched} watched`];
  if (counts.status.watching) parts.splice(1, 0, `${counts.status.watching} in progress`);

  return {
    name: "Settings",
    content: h(
      "div",
      { class: "settings" },
      h("h1", {}, "Settings"),
      state.demo &&
        h(
          "p",
          { class: "note" },
          "This is the example list. It knows only a few titles, and nothing you change is kept.",
        ),
      h(
        "section",
        {},
        h("h2", {}, "Import"),
        h(
          "p",
          {},
          "Bring in a Letterboxd export, an IMDb export or a CSV file. You see what was found before anything is saved.",
        ),
        h(
          "p",
          { class: "actions" },
          h(
            "a",
            { class: "button quiet", href: "/import" },
            state.import ? "Carry on with the import" : "Import a file",
          ),
        ),
      ),
      h(
        "section",
        {},
        h("h2", {}, "Export"),
        h("p", {}, `${counts.total} titles: ${parts.join(", ")}.`),
        h(
          "ul",
          { class: "plain-list" },
          h(
            "li",
            {},
            h("a", { href: "/api/export/watched.csv", download: "" }, "Watched films"),
            h("span", { class: "soft" }, " for Letterboxd"),
          ),
          h(
            "li",
            {},
            h("a", { href: "/api/export/to-watch.csv", download: "" }, "Films to watch"),
            h("span", { class: "soft" }, " for Letterboxd"),
          ),
          h(
            "li",
            {},
            h("a", { href: "/api/export/backup.json", download: "" }, "Everything"),
            h("span", { class: "soft" }, " as a backup that can be restored"),
          ),
        ),
        h(
          "p",
          { class: "soft" },
          state.backup ? `The last daily copy is from ${day(state.backup)}. ` : "",
          "Watchlist also keeps a copy of every day for two weeks, in the backups folder next to your list.",
        ),
        restore(go),
      ),
      h(
        "section",
        {},
        h("h2", {}, "Claude"),
        h(
          "p",
          {},
          "Claude can suggest something for tonight from this list, and add or rate titles for you. For Claude Code, run this once:",
        ),
        h("p", { class: "command" }, h("code", {}, command)),
        h("p", { class: "actions" }, copy(command)),
        h("p", { class: "soft" }, "For Claude Desktop, see ", outside(state.repository + "#claude", "the guide"), "."),
      ),
      removed.titles.length > 0 && bringBack(removed, go),
      h(
        "section",
        {},
        h("h2", {}, "Where the details come from"),
        h(
          "p",
          {},
          "Films from ",
          outside("https://www.wikidata.org/", "Wikidata"),
          " (",
          outside("https://creativecommons.org/publicdomain/zero/1.0/", "CC0"),
          "), their descriptions from ",
          outside("https://en.wikipedia.org/", "Wikipedia"),
          " (",
          outside("https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0"),
          "), series from ",
          outside("https://www.tvmaze.com/", "TVmaze"),
          " (",
          outside("https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0"),
          "). Every title links to its own sources.",
        ),
      ),
      h(
        "section",
        { class: "tmdb-attribution" },
        h("h2", {}, "TMDB attribution"),
        h(
          "a",
          { href: "https://www.themoviedb.org/", target: "_blank", rel: "noopener noreferrer" },
          h("img", {
            class: "tmdb-logo",
            src: new URL("../tmdb-logo.svg", import.meta.url).href,
            alt: "TMDB",
          }),
        ),
        h("p", {}, "This product uses the TMDB API but is not endorsed or certified by TMDB."),
      ),
      h(
        "p",
        { class: "soft" },
        outside(state.repository, "Watchlist"),
        ` ${state.version}. Your list stays on the computer it runs on.`,
      ),
      state.password &&
        h(
          "p",
          { class: "actions" },
          h(
            "button",
            {
              type: "button",
              class: "quiet",
              onclick: () =>
                attempt(null, async () => {
                  await post("logout");
                  location.reload();
                }),
            },
            "Sign out",
          ),
        ),
    ),
  };
}

function copy(text) {
  const button = h("button", { type: "button", class: "quiet" }, "Copy");
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copied";
    } catch {
      toast("Copying is not allowed here. Select the text instead.");
    }
    setTimeout(() => (button.textContent = "Copy"), 2000);
  });
  return button;
}

function restore(go) {
  const file = h("input", { type: "file", id: "restore", class: "unseen", accept: ".json,application/json" });
  const sure = h("dialog", { "aria-labelledby": "restore-title" });
  file.addEventListener("change", () => {
    const [chosen] = file.files;
    if (!chosen) return;
    sure.replaceChildren(
      h("h2", { id: "restore-title" }, "Replace your list?"),
      h(
        "p",
        {},
        `Everything on the list now is replaced by ${chosen.name}. A copy of the current list is kept in the backups folder first.`,
      ),
      h(
        "p",
        { class: "actions" },
        h(
          "button",
          {
            type: "button",
            onclick: (event) =>
              attempt(event.currentTarget, async () => {
                await upload("restore", new File([chosen], chosen.name, { type: "application/json" }));
                sure.close();
                go("/list");
                toast("Backup restored.");
              }),
          },
          "Replace",
        ),
        h("button", { type: "button", class: "quiet", autofocus: true, onclick: () => sure.close() }, "Keep my list"),
      ),
    );
    file.value = "";
    sure.showModal();
  });
  return h(
    "p",
    { class: "actions" },
    h("label", { class: "button quiet", for: "restore" }, "Restore a backup"),
    file,
    sure,
  );
}

function bringBack({ titles, days }, go) {
  return h(
    "section",
    {},
    h("h2", {}, "Removed"),
    h("p", { class: "soft" }, `Kept for ${days} days.`),
    h(
      "ul",
      { class: "rows" },
      titles.map((entry) =>
        h(
          "li",
          {},
          h("span", {}, h("strong", {}, entry.title), h("span", { class: "soft" }, entry.year || "")),
          h(
            "button",
            {
              type: "button",
              class: "quiet",
              "aria-label": `Bring back ${entry.title}`,
              onclick: (event) =>
                attempt(event.currentTarget, async () => {
                  await post(`removed/${entry.id}`);
                  go(`/title/${entry.id}`);
                }),
            },
            "Bring back",
          ),
        ),
      ),
    ),
  );
}
