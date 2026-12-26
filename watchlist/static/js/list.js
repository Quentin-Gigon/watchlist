// The list as a wall of cards. Everything is loaded once and filtered here, so it answers at once.

import { get } from "./api.js";
import { fill, h, place, released, speak } from "./dom.js";
import { STATUSES, empty, onWall, pick } from "./parts.js";

const FIRST = 60; // cards drawn at once; the rest follow in the next moments
const TABS = [
  ["want_to_watch", "To watch"],
  ["watching", "Watching"],
  ["watched", "Watched"],
  ["dropped", "Dropped"],
];
const KINDS = [
  ["", "Everything"],
  ["film", "Films"],
  ["series", "Series"],
  ["documentary", "Documentaries"],
];
const ORDERS = {
  added: ["Newest first", null],
  title: ["By title", (a, b) => byName(a).localeCompare(byName(b))],
  year: ["By year", (a, b) => (b.year || 0) - (a.year || 0)],
  length: ["Shortest first", (a, b) => (a.runtime || 9999) - (b.runtime || 9999)],
  rating: ["Best first", (a, b) => (b.rating || 0) - (a.rating || 0)],
  watched: ["Last watched", (a, b) => (b.watched_on || "").localeCompare(a.watched_on || "")],
};
const byName = (entry) => entry.title.replace(/^(the|a|an|le|la|les|l'|l’|der|die|das|il|el|los|las) ?/i, "");
const simple = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

// The last answer, so that coming back to the wall takes no time.
let known = null;

export default async function list({ query, replace, isBack, onLeave }) {
  const filters = {
    status: query.get("status") || "want_to_watch",
    kind: query.get("kind") || "",
    genre: query.get("genre") || "",
    sort: query.get("sort") || "added",
    text: query.get("text") || "",
  };
  if (!STATUSES[filters.status]) filters.status = "want_to_watch";
  if (!ORDERS[filters.sort]) filters.sort = "added";

  const wall = h("div", { class: "wall" });
  const controls = h("div", { class: "controls" });
  const tabs = h("div", { class: "tabs", role: "group", "aria-label": "Status" });
  const choices = h("div", { class: "choices" });
  const news = h("p", { class: "note", role: "status" });
  let drawing;
  let offered;

  const search = h("input", {
    type: "search",
    value: filters.text,
    placeholder: "Search your list",
    "aria-label": "Search your list by title, director or genre",
    autocomplete: "off",
    enterkeyhint: "search",
    oninput: () => set("text", search.value),
  });

  function set(name, value) {
    filters[name] = value;
    const address = new URLSearchParams();
    if (filters.status !== "want_to_watch") address.set("status", filters.status);
    for (const key of ["kind", "genre", "text"]) if (filters[key]) address.set(key, filters[key]);
    if (filters.sort !== "added") address.set("sort", filters.sort);
    replace("/list" + (address.size ? "?" + address : ""));
    const stay = place(controls);
    draw();
    stay();
  }

  function chosen() {
    const words = simple(filters.text).split(/\s+/).filter(Boolean);
    const found = known.titles.filter((entry) => {
      if (entry.status !== filters.status && !words.length) return false;
      if (filters.kind === "documentary" ? !entry.documentary : filters.kind && entry.type !== filters.kind)
        return false;
      if (filters.genre && !entry.genres.includes(filters.genre)) return false;
      if (!words.length) return true;
      const all = simple(
        [entry.title, entry.original_title, entry.year, ...entry.directors, ...entry.creators, ...entry.genres].join(
          " ",
        ),
      );
      return words.every((word) => all.includes(word));
    });
    const [, order] = ORDERS[filters.sort];
    return order ? found.sort(order) : found;
  }

  fill(controls, tabs, choices, search);

  function draw(least = FIRST) {
    controls.hidden = !known.titles.length;
    const counts = {};
    for (const entry of known.titles) counts[entry.status] = (counts[entry.status] || 0) + 1;
    fill(
      tabs,
      TABS.filter(([key]) => counts[key] || key === filters.status || key === "want_to_watch" || key === "watched").map(
        ([key, text]) =>
          h(
            "button",
            {
              type: "button",
              "data-key": "tab-" + key,
              "aria-pressed": String(key === filters.status && !filters.text),
              onclick: () => {
                search.value = filters.text = "";
                set("status", key);
              },
            },
            text,
            h("span", { class: "count" }, String(counts[key] || 0)),
          ),
      ),
    );
    const genres = [...new Set(known.titles.flatMap((entry) => entry.genres))].sort();
    if (filters.genre && !genres.includes(filters.genre)) genres.push(filters.genre);
    const options = JSON.stringify([genres, filters.kind, filters.genre, filters.sort]);
    // Menus stay as they are when nothing in them changed, because one that is open would close.
    if (options !== offered)
      fill(
        choices,
        pick("Kind", KINDS, filters.kind, (value) => set("kind", value)),
        pick("Genre", [["", "Any genre"], ...genres.map((name) => [name, name])], filters.genre, (value) =>
          set("genre", value),
        ),
        pick(
          "Order",
          Object.entries(ORDERS).map(([key, [text]]) => [key, text]),
          filters.sort,
          (value) => set("sort", value),
        ),
      );
    offered = options;

    const found = chosen();
    clearTimeout(drawing);
    if (!found.length) {
      const narrowed = filters.text || filters.kind || filters.genre;
      fill(
        wall,
        narrowed
          ? empty(
              "Nothing on your list fits that.",
              h("a", { class: "button quiet", href: "/list" }, "Show everything to watch"),
            )
          : filters.status === "want_to_watch"
            ? empty(
                "Nothing to watch yet.",
                h("a", { class: "button", href: "/add" }, "Add a title"),
                h("a", { class: "button quiet", href: "/import" }, "Import a file"),
              )
            : empty("Nothing here yet."),
      );
    } else {
      fill(wall, found.slice(0, least).map(onWall));
      let done = least;
      const next = () => {
        wall.append(...found.slice(done, done + FIRST).map(onWall));
        done += FIRST;
        if (done < found.length) drawing = setTimeout(next, 10);
      };
      if (done < found.length) drawing = setTimeout(next, 10);
    }
    if (filters.text) speak(found.length === 1 ? "1 title" : `${found.length} titles`);
  }

  async function load() {
    const titles = [];
    let total = 1;
    while (titles.length < total) {
      const page = await get(`titles?limit=500&offset=${titles.length}`);
      total = page.total;
      titles.push(...page.titles);
      if (!page.titles.length) break;
    }
    const mark = JSON.stringify(titles);
    const changed = !known || known.mark !== mark;
    if (changed) known = { titles, mark };
    return changed;
  }

  /** Shows what has changed since, but not under somebody's finger. */
  async function update() {
    if (!(await load())) return;
    await released();
    const stay = place(controls);
    draw(Infinity);
    stay();
  }

  // While details of freshly added titles are still on their way, look again now and then.
  let timer;
  async function watch() {
    const { pending, problem } = await get("state");
    news.hidden = !pending;
    if (!pending) return;
    news.textContent = `Looking up details for ${pending} ${pending === 1 ? "title" : "titles"}. ${problem}`.trim();
    timer = setTimeout(async () => {
      try {
        await update();
        await watch();
      } catch {
        // The next visit tries again.
      }
    }, 5000);
  }

  onLeave(() => {
    clearTimeout(timer);
    clearTimeout(drawing);
  });
  const kept = isBack && known;
  if (!kept) await load();
  draw(kept ? Infinity : FIRST);
  if (kept) update().catch(() => {});
  watch().catch(() => {});

  return {
    name: "List",
    content: [h("h1", { class: "unseen" }, "Your list"), controls, news, wall],
  };
}
