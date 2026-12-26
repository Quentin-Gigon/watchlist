// Small things several pages share.

import { h } from "./dom.js";
import { tile } from "./tile.js";

export const STATUSES = {
  want_to_watch: "Want to watch",
  watching: "Watching",
  watched: "Watched",
  dropped: "Dropped",
};

/** The statuses that make sense for a title. Nobody is halfway through a film for long. */
export const statusesFor = (type) =>
  Object.keys(STATUSES).filter((status) => status !== "watching" || type === "series");

/** A choice that reads as part of a sentence. Underneath it is an ordinary select. */
export function pick(label, options, value, change) {
  const shown = h("span", { "aria-hidden": "true" });
  const select = h(
    "select",
    { "aria-label": label, "data-key": "pick-" + label, value },
    options.map(([key, text]) => h("option", { value: key }, text)),
  );
  const show = () => {
    shown.textContent = select.selectedOptions[0]?.textContent || "";
  };
  select.addEventListener("change", () => {
    show();
    change(select.value);
  });
  show();
  return h("span", { class: "pick" }, shown, select);
}

/** The numbers 1 to 10. Choosing the current one again takes the rating back, where that is allowed. */
export function keypad(value, choose, name = "Your rating") {
  return h(
    "div",
    { class: "keypad", role: "group", "aria-label": name },
    Array.from({ length: 10 }, (_, index) => index + 1).map((number) =>
      h(
        "button",
        {
          type: "button",
          "data-key": "number-" + number,
          "aria-pressed": String(number === value),
          "aria-label": `${number} out of 10`,
          onclick: (event) => choose(number, event.currentTarget),
        },
        String(number),
      ),
    ),
  );
}

export const minutes = (entry) => (entry.runtime ? `${entry.runtime} min` : "");

export const people = (entry) => (entry.directors?.length ? entry.directors : entry.creators || []);

const join = (names) => (names.length > 2 ? `${names.slice(0, 2).join(", ")} and others` : names.join(" and "));

export const episode = (next) => `Season ${next.season}, episode ${next.number}`;

export const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

/** “1949, 104 min, Carol Reed” */
export function facts(entry, withPeople = true) {
  const kind =
    entry.type === "series"
      ? entry.documentary
        ? "documentary series"
        : "series"
      : entry.documentary
        ? "documentary"
        : "";
  const length = entry.runtime && entry.type === "series" ? `${entry.runtime} min an episode` : minutes(entry);
  return capital([entry.year, kind, length, withPeople && join(people(entry))].filter(Boolean).join(", "));
}

/** How a card is announced: the title and its facts, for those who listen to the page. */
export function spoken(entry, ...more) {
  return h("span", { class: "unseen" }, [entry.title, facts(entry), ...more].filter(Boolean).join(", ") + ". ");
}

const DAY = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric" });

export function day(text) {
  const date = new Date(text.length === 10 ? text + "T12:00:00" : text);
  return isNaN(date) ? text : DAY.format(date);
}

/** Today in this time zone, as 2026-12-31. */
export function today() {
  const now = new Date();
  return new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

/** When something that starts now is over, in the way this device writes the time. */
export function endsAt(length) {
  return new Date(Date.now() + length * 60000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** A card on the wall, with the year and the one fact that matters in this part of the list. */
export function onWall(entry) {
  const track = entry.progress;
  let right = minutes(entry);
  if (entry.status === "watched" || entry.status === "dropped") right = entry.rating ? String(entry.rating) : "";
  else if (entry.type === "series") {
    right = entry.status === "watching" && track?.next ? `S${track.next.season} E${track.next.number}` : "Series";
  }
  return h(
    "a",
    { class: "cell", href: `/title/${entry.id}`, "data-id": entry.id },
    spoken(entry, STATUSES[entry.status].toLowerCase(), entry.rating && `you gave it ${entry.rating}`),
    tile(entry, "(min-width: 640px) 170px, 31vw"),
    h("span", { class: "under", "aria-hidden": "true" }, h("span", {}, entry.year || ""), h("span", {}, right)),
  );
}

/** For a list with nothing in it: what is going on, and what to do about it. */
export const empty = (text, ...actions) =>
  h("div", { class: "empty" }, h("p", {}, text), h("p", { class: "actions" }, actions));
