// One title: what it is, and what you did with it.

import { get, patch, post, remove } from "./api.js";
import { attempt, fill, h, outside, place, released, speak, toast } from "./dom.js";
import { STATUSES, day, episode, facts, keypad, people, pick, statusesFor, today } from "./parts.js";
import { tile } from "./tile.js";

const SITES = { wikidata: "Wikidata", wikipedia: "Wikipedia", tvmaze: "TVmaze", commons: "Wikimedia Commons" };

export default async function title({ params: [id], go, onLeave }) {
  let entry = await get(`titles/${id}`);
  const side = h("div", { class: "side" });
  const main = h("div", { class: "main" });
  const page = h("article", { class: "title" }, side, main);
  let gone = false;
  let face;

  // Your own fields save themselves. They stay in the page while the rest is drawn again around them,
  // so nobody is interrupted while typing.
  let typing;
  const own = {
    note: h(
      "textarea",
      {
        id: "note",
        rows: 2,
        maxlength: 5000,
        onchange: () => keep("note", "Note saved"),
        oninput: () => {
          clearTimeout(typing);
          typing = setTimeout(() => keep("note"), 1000);
        },
      },
      entry.note,
    ),
    link: h("input", {
      id: "link",
      type: "url",
      inputmode: "url",
      value: entry.link,
      placeholder: "https://",
      onchange: () => keep("link", "Link saved"),
    }),
    watched_on: h("input", {
      id: "watched-on",
      type: "date",
      value: entry.watched_on || "",
      min: "1900-01-01",
      onchange: () => keep("watched_on", "Date saved"),
      onblur: () =>
        own.watched_on.validity.valid || toast("This date is not saved. It has to be complete, and not in the future."),
    }),
  };
  const numbers = h("div", {});
  const when = h("p", { class: "field" }, h("label", { for: "watched-on" }, "Watched on"), own.watched_on);
  const rating = h("section", {}, h("h2", {}, "Your rating"), numbers, when);
  const note = h("section", {}, h("h2", {}, h("label", { for: "note" }, "Your note")), own.note);
  const way = h("p", { class: "field" });
  const link = h("section", {}, h("h2", {}, h("label", { for: "link" }, "Your link")), own.link, way);

  /** Saves one of your own fields, unless the server has it like that already. */
  function keep(name, words) {
    const value = own[name].value.trim();
    if (name === "note") clearTimeout(typing);
    // While a year is being typed, the date goes through the years 2, 20 and 202.
    if (name === "watched_on" && !own[name].validity.valid) return;
    if (value !== (entry[name] || "")) save(null, { [name]: value }, words);
    else if (words) speak(words);
  }
  onLeave(() => gone || Object.keys(own).forEach((name) => keep(name)));

  /** What the server says now. Your own fields follow only if it is news, and not while you are in them. */
  function take(after) {
    for (const [name, field] of Object.entries(own)) {
      const news = (after[name] || "") !== (entry[name] || "");
      if (news && field !== document.activeElement) field.value = after[name] || "";
    }
    entry = after;
  }

  /** Sends a change, then shows what came back. */
  let sending;
  function change(button, run, words) {
    const before = place(page);
    const sent = attempt(button, async () => {
      take(await run());
      await released();
      const now = place(page);
      draw();
      now();
      before();
      if (words) speak(words);
      return true;
    });
    sending = Promise.all([sending, sent]);
    return sent;
  }
  const save = (button, changes, words) => change(button, () => patch(`titles/${id}`, changes), words);
  const send = (button, path, body) => change(button, () => post(`titles/${id}/${path}`, body));

  async function takeOff(button) {
    await sending; // a note that is on its way goes first
    if (!(await attempt(button, () => remove(`titles/${id}`)))) return;
    gone = true;
    go("/list");
    toast(`${entry.title} is off your list.`, "Undo", () =>
      attempt(null, async () => {
        await post(`removed/${id}`);
        go(`/title/${id}`);
      }),
    );
  }

  function draw() {
    // After a change, what was open stays open.
    const open = main.firstChild && [...main.querySelectorAll("details[open]")].map((node) => node.dataset.key);
    // A picture that is put in again flickers.
    const looks = [entry.poster, entry.title, entry.tint, people(entry)[0]].join("\n");
    if (looks !== face) fill(side, tile(entry, "(min-width: 760px) 340px, 58vw"));
    face = looks;
    fill(numbers, keys(entry, save));
    rating.hidden = entry.status === "want_to_watch" && !entry.rating;
    when.hidden = entry.status !== "watched" && !entry.watched_on;
    if (own.watched_on.max !== today()) own.watched_on.max = today();
    way.hidden = !entry.link;
    fill(way, entry.link && outside(entry.link, "Open"));
    fill(
      main,
      heading(entry),
      status(entry, save),
      entry.type === "series" && episodes(entry, send),
      rating,
      about(entry),
      note,
      link,
      more(entry, save, send, takeOff),
    );
    if (open) for (const node of main.querySelectorAll("details")) node.open = open.includes(node.dataset.key);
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

const keys = (entry, save) =>
  keypad(entry.rating, (number, button) =>
    save(
      button,
      { rating: number === entry.rating ? null : number },
      number === entry.rating ? "Rating removed" : `Rated ${number}`,
    ),
  );

function episodes(entry, send) {
  const { next, seen, aired, total } = entry.progress || {};
  const all = entry.seasons || [];
  if (!total) return h("section", {}, h("h2", {}, "Episodes"), seasonsByHand(send));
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
function seasonsByHand(send, seasons = []) {
  const field = h("input", {
    type: "text",
    id: "sizes",
    value: seasons.map(({ episodes }) => episodes.length).join(", "),
    placeholder: "8, 10, 10",
    autocomplete: "off",
  });
  return h(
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
    h(
      "label",
      { for: "sizes" },
      seasons.length ? "How many episodes each season has." : "To tick episodes, type how many each season has.",
    ),
    field,
    h("button", { class: "quiet" }, "Save"),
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
  const counted = entry.sources.some(({ field, source }) => field === "episodes" && source === "you");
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
      counted && seasonsByHand(send, entry.seasons),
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
