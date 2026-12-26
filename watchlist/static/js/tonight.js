// The home page: what to watch now, from your own list.

import { get, post, query } from "./api.js";
import { attempt, fill, h, released, speak, toast } from "./dom.js";
import { empty, endsAt, episode, facts, pick, spoken } from "./parts.js";
import { tile } from "./tile.js";

const TIMES = [
  ["30", "30 minutes"],
  ["60", "an hour"],
  ["90", "an hour and a half"],
  ["120", "two hours"],
  ["150", "two and a half hours"],
  ["180", "three hours"],
  ["", "all evening"],
];
const KINDS = [
  ["", "anything"],
  ["film", "a film"],
  ["series", "a series"],
  ["documentary", "a documentary"],
];

/** The last answers stay on this device. */
const memory = {
  read() {
    try {
      return JSON.parse(localStorage.getItem("tonight")) || {};
    } catch {
      return {};
    }
  },
  write(wishes) {
    try {
      localStorage.setItem("tonight", JSON.stringify(wishes));
    } catch {
      // Private windows may refuse. Then the next visit starts afresh.
    }
  },
};

export default async function tonight() {
  const state = await get("state");
  if (!state.counts.total) return { name: "Tonight", content: welcome(state) };

  const wishes = { minutes: "120", kind: "", genre: "", ...memory.read() };
  const genres = [["", "any genre"], ...state.genres_to_watch.map(({ name }) => [name, name.toLowerCase()])];
  if (!genres.some(([key]) => key === wishes.genre)) wishes.genre = "";
  let shown = [];
  const picks = h("div", { class: "picks" });
  const more = h("p", { class: "actions" });
  const progress = h("section", { class: "progress" });

  async function look(exclude = []) {
    const found = await get(
      "tonight" +
        query({
          minutes: wishes.minutes,
          type: wishes.kind === "documentary" ? "" : wishes.kind,
          documentary: wishes.kind === "documentary" ? "1" : "",
          genre: wishes.genre,
          exclude: exclude.join(","),
        }),
    );
    if (!found.picks.length && exclude.length) return look();
    shown = exclude.concat(found.picks.map((entry) => entry.id));
    fill(
      picks,
      found.picks.map(suggestion),
      found.notes.map((note) => h("p", { class: "note" }, note)),
    );
    fill(
      more,
      found.remaining > 0
        ? h(
            "button",
            { type: "button", class: "quiet", onclick: (event) => attempt(event.currentTarget, () => look(shown)) },
            "Show others",
          )
        : exclude.length > 0 &&
            h(
              "button",
              { type: "button", class: "quiet", onclick: (event) => attempt(event.currentTarget, () => look()) },
              "Back to the first ones",
            ),
    );
    if (exclude.length) speak(found.picks.map((entry) => entry.title).join(", "));
    return found;
  }

  function change(name) {
    return (value) => {
      wishes[name] = value;
      memory.write(wishes);
      attempt(null, () => look());
    };
  }

  const first = await look();
  carryOn(progress, first.continuing);
  return {
    name: "Tonight",
    content: [
      h(
        "h1",
        { class: "ask" },
        "I have ",
        pick("Time", TIMES, wishes.minutes, change("minutes")),
        " for ",
        pick("Kind", KINDS, wishes.kind, change("kind")),
        ", ",
        pick("Genre", genres, wishes.genre, change("genre")),
        ".",
      ),
      picks,
      more,
      progress,
      somethingNew(),
    ],
  };
}

/** Keeps a number on one line with the word before it. */
const whole = (text) => text.replace(/ (?=\d)/g, "\u00a0");

function suggestion(entry) {
  const length = !entry.runtime
    ? "Length unknown"
    : entry.type === "series"
      ? `${entry.runtime} min an episode`
      : `${entry.runtime} min, ends at ${endsAt(entry.runtime)}`;
  return h(
    "a",
    { class: "suggestion", href: `/title/${entry.id}`, "data-id": entry.id },
    spoken(entry),
    tile(entry, "(min-width: 760px) 300px, 36vw"),
    h(
      "span",
      { class: "why" },
      entry.poster && h("strong", { "aria-hidden": "true" }, entry.title),
      h("span", {}, whole(entry.reason)),
      " ",
      h("span", { class: "soft" }, length),
    ),
  );
}

