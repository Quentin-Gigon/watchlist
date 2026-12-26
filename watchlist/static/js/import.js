// Importing a file: choose it, wait while titles are looked up, check the result, save.

import { get, patch, post, remove, upload } from "./api.js";
import { attempt, fill, h, speak, toast } from "./dom.js";
import { STATUSES, capital, facts, pick } from "./parts.js";

export default async function importer({ go, onLeave }) {
  const page = h("div", { class: "import" });
  let timer;
  let gone = false;
  onLeave(() => {
    gone = true;
    clearTimeout(timer);
  });

  function choose() {
    const input = h("input", {
      type: "file",
      id: "file",
      class: "unseen",
      accept: ".zip,.csv,text/csv,application/zip",
    });
    const label = h("label", { class: "button", for: "file" }, "Choose a file");
    input.addEventListener("change", () => {
      const [file] = input.files;
      // Otherwise choosing the same file again, after correcting it, would do nothing.
      input.value = "";
      if (file) send(file, label);
    });
    // Dropping a file on the page works too.
    page.ondragover = (event) => event.preventDefault();
    page.ondrop = (event) => {
      event.preventDefault();
      if (event.dataTransfer.files[0]) send(event.dataTransfer.files[0], label);
    };
    fill(
      page,
      h("p", {}, "Nothing is saved until you have seen what was found."),
      h("p", { class: "actions" }, label, input),
      h(
        "dl",
        {},
        h("dt", {}, "Letterboxd"),
        h(
          "dd",
          {},
          "Settings, Data, Export your data. Choose the ZIP file as it is. If your Mac has unpacked it already, right-click the folder and choose Compress.",
        ),
        h("dt", {}, "IMDb"),
        h("dd", {}, "Your ratings or a list, then Export. Choose the CSV file."),
        h("dt", {}, "Anything else"),
        h(
          "dd",
          {},
          "A CSV file with a Title column. Year, Directors, Type, Status, Rating and imdbID help to find the right one.",
        ),
      ),
    );
  }

  const send = (file, label) =>
    attempt(null, async () => {
      label.textContent = "Reading the file";
      try {
        follow(await upload("imports", file));
      } finally {
        label.textContent = "Choose a file";
      }
    });

  /** Shows how far the search is, until it is done. */
  async function follow(current) {
    page.ondragover = page.ondrop = null;
    const bar = h("progress", { max: 1, value: 0, "aria-label": "Titles looked up" });
    const words = h("p", {});
    const trouble = h("p", { class: "note", role: "status" });
    fill(
      page,
      words,
      bar,
      trouble,
      h("p", { class: "soft" }, "You can close this page. The search goes on, and the result waits here."),
      h("p", { class: "actions" }, cancel(current.id)),
    );
    const step = async () => {
      try {
        current = await get(`imports/${current.id}`);
        if (gone) return;
        const done = current.total - current.outcomes.waiting;
        words.textContent = `Looked up ${done} of ${current.total} titles.`;
        bar.max = current.total;
        bar.value = done;
        trouble.textContent = current.problem || "";
        if (current.state === "ready") return check(await get(`imports/${current.id}/rows`));
      } catch (problem) {
        if (problem.status === 404) return choose();
        trouble.textContent = problem.message;
      }
      timer = setTimeout(step, 1000);
    };
    await step();
  }

  const cancel = (id) =>
    h(
      "button",
      {
        type: "button",
        class: "quiet",
        onclick: (event) =>
          attempt(event.currentTarget, async () => {
            await remove(`imports/${id}`);
            clearTimeout(timer);
            choose();
          }),
      },
      "Cancel the import",
    );

  /** What was found, what is unsure and what is missing, before anything is saved. */
  function check(found) {
    const save = h("button", { type: "button" });
    const decide = (row, choice) =>
      attempt(null, async () => {
        await patch(`imports/${found.id}/rows/${row.position}`, { choice });
        row.choice = choice;
        count();
      });
    // Titles that are on the list already only get what they lack, such as a rating.
    const count = () => {
      const taken = found.rows.filter((row) => row.choice !== "skip");
      const fresh = taken.filter((row) => row.outcome !== "present").length;
      save.textContent =
        fresh || !taken.length ? `Add ${fresh} ${fresh === 1 ? "title" : "titles"}` : "Update your list";
      save.disabled = !taken.length;
    };
    save.addEventListener("click", () =>
      attempt(save, async () => {
        const { message } = await post(`imports/${found.id}/save`);
        go("/list");
        toast(message);
      }),
    );

    const by = (outcome) => found.rows.filter((row) => row.outcome === outcome);
    const [matched, present, unsure, missing] = ["matched", "present", "unsure", "missing"].map(by);
    const named = missing.filter((row) => row.title);
    const selects = new Map();
    const oneMissing = (row) => {
      if (!row.title)
        return h(
          "li",
          {},
          h(
            "span",
            {},
            h("strong", {}, Object.values(row.ids)[0] || "?"),
            h("span", { class: "soft" }, "No title in the file, and nothing found for this number."),
          ),
        );
      const choice = pick(
        `What to do with ${row.title}`,
        [
          ["skip", "Leave out"],
          ["manual", "Add without details"],
        ],
        row.choice,
        (value) => decide(row, value),
      );
      selects.set(row, choice);
      return h("li", {}, h("span", {}, h("strong", {}, row.title), h("span", { class: "soft" }, inFile(row))), choice);
    };
    count();
    fill(
      page,
      h("p", { class: "sentence" }, tally(matched.length, present.length, unsure.length, missing.length)),
      found.notes.map((note) => h("p", { class: "soft" }, note)),
      unsure.length > 0 &&
        h(
          "section",
          {},
          h("h2", {}, "Unsure"),
          h("p", { class: "soft" }, "Pick the right one. Those you do not decide are left out."),
          unsure.map((row) => question(row, decide)),
        ),
      missing.length > 0 &&
        h(
          "section",
          {},
          h("h2", {}, "Not found"),
          h(
            "p",
            { class: "soft" },
            "The film database does not have these. They can still go on your list, without details.",
          ),
          named.length > 1 &&
            h(
              "p",
              { class: "actions" },
              h(
                "button",
                {
                  type: "button",
                  class: "quiet",
                  onclick: (event) =>
                    attempt(event.currentTarget, async () => {
                      for (const row of named) {
                        await decide(row, "manual");
                        const select = selects.get(row).querySelector("select");
                        select.value = "manual";
                        select.previousSibling.textContent = "Add without details";
                      }
                    }),
                },
                `Add all ${named.length} without details`,
              ),
            ),
          h("ul", { class: "rows" }, missing.map(oneMissing)),
        ),
      matched.length + present.length > 0 &&
        h(
          "details",
          {},
          h(
            "summary",
            {},
            h("span", {}, "Found"),
            h("span", { class: "soft" }, String(matched.length + present.length)),
          ),
          h(
            "ul",
            { class: "rows" },
            matched.concat(present).map((row) => sure(row, decide)),
          ),
        ),
      h("div", { class: "save" }, save, cancel(found.id)),
    );
    speak(tally(matched.length, present.length, unsure.length, missing.length));
  }

  const { import: open } = await get("state");
  if (!open) choose();
  else if (open.state === "ready") check(await get(`imports/${open.id}/rows`));
  else follow(open);
  return { name: "Import", content: [h("h1", {}, "Import"), page] };
}

