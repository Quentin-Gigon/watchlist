// The frame around the pages: addresses, the way back, signing in.

import { Problem, post } from "./api.js";
import { fill, h } from "./dom.js";
import { ready } from "./tile.js";
import add from "./add.js";
import importer from "./import.js";
import list from "./list.js";
import rate from "./rate.js";
import settings from "./settings.js";
import title from "./title.js";
import tonight from "./tonight.js";

const TITLE = /^\/title\/(\d+)$/;
const PAGES = [
  [/^\/$/, "tonight", tonight],
  [/^\/list$/, "list", list],
  [/^\/rate$/, "rate", rate],
  [/^\/add$/, "add", add],
  [/^\/settings$/, "settings", settings],
  [/^\/import$/, "import", importer],
  [TITLE, "title", title],
];
const main = document.getElementById("page");
const nav = document.querySelector("nav");
let leaving = [];
let turn = 0;
let depth = 0; // how many pages of the app lie behind this one

/** Shows the page for the current address. */
async function show({ isBack = false, top = 0 } = {}) {
  const mine = ++turn;
  const address = new URL(location.href);
  const [pattern, name, build] = PAGES.find(([pattern]) => pattern.test(address.pathname)) || [];
  const onLeave = [];
  let page;
  try {
    await ready;
    if (!build) throw new Problem("There is nothing at this address.", 404);
    page = await build({
      params: address.pathname.match(pattern).slice(1),
      query: address.searchParams,
      isBack,
      go,
      replace: (path) => history.replaceState(history.state, "", path),
      onLeave: (run) => onLeave.push(run),
    });
  } catch (problem) {
    page = problem.status === 401 ? signIn() : trouble(problem);
  }
  // Something else was opened in the meantime.
  if (mine !== turn) return onLeave.forEach((run) => run());

  const from = main.dataset.path;
  const to = address.pathname;
  grow(from, to, () => {
    leaving.forEach((run) => run());
    leaving = onLeave;
    fill(main, name === "title" && depth > 0 && back(), page.content);
    main.dataset.path = to;
    main.className = "at-" + name;
    document.title = page.name === "Watchlist" ? page.name : `${page.name} - Watchlist`;
    nav.hidden = Boolean(page.locked);
    for (const link of nav.querySelectorAll("a")) {
      if (new URL(link.href).pathname === to) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    scrollTo(0, top);
    if (from !== undefined && from !== to) land(isBack && from);
  });
}

/** Opening a title lets its card grow into place, and going back lets it shrink again. */
function grow(from, to, swap) {
  const [closed, opened] = [from, to].map((path) => path?.match(TITLE)?.[1]);
  const id = closed || opened;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!document.startViewTransition || still || !from || !id || (closed && opened)) return swap();
  const card = () => document.querySelector(`[data-id="${id}"] .tile`);
  const name = (node, value) => node && (node.style.viewTransitionName = value);
  const before = opened && card();
  name(before, "card");
  const moving = document.startViewTransition(() => {
    name(before, "");
    swap();
    if (closed) name(card(), "card");
  });
  moving.finished.finally(() => name(card(), ""));
}

/** Tells the keyboard and screen readers where the new page starts, or on the way back, which card it was. */
function land(from) {
  if (main.contains(document.activeElement)) return;
  const closed = from && from.match(TITLE)?.[1];
  const card = closed && main.querySelector(`a[data-id="${closed}"]`);
  const heading = main.querySelector("h1");
  if (heading) heading.tabIndex = -1;
  (card || heading)?.focus({ preventScroll: true });
}

const back = () =>
  h("p", { class: "back" }, h("button", { type: "button", class: "plain", onclick: () => history.back() }, "Back"));

function trouble(problem) {
  const known = problem instanceof Problem;
  if (!known) console.error(problem);
  const way =
    problem.status === 404
      ? h("a", { class: "button quiet", href: "/list" }, "Go to your list")
      : h("button", { type: "button", onclick: () => show() }, "Try again");
  return {
    name: "Watchlist",
    content: h(
      "div",
      { class: "empty" },
      h("h1", { class: "ask" }, known ? problem.message : "This page did not load."),
      h("p", { class: "actions" }, way),
    ),
  };
}

function signIn() {
  const field = h("input", { type: "password", id: "password", autocomplete: "current-password", required: true });
  const wrong = h("p", { class: "note", role: "alert" });
  const send = async (event) => {
    event.preventDefault();
    const button = event.submitter;
    button.disabled = true;
    wrong.textContent = "";
    try {
      await post("login", { password: field.value });
      show();
    } catch (problem) {
      wrong.textContent = problem.message;
      field.select();
    }
    button.disabled = false;
  };
  return {
    name: "Sign in",
    locked: true,
    content: h(
      "form",
      { class: "sign-in", onsubmit: send },
      h("h1", { class: "ask" }, "Watchlist"),
      // Password managers want a name to go with the password.
      h("input", {
        type: "text",
        class: "unseen",
        autocomplete: "username",
        value: "watchlist",
        tabindex: "-1",
        "aria-hidden": "true",
      }),
      h("p", { class: "field" }, h("label", { for: "password" }, "Password"), field),
      wrong,
      h("p", { class: "actions" }, h("button", {}, "Sign in")),
    ),
  };
}

// Addresses. The browser keeps them, and how far down each page was.

const keep = () => history.replaceState({ ...history.state, top: scrollY }, "");

function go(path) {
  if (path === location.pathname + location.search) return show();
  keep();
  depth += 1;
  history.pushState({ depth }, "", path);
  show();
}

addEventListener("popstate", (event) => {
  depth = event.state?.depth || 0;
  show({ isBack: true, top: event.state?.top || 0 });
});

let settling;
addEventListener(
  "scroll",
  () => {
    clearTimeout(settling);
    settling = setTimeout(keep, 150);
  },
  { passive: true },
);

// Pages are drawn again after every change. So the second half of a double click could land on something
// new: the next episode, or the same number, which takes the rating back. It does not count.
let before = {};
document.addEventListener(
  "click",
  (event) => {
    const { target, detail, clientX: x, clientY: y, timeStamp: time } = event;
    const twice = detail && time - before.time < 400 && Math.hypot(x - before.x, y - before.y) < 16;
    if (twice && !before.target.isConnected) {
      event.preventDefault();
      event.stopPropagation();
    } else before = { target, x, y, time };
  },
  true,
);

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("a[href]");
  if (!link || event.defaultPrevented || event.button) return;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const address = new URL(link.href);
  if (address.origin !== location.origin || link.target || link.hasAttribute("download") || address.hash) return;
  event.preventDefault();
  go(address.pathname + address.search);
});

history.scrollRestoration = "manual";
depth = history.state?.depth || 0;
show({ isBack: true, top: history.state?.top || 0 });
