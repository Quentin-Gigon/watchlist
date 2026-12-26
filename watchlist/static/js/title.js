// One title: what it is, and what you did with it.

import { get, patch, post, remove } from "./api.js";
import { attempt, fill, h, outside, place, speak, toast } from "./dom.js";
import { STATUSES, day, episode, facts, keypad, people, pick, statusesFor, today } from "./parts.js";
import { tile } from "./tile.js";

const SITES = { wikidata: "Wikidata", wikipedia: "Wikipedia", tvmaze: "TVmaze", commons: "Wikimedia Commons" };

export default async function title({ params: [id], go }) {
  let entry = await get(`titles/${id}`);
  const page = h("article", { class: "title" });

  /** Sends a change, then shows what came back. */
  function change(button, run, words) {
    const back = place(page);
    return attempt(button, async () => {
      entry = await run();
      draw();
      back();
      if (words) speak(words);
      return true;
    });
  }
  const save = (button, changes, words) => change(button, () => patch(`titles/${id}`, changes), words);
  const send = (button, path, body) => change(button, () => post(`titles/${id}/${path}`, body));

  function draw() {
    // After a change, what was open stays open.
    const open = page.firstChild && [...page.querySelectorAll("details[open]")].map((node) => node.dataset.key);
    fill(
      page,
      h("div", { class: "side" }, tile(entry, "(min-width: 760px) 340px, 58vw")),
      h(
        "div",
        { class: "main" },
        heading(entry),
        status(entry, save),
        entry.type === "series" && episodes(entry, send),
        entry.status !== "want_to_watch" || entry.rating ? watched(entry, save) : null,
        about(entry),
        yours(entry, save),
        more(entry, save, send, async (button) => {
          const done = await attempt(button, () => remove(`titles/${id}`));
          if (!done) return;
          go("/list");
          toast(`${entry.title} is off your list.`, "Undo", () =>
            attempt(null, async () => {
              await post(`removed/${id}`);
              go(`/title/${id}`);
            }),
          );
        }),
      ),
    );
    if (open) for (const node of page.querySelectorAll("details")) node.open = open.includes(node.dataset.key);
  }

  draw();
  return { name: entry.title, content: page };
}

function heading(entry) {
  const makers = people(entry);
  return [
    // The card already says it in large letters. A photograph does not.
    h("h1", { class: entry.poster ? "" : "unseen" }, entry.title),
    h(
      "p",
      { class: "facts" },
      facts(entry, false),
      makers.length > 0 && [h("br"), entry.directors.length ? "Directed by " : "Created by ", makers.join(", ")],
      entry.original_title && [h("br"), "Original title: ", h("span", {}, entry.original_title)],
      (entry.genres.length || entry.countries.length) > 0 && [h("br"), entry.genres.concat(entry.countries).join(", ")],
    ),
  ];
}

function status(entry, save) {
  return h(
    "div",
    { class: entry.type === "series" ? "segments four" : "segments", role: "group", "aria-label": "Status" },
    statusesFor(entry.type).map((key) =>
      h(
        "button",
        {
          type: "button",
          "data-key": "status-" + key,
          "aria-pressed": String(key === entry.status),
          onclick: (event) => save(event.currentTarget, { status: key }, STATUSES[key]),
        },
        STATUSES[key],
      ),
    ),
  );
}

function watched(entry, save) {
  const date = h("input", {
    type: "date",
    id: "watched-on",
    "data-key": "watched-on",
    value: entry.watched_on || "",
    max: today(),
    onchange: () => save(null, { watched_on: date.value || null }),
  });
  return h(
    "section",
    {},
    h("h2", {}, "Your rating"),
    keypad(entry.rating, (number, button) =>
      save(
        button,
        { rating: number === entry.rating ? null : number },
        number === entry.rating ? "Rating removed" : `Rated ${number}`,
      ),
    ),
    (entry.status === "watched" || entry.watched_on) &&
      h("p", { class: "field" }, h("label", { for: "watched-on" }, "Watched on"), date),
  );
}

