// The queue of watched titles without a rating: one tap each.

import { get, patch, post } from "./api.js";
import { attempt, fill, h, place, released, speak } from "./dom.js";
import { empty, facts, keypad } from "./parts.js";
import { tile } from "./tile.js";

export default async function rate({ onLeave }) {
  const [{ titles }, { counts }] = await Promise.all([get("queue"), get("state")]);
  const page = h("div", { class: "rate" });
  const last = []; // what was done, so it can be undone
  let at = 0;
  let busy = false;

  function draw() {
    const entry = titles[at];
    page.classList.toggle("over", !entry);
    if (!entry) return done();
    fill(
      page,
      h("p", { class: "count" }, `${titles.length - at} to rate`),
      h(
        "a",
        { class: "now", href: `/title/${entry.id}`, "data-id": entry.id },
        h("span", { class: "unseen" }, entry.title),
        tile(entry, "60vw"),
      ),
      h(
        "div",
        { class: "about" },
        entry.poster && h("strong", { "aria-hidden": "true" }, entry.title),
        h("p", {}, facts(entry)),
        entry.overview && h("p", { class: "soft clamp" }, entry.overview),
      ),
      keypad(null, (number, button) => give(entry, number, button), `Rating for ${entry.title}`),
      h(
        "p",
        { class: "actions" },
        h(
          "button",
          { type: "button", class: "plain", "data-key": "skip", onclick: (event) => skip(entry, event.currentTarget) },
          "Skip",
        ),
        undo(),
      ),
    );
  }

  function undo() {
    const step = last[last.length - 1];
    if (!step) return null;
    const words = step.rating ? `You gave ${step.entry.title} ${step.rating}.` : `You skipped ${step.entry.title}.`;
    return h(
      "span",
      { class: "undo" },
      h("span", { class: "soft" }, words),
      " ",
      h(
        "button",
        { type: "button", class: "plain", "data-key": "undo", onclick: (event) => back(event.currentTarget) },
        "Undo",
      ),
    );
  }

  /** One thing at a time, so that a second tap never lands on the title after this one. */
  async function once(button, run) {
    if (busy) return;
    busy = true;
    const stay = place(page);
    await attempt(button, run);
    stay();
    busy = false;
  }

  async function next(step) {
    last.push(step);
    await released();
    at += 1;
    draw();
    const entry = titles[at];
    speak(entry ? `${entry.title}, ${facts(entry)}` : "That was the last one.");
  }

  const give = (entry, rating, button) =>
    once(button, async () => {
      await patch(`titles/${entry.id}`, { rating });
      await next({ entry, rating });
    });

  const skip = (entry, button) =>
    once(button, async () => {
      await post(`titles/${entry.id}/skip`);
      await next({ entry });
    });

  const back = (button) =>
    once(button, async () => {
      const step = last[last.length - 1];
      if (step.rating) await patch(`titles/${step.entry.id}`, { rating: null });
      last.pop();
      at -= 1;
      draw();
    });

  function done() {
    const skipped = last.filter((step) => !step.rating).length;
    const rated = last.length - skipped;
    let words = "Nothing to rate yet. What you mark as watched turns up here.";
    if (last.length) words = `That was the last one. ${rated} rated${skipped ? `, ${skipped} skipped` : ""}.`;
    else if (counts.status.watched) words = "Everything you have watched is rated.";
    fill(
      page,
      empty(
        words,
        skipped > 0 && h("button", { type: "button", class: "quiet", onclick: again }, "Go through the skipped ones"),
        counts.total > 0 && h("a", { class: "button quiet", href: "/" }, "What to watch tonight"),
      ),
      last.length > 0 && h("p", { class: "actions" }, undo()),
    );
  }

  function again() {
    const skipped = last.filter((step) => !step.rating).map((step) => step.entry);
    titles.splice(0, titles.length, ...skipped);
    last.length = 0;
    at = 0;
    draw();
  }

  /** 1 to 9, 0 for ten, S to skip, Z to undo. */
  function key(event) {
    const typing = /^(input|textarea|select)$/i.test(event.target.tagName);
    if (typing || event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
    const entry = titles[at];
    const pressed = event.key.toLowerCase();
    if (/^\d$/.test(pressed) && entry) page.querySelectorAll(".keypad button")[(Number(pressed) + 9) % 10].click();
    else if (pressed === "s" && entry) skip(entry);
    else if (pressed === "z" && last.length) back();
    else return;
    event.preventDefault();
  }

  document.addEventListener("keydown", key);
  onLeave(() => document.removeEventListener("keydown", key));
  draw();
  return { name: "Rate", content: [h("h1", { class: "unseen" }, "Rate what you have watched"), page] };
}
