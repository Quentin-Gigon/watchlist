// Pages are built from plain elements. Text always goes in as text, so nothing that comes
// from outside can turn into markup.

const DIRECT = new Set(["value", "checked", "selected", "disabled"]);

/** h("a", {href: "/list", onclick: run}, "List", [more, children]) */
export function h(name, attributes = {}, ...children) {
  const node = document.createElement(name);
  for (const [key, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (DIRECT.has(key)) node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...solid(children));
  if (name === "select" && attributes.value !== undefined) node.value = attributes.value;
  return node;
}

const solid = (children) =>
  children.flat(Infinity).filter((child) => child !== undefined && child !== null && child !== false && child !== "");

/** Puts these children in the place of the ones before. Those that are there already are not touched. */
export function fill(node, ...children) {
  const wanted = solid(children);
  const kept = new Set(wanted);
  for (const child of [...node.childNodes]) if (!kept.has(child)) child.remove();
  let next = node.firstChild;
  for (const child of wanted) {
    if (child === next) next = next.nextSibling;
    else if (next) next.before(child);
    else node.append(child);
  }
  return node;
}

/** Remembers where on a page a keyboard user is. Call the answer once that page is drawn again. */
export function place(node) {
  const active = document.activeElement;
  const key = node.contains(active) && active.matches(":focus-visible") && active.dataset.key;
  return () => {
    if (key && !node.contains(document.activeElement)) node.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus();
  };
}

const pause = (time) => new Promise((done) => setTimeout(done, time));
let pressed = 0; // since when a button or finger is down
addEventListener("pointerdown", (event) => (pressed = event.timeStamp), true);
for (const name of ["pointerup", "pointercancel"])
  addEventListener(name, () => setTimeout(() => (pressed = 0), 30), true);

/** Waits for the end of a click. Drawing a button again in the middle of one would swallow it. */
export async function released() {
  // Some menus keep the end to themselves, so this does not wait for ever.
  while (pressed && performance.now() - pressed < 1000) await pause(30);
}

/** Tells people who listen to the page what others can see. */
export function speak(text) {
  const spoken = document.getElementById("spoken");
  spoken.textContent = "";
  setTimeout(() => (spoken.textContent = text), 60);
}

let hiding;

/** A short message at the bottom, with at most one thing to do about it. */
export function toast(text, action, run) {
  const node = document.getElementById("toast");
  clearTimeout(hiding);
  const hide = () => node.replaceChildren();
  const act = () => {
    hide();
    run();
  };
  fill(node, h("div", {}, h("p", {}, text), action && h("button", { type: "button", onclick: act }, action)));
  hiding = setTimeout(hide, action ? 8000 : 5000);
}

/** Runs something that talks to the server. The button waits, and a problem is shown instead of lost. */
export async function attempt(button, run) {
  if (button) button.disabled = true;
  try {
    return await run();
  } catch (problem) {
    toast(problem.message);
    return undefined;
  } finally {
    if (button) button.disabled = false;
  }
}

/** Only ordinary web addresses become links. */
export function safeLink(address) {
  return /^https?:\/\//i.test(address || "") ? address : undefined;
}

export const outside = (address, ...children) =>
  h("a", { href: safeLink(address), target: "_blank", rel: "noreferrer noopener" }, ...children);