function tally(matched, present, unsure, missing) {
  const parts = [`${matched} found`];
  if (present) parts.push(`${present} already on your list`);
  if (unsure) parts.push(`${unsure} unsure`);
  if (missing) parts.push(`${missing} not found`);
  return parts.join(", ") + ".";
}

/** What the file says about a title. */
const inFile = (row) => {
  const status = row.status !== "want_to_watch" && STATUSES[row.status].toLowerCase();
  return capital(
    [row.year, row.directors.join(", "), status, row.rating && `rated ${row.rating}`].filter(Boolean).join(", "),
  );
};

function question(row, decide) {
  const name = "row-" + row.position;
  const option = (value, ...text) =>
    h(
      "label",
      {},
      h("input", { type: "radio", name, checked: row.choice === value, onchange: () => decide(row, value) }),
      h("span", {}, text),
    );
  return h(
    "fieldset",
    {},
    h(
      "legend",
      {},
      h("strong", {}, row.title || Object.values(row.ids)[0]),
      h("span", { class: "soft" }, [inFile(row), row.reason].filter(Boolean).join(". ")),
    ),
    row.candidates.map((entry, index) =>
      option(index, entry.title, h("span", { class: "soft" }, [facts(entry), entry.note].filter(Boolean).join(", "))),
    ),
    row.title && option("manual", "None of these. Add it without details"),
    option("skip", "Leave it out"),
  );
}

function sure(row, decide) {
  const [entry] = row.candidates;
  const wanted = row.outcome === "present" ? "add" : 0;
  return h(
    "li",
    {},
    h(
      "label",
      {},
      h("input", {
        type: "checkbox",
        checked: row.choice !== "skip",
        onchange: (event) => decide(row, event.currentTarget.checked ? wanted : "skip"),
      }),
      h(
        "span",
        {},
        h("strong", {}, entry?.called || entry?.title || row.title),
        h(
          "span",
          { class: "soft" },
          [entry?.called && entry.title, entry ? facts(entry) : inFile(row), row.reason].filter(Boolean).join(". "),
        ),
      ),
    ),
  );
}
