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

export function fill(node, ...children) {
  node.replaceChildren(...solid(children));
  return node;
}

/** Remembers where on a page a keyboard user is. Call the answer once that page is drawn again. */
export function place(node) {
  const active = document.activeElement;
  const key = node.contains(active) && active.matches(":focus-visible") && active.dataset.key;
  return () => key && node.querySelector(`[data-key="${CSS.escape(key)}"]`)?.focus();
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
