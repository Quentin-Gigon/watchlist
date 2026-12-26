// Adding titles: by name, by link, or by hand.

import { get, post, patch, query } from "./api.js";
import { attempt, fill, h, speak } from "./dom.js";
import { STATUSES, facts, pick, statusesFor } from "./parts.js";
import { tile } from "./tile.js";

const KINDS = [
  ["film", "a film"],
  ["series", "a series"],
  ["film documentary", "a documentary"],
  ["series documentary", "a documentary series"],
];

export default async function add({ query: address, replace }) {
  let status = "want_to_watch";
  const results = h("div", { class: "results" });
  const field = h("input", {
    type: "search",
    id: "find",
    value: address.get("q") || "",
    placeholder: "Title or link",
    autocomplete: "off",
    autocapitalize: "words",
    spellcheck: "false",
    enterkeyhint: "search",
  });
  const button = h("button", {}, "Search");

  async function look() {
    const text = field.value.trim();
    if (!text) return field.focus();
    replace("/add" + query({ q: text }));
    await attempt(button, async () => {
      const found = await get("search" + query({ q: text }));
      fill(
        results,
        found.results.length > 0 &&
          h(
            "ul",
            { class: "rows" },
            found.results.map((entry) => row(entry, () => status)),
          ),
        found.problems.map((problem) => h("p", { class: "note" }, problem)),
        !found.results.length &&
          !found.problems.length &&
          h("p", { class: "note" }, "Nothing found. Try the original title, fewer words, or a link from IMDb."),
      );
      speak(found.results.length === 1 ? "1 result" : `${found.results.length} results`);
    });
  }

  if (field.value) await look();
  else if (matchMedia("(hover: hover)").matches) setTimeout(() => field.focus(), 0);
  return {
    name: "Add",
    content: [
      h("h1", { class: "unseen" }, "Add a title"),
      h(
        "form",
        {
          class: "find",
          role: "search",
          onsubmit: (event) => {
            event.preventDefault();
            look();
          },
        },
        h(
          "label",
          { class: "unseen", for: "find" },
          "Title, or a link from IMDb, Letterboxd, TMDB, Wikidata or TVmaze",
        ),
        field,
        button,
      ),
      h(
        "p",
        { class: "sentence" },
        "Added titles go to ",
        pick(
          "Status for added titles",
          [
            ["want_to_watch", "want to watch"],
            ["watched", "watched"],
          ],
          status,
          (value) => (status = value),
        ),
        ".",
      ),
      results,
      byHand(() => status),
    ],
  };
}

/** One result. Once it is on the list it leads there, and its status takes the place of the button. */
function row(entry, status) {
  const words = [facts(entry), entry.type === "series" && !entry.directors.length && entry.note]
    .filter(Boolean)
    .join(", ");
  const inside = () => [
    tile(entry, "56px"),
    h("span", {}, h("strong", {}, entry.title), h("span", { class: "soft" }, words)),
  ];
  const line = h("li", {});
  const listed = (id, now) =>
    fill(
      line,
      h("a", { href: `/title/${id}`, "data-id": id }, inside()),
      pick(
        `Status of ${entry.title}`,
        statusesFor(entry.type).map((key) => [key, STATUSES[key]]),
        now,
        (value) => attempt(null, () => patch(`titles/${id}`, { status: value })),
      ),
    );
  if (entry.in_list) listed(entry.in_list.id, entry.in_list.status);
  else {
    const button = h(
      "button",
      { type: "button", class: "quiet", "aria-label": `Add ${entry.title}, ${facts(entry)}` },
      "Add",
    );
    button.addEventListener("click", () =>
      attempt(button, async () => {
        const { title } = await post("titles", {
          ids: entry.ids,
          type: entry.type,
          title: entry.title,
          year: entry.year,
          status: status(),
        });
        listed(title.id, title.status);
        line.querySelector("a").focus({ preventScroll: true });
        speak(`${entry.title} is on your list.`);
      }),
    );
    fill(line, inside(), button);
  }
  return line;
}

function byHand(status) {
  let kind = "film";
  const input = (id, label, more = {}) => [
    h("label", { for: id }, label),
    h("input", { id, type: "text", autocomplete: "off", ...more }),
  ];
  const said = h("p", { class: "note", role: "status" });
  const form = h(
    "form",
    {
      onsubmit: (event) => {
        event.preventDefault();
        const read = (id) => form.querySelector("#" + id).value.trim();
        const fields = {
          title: read("by-title"),
          year: Number(read("by-year")) || null,
          type: kind.split(" ")[0],
          documentary: kind.includes("documentary"),
          directors: read("by-people")
            .split(",")
            .map((name) => name.trim())
            .filter(Boolean),
          link: read("by-link"),
          status: status(),
        };
        if (fields.type === "series") {
          fields.creators = fields.directors;
          delete fields.directors;
        }
        attempt(event.submitter, async () => {
          const { title } = await post("titles", fields);
          form.reset();
          fill(said, h("a", { href: `/title/${title.id}` }, title.title), " is on your list.");
        });
      },
    },
    h("p", { class: "field" }, input("by-title", "Title", { required: true, maxlength: 300 })),
    h("p", { class: "field" }, input("by-year", "Year", { inputmode: "numeric", pattern: "[0-9]{4}", maxlength: 4 })),
    h(
      "p",
      { class: "sentence" },
      "It is ",
      pick("Kind", KINDS, kind, (value) => (kind = value)),
      ".",
    ),
    h("p", { class: "field" }, input("by-people", "Director")),
    h("p", { class: "field" }, input("by-link", "Link", { type: "url", inputmode: "url", placeholder: "https://" })),
    h("p", { class: "actions" }, h("button", {}, "Add")),
    said,
  );
  return h(
    "details",
    { class: "by-hand" },
    h("summary", {}, h("span", {}, "Add by hand")),
    h("p", { class: "soft" }, "For titles the film database does not have."),
    form,
  );
}