function episodes(entry, send) {
  const { next, seen, aired, total } = entry.progress || {};
  const all = entry.seasons || [];
  if (!total) return seasonsByHand(send);
  const last = all.filter(({ season }) => season > 0).length;
  const over = entry.status === "watched" || entry.status === "dropped";
  // A series can be watched without a single tick. Then there is nothing to count.
  const counted = seen > 0 || !over;
  const words = [
    counted ? `${seen} of ${aired} seen` : `${total} episodes`,
    counted && aired < total && `${total - aired} still to come`,
    entry.ended && "finished series",
  ];
  return h(
    "section",
    { class: "episodes" },
    h("h2", {}, "Episodes"),
    h("p", { class: "soft" }, words.filter(Boolean).join(", ")),
    next &&
      !over &&
      h(
        "div",
        { class: "next" },
        h(
          "p",
          {},
          h("strong", {}, episode(next)),
          next.name && [h("br"), next.name],
          !next.out && [
            h("br"),
            h("span", { class: "soft" }, next.aired_on ? `Out on ${day(next.aired_on)}` : "Not out yet"),
          ],
        ),
        next.out &&
          h(
            "button",
            {
              type: "button",
              "data-key": "next",
              onclick: (event) =>
                send(event.currentTarget, "episodes", { season: next.season, episodes: [next.number], seen: true }),
            },
            "Seen",
          ),
      ),
    all.map(({ season, episodes: list }) => {
      const done = list.filter((one) => one.seen).length;
      const key = "season-" + season;
      return h(
        "details",
        { "data-key": key, open: last === 1 },
        h(
          "summary",
          {},
          h("span", {}, season ? `Season ${season}` : "Specials"),
          h("span", { class: "soft" }, counted ? `${done} of ${list.length}` : `${list.length} episodes`),
        ),
        h(
          "p",
          { class: "actions" },
          h(
            "button",
            {
              type: "button",
              class: "quiet",
              "data-key": key + "-all",
              onclick: (event) => send(event.currentTarget, "episodes", { season, seen: done < list.length }),
            },
            done < list.length ? "Mark the season as seen" : "Mark the season as not seen",
          ),
        ),
        h(
          "ol",
          {},
          list.map((one) =>
            h(
              "li",
              {},
              h(
                "label",
                {},
                h("input", {
                  type: "checkbox",
                  checked: one.seen,
                  "data-key": `${key}-${one.number}`,
                  onchange: (event) =>
                    send(event.currentTarget, "episodes", {
                      season,
                      episodes: [one.number],
                      seen: event.currentTarget.checked,
                    }),
                }),
                h("span", { class: "number" }, String(one.number)),
                h(
                  "span",
                  {},
                  one.name || `Episode ${one.number}`,
                  one.aired_on && h("span", { class: "soft" }, day(one.aired_on)),
                ),
              ),
            ),
          ),
        ),
      );
    }),
  );
}

/** For series the database does not know: only the number of episodes is needed. */
function seasonsByHand(send) {
  const field = h("input", {
    type: "text",
    id: "sizes",
    placeholder: "8, 10, 10",
    autocomplete: "off",
  });
  return h(
    "section",
    {},
    h("h2", {}, "Episodes"),
    h(
      "form",
      {
        class: "inline",
        onsubmit: (event) => {
          event.preventDefault();
          send(event.submitter, "seasons", {
            sizes: field.value
              .split(/[^\d]+/)
              .filter(Boolean)
              .map(Number),
          });
        },
      },
      h("label", { for: "sizes" }, "To tick episodes, type how many each season has."),
      field,
      h("button", { class: "quiet" }, "Save"),
    ),
  );
}