/** Series in progress, with the next episode and one button to tick it. */
function carryOn(section, entries) {
  const waiting = entries.filter((entry) => entry.progress?.next?.out);
  if (!waiting.length) return fill(section);
  const row = (entry) => {
    const { next } = entry.progress;
    const seen = h(
      "button",
      { type: "button", class: "quiet", "aria-label": `${entry.title}, ${episode(next)}: seen` },
      "Seen",
    );
    const line = h(
      "li",
      {},
      h(
        "a",
        { href: `/title/${entry.id}`, "data-id": entry.id },
        tile(entry, "56px"),
        h(
          "span",
          {},
          h("strong", {}, entry.title),
          h("span", { class: "soft" }, episode(next) + (next.name ? `, ${next.name}` : "")),
        ),
      ),
      seen,
    );
    const mark = (value) =>
      post(`titles/${entry.id}/episodes`, { season: next.season, episodes: [next.number], seen: value });
    seen.addEventListener("click", () =>
      attempt(seen, async () => {
        const after = await mark(true);
        await released();
        toast(`${entry.title}, ${episode(next).toLowerCase()}: seen.`, "Undo", () =>
          attempt(null, async () => {
            await mark(false);
            const again = row(entry);
            if (current.isConnected) current.replaceWith(again);
            else list.append(again);
          }),
        );
        const current = after.progress?.next?.out
          ? row(after)
          : h("li", { class: "soft" }, `${entry.title}: nothing left to watch for now.`);
        line.replaceWith(current);
      }),
    );
    return line;
  };
  const list = h("ul", {}, waiting.map(row));
  return fill(section, h("h2", {}, "Carry on"), list);
}

/** Films by directors with high ratings. Asked for, because it takes a few seconds. */
function somethingNew() {
  const place = h("div", {});
  let seen = [];
  const search = async (button) => {
    await attempt(button, async () => {
      const found = await get("new" + query({ exclude: seen.join(",") }));
      seen = seen.concat(found.suggestions.map((entry) => entry.ids.wikidata));
      fill(
        place,
        h("div", { class: "picks" }, found.suggestions.map(idea)),
        found.notes.map((note) => h("p", { class: "note" }, note)),
        h(
          "p",
          { class: "actions" },
          found.remaining > 0 &&
            h(
              "button",
              { type: "button", class: "quiet", onclick: (event) => search(event.currentTarget) },
              "Show others",
            ),
        ),
      );
      if (found.suggestions.length) speak(found.suggestions.map((entry) => entry.title).join(", "));
    });
  };
  const start = h("button", { type: "button", class: "quiet", onclick: () => search(start) }, "Look for films");
  fill(place, h("p", { class: "actions" }, start));
  return h(
    "section",
    { class: "new" },
    h("h2", {}, "Something new"),
    h("p", { class: "soft" }, "Films that are not on your list, by directors you rate highly."),
    place,
  );
}

function idea(entry) {
  const add = h("button", { type: "button", class: "quiet", "aria-label": `Add ${entry.title}` }, "Add");
  add.addEventListener("click", () =>
    attempt(add, async () => {
      const { title } = await post("titles", {
        ids: entry.ids,
        type: entry.type,
        title: entry.title,
        year: entry.year,
      });
      add.replaceWith(h("a", { href: `/title/${title.id}` }, "On your list"));
      speak(`${entry.title} is on your list.`);
    }),
  );
  return h(
    "div",
    { class: "suggestion" },
    h("h3", { class: "unseen" }, entry.title),
    tile(entry, "(min-width: 760px) 300px, 36vw"),
    h(
      "div",
      { class: "why" },
      h("span", {}, whole(entry.reason)),
      h("span", { class: "soft" }, facts(entry, false)),
      add,
    ),
  );
}

function welcome(state) {
  return [
    h("h1", { class: "ask" }, "Nothing on your list yet."),
    state.import && h("p", { class: "note" }, h("a", { href: "/import" }, "Carry on with your import")),
    empty(
      "Bring your films from Letterboxd or IMDb, or start with a title you want to see.",
      h("a", { class: "button", href: "/import" }, "Import a file"),
      h("a", { class: "button quiet", href: "/add" }, "Add a title"),
    ),
  ];
}