function about(entry) {
  if (!entry.overview) return null;
  const source = entry.sources.find(({ field }) => field === "overview");
  const known = source && SITES[source.source];
  return h(
    "section",
    {},
    h("h2", {}, "About"),
    entry.overview.split("\n").map((part) => h("p", {}, part)),
    known &&
      h(
        "p",
        { class: "soft" },
        "From ",
        outside(source.url, source.label),
        source.licence && [", ", outside(source.licence_url, source.licence)],
        ".",
      ),
  );
}

function yours(entry, save) {
  const note = h(
    "textarea",
    { id: "note", "data-key": "note", rows: 2, onchange: () => save(null, { note: note.value }, "Note saved") },
    entry.note,
  );
  const link = h("input", {
    id: "link",
    "data-key": "link",
    type: "url",
    inputmode: "url",
    value: entry.link || "",
    placeholder: "https://",
    onchange: () => save(null, { link: link.value }, "Link saved"),
  });
  return [
    h("section", {}, h("h2", {}, h("label", { for: "note" }, "Your note")), note),
    h(
      "section",
      {},
      h("h2", {}, h("label", { for: "link" }, "Your link")),
      link,
      entry.link && h("p", { class: "field" }, outside(entry.link, "Open")),
    ),
  ];
}

function more(entry, save, send, takeOff) {
  const kinds =
    entry.type === "series"
      ? [
          ["0", "a series"],
          ["1", "a documentary series"],
        ]
      : [
          ["0", "a film"],
          ["1", "a documentary"],
        ];
  const poster = entry.poster && entry.sources.find(({ field }) => field === "poster");
  const lookedUp = Object.keys(entry.ids).length > 0;
  const field = h("input", {
    type: "text",
    id: "connect",
    placeholder: "https://www.imdb.com/title/…",
    autocomplete: "off",
    inputmode: "url",
  });
  const credits = [
    ...new Map(
      entry.sources
        .filter(({ field, source }) => field !== "poster" && SITES[source])
        .map((source) => [source.source, source]),
    ).values(),
  ];
  return h(
    "section",
    {},
    entry.elsewhere.length > 0 &&
      h(
        "p",
        {},
        "Also on ",
        entry.elsewhere.map(({ label, url }, index) => [index ? ", " : "", outside(url, label)]),
        ".",
      ),
    credits.length > 0 &&
      h(
        "p",
        { class: "soft" },
        "Details from ",
        credits.map(({ label, url, licence, licence_url }, index) => [
          index ? ", " : "",
          outside(url, label),
          licence && [" (", outside(licence_url, licence), ")"],
        ]),
        ".",
      ),
    poster?.credit && h("p", { class: "soft" }, "Picture: ", outside(poster.url, poster.credit), "."),
    h("p", { class: "soft" }, `On your list since ${day(entry.added_at)}.`),
    h(
      "details",
      { "data-key": "wrong" },
      h("summary", {}, h("span", {}, "Something wrong?")),
      h(
        "p",
        { class: "sentence" },
        "This is ",
        pick("Kind", kinds, entry.documentary ? "1" : "0", (value) => save(null, { documentary: value === "1" })),
        ".",
      ),
      lookedUp &&
        h(
          "p",
          { class: "actions" },
          h(
            "button",
            {
              type: "button",
              class: "quiet",
              "data-key": "again",
              onclick: async (event) => (await send(event.currentTarget, "refresh")) && toast("Looked up again."),
            },
            "Look up the details again",
          ),
        ),
      h(
        "form",
        {
          class: "inline",
          onsubmit: (event) => {
            event.preventDefault();
            send(event.submitter, "identify", { link: field.value });
          },
        },
        h(
          "label",
          { for: "connect" },
          lookedUp
            ? "Not the right one? Paste a link to the one you mean."
            : "Paste a link from IMDb, Letterboxd, TMDB, Wikidata or TVmaze to fill in the details.",
        ),
        field,
        h("button", { class: "quiet" }, "Use this"),
      ),
    ),
    h(
      "p",
      { class: "actions" },
      h(
        "button",
        { type: "button", class: "quiet", onclick: (event) => takeOff(event.currentTarget) },
        "Remove from the list",
      ),
    ),
  );
}
