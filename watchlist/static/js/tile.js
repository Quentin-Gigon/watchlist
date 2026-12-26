// Title cards: what a film looks like here when there is no free poster, which is most of the time.
//
// Every card is a flat field of colour with nothing but the title on it. Two rules make a wall of
// them look like one series. The words decide the layout: a short title is set wide and stands at
// the bottom, a long single word climbs up the side, everything else hangs from the top. And all of
// them are drawn with the same pen: the larger the letters, the lighter the weight, so the strokes
// are equally thick on every card.
//
// Sizes are in hundredths of the card's width, so one calculation serves every size of card.

import { h } from "./dom.js";

const WIDTH = 84; // between the margins
const HEIGHT = 106; // what the title may fill; the rest is for the name at the other end
const TALL = 132; // the length of a word that climbs up the side
const PEN = 2.05;
const SIZES = [100, 78, 60, 46, 36, 28.5, 22.5, 18, 14.5, 12, 10];
const LEADING = 0.98;

// Letter widths the typeface offers, with the tracking that suits them and a mild wish for the normal one.
const NORMAL = [
  [100, -0.025, 0],
  [88, -0.02, 0.05],
  [76, -0.012, 0.12],
];
const WIDE = [
  [125, -0.035, 0],
  [112, -0.03, 0.03],
  [100, -0.025, 0.06],
];

const OURS = /^[\u0000-\u024f\u0300-\u036f\u1e00-\u1eff\u2000-\u206f\u20ac\u2116\u2122\u2150-\u218f]*$/;
const WITHOUT_SPACES = /[\u3040-\u30ff\u3400-\u9fff]/;
// Words that belong to what follows, so a line should not end with them.
const LEADS_ON =
  /^(a|an|the|of|at|in|on|by|to|for|and|or|with|from|de|du|des|la|le|les|et|à|un|une|il|lo|di|del|della|e|der|die|das|den|dem|und|von|im|am|zu|ein|eine|el|los|las|y|o)$/i;

const pen = document.createElement("canvas").getContext("2d");
const FAMILY = "Archivo, system-ui, sans-serif";
const plain = new Map();
const ratios = new Map();
let gauge;

/** The width of some text at size 1 in the plain style. */
function plainWidth(text) {
  if (!plain.has(text)) {
    pen.font = "400 100px " + FAMILY;
    plain.set(text, pen.measureText(text).width / 100);
  }
  return plain.get(text);
}

/** How much wider or narrower a style is than the plain one. */
function ratio(stretch, weight) {
  const key = stretch + " " + weight;
  if (!ratios.has(key)) {
    if (!gauge) {
      gauge = h("span", { class: "gauge", "aria-hidden": "true" }, "Hamburgefonstiv Rex Quick");
      document.body.append(gauge);
    }
    gauge.style.fontStretch = stretch + "%";
    gauge.style.fontWeight = weight;
    ratios.set(key, gauge.getBoundingClientRect().width / 100 / plainWidth(gauge.textContent));
  }
  return ratios.get(key);
}

const weightFor = (size) =>
  Math.round(Math.max(220, Math.min(720, 100 + ((PEN / size - 0.03) / 0.17) * 800)) / 20) * 20;

/** Splits a title into pieces that may start a line, each with what joins it to the one before. */
function pieces(title) {
  if (WITHOUT_SPACES.test(title)) return [...title].map((text) => ({ text, joint: "" }));
  return title.split(/\s+/).flatMap((word) =>
    (word.match(/^[-–—/]*[^-–—/]+[-–—/]*|[^-–—/]+[-–—/]*/g) || [word]).map((text, index) => ({
      text,
      joint: index ? "" : " ",
    })),
  );
}

/** The most even way to break the pieces into at most `most` lines, or nothing if they do not fit. */
function breakLines(words, measure, most) {
  const count = words.length;
  const best = Array(count + 1).fill(null);
  best[count] = { cost: 0, lines: [] };
  for (let from = count - 1; from >= 0; from--) {
    let text = "";
    for (let to = from + 1; to <= count; to++) {
      const word = words[to - 1];
      text += (to - 1 > from ? word.joint : "") + word.text;
      const width = measure(text);
      if (width > WIDTH) break;
      const rest = best[to];
      if (!rest || rest.lines.length + 1 > most) continue;
      let cost = rest.cost + ((WIDTH - width) / WIDTH) ** 2 * 0.25;
      const alone = to - from === 1 && count > 1;
      if (alone && word.joint && [...word.text].length <= 2) cost += 0.7;
      if (alone && from > 0 && LEADS_ON.test(word.text)) cost += 0.7;
      if (to < count && LEADS_ON.test(word.text) && !alone) cost += 0.3;
      if (to < count && !words[to].joint && words[to].text) cost += WITHOUT_SPACES.test(text) ? 0 : 0.1;
      if (!best[from] || cost < best[from].cost) best[from] = { cost, lines: [text, ...rest.lines] };
    }
  }
  return best[0];
}

const fits = new Map();

/** Size, weight, width and line breaks for a title. */
export function fit(title) {
  if (fits.has(title)) return fits.get(title);
  const words = pieces(title);
  const letters = [...title].length;
  const ours = OURS.test(title);
  const styles = !ours ? [[100, 0, 0]] : letters <= 5 ? WIDE : NORMAL;
  const measureAs = (size, [stretch, tracking]) => {
    const factor = (ours ? ratio(stretch, weightFor(size)) : 1) * size;
    return (text) => plainWidth(text) * factor + [...text].length * tracking * size;
  };
  let chosen;
  if (words.length === 1 && letters >= 9 && ours) {
    for (const size of SIZES.slice(3)) {
      const style = NORMAL.find((style) => measureAs(size, style)(title) <= TALL);
      if (style) {
        chosen = { place: "tall", size, style, lines: [title] };
        break;
      }
    }
  }
  if (!chosen) {
    let score = -Infinity;
    for (const size of SIZES) {
      const most = Math.min(Math.floor(HEIGHT / (size * LEADING)), size > 40 ? 1 : size > 25 ? 3 : size > 20 ? 4 : 9);
      for (const style of styles) {
        const broken = most > 0 && breakLines(words, measureAs(size, style), most);
        if (!broken) continue;
        const value = Math.log(size) - broken.cost - style[2];
        if (value > score) {
          score = value;
          chosen = { place: letters <= 5 ? "low" : "high", size, style, lines: broken.lines };
        }
      }
    }
  }
  if (!chosen) chosen = { place: "high", size: letters > 160 ? 7 : 10, style: [62, 0, 0], lines: [title], loose: true };
  fits.set(title, chosen);
  return chosen;
}

/** The card itself. It is decoration for screen readers: whatever holds it names the title in full. */
export function card(entry) {
  const { place, size, style, lines, loose } = fit(entry.title);
  const name = h(
    "span",
    { class: "name" },
    lines.map((line) => h("span", {}, line)),
  );
  name.style.fontSize = size + "cqw";
  name.style.fontWeight = weightFor(size);
  name.style.fontStretch = style[0] + "%";
  name.style.letterSpacing = style[1] + "em";
  const by = (entry.directors?.length ? entry.directors : entry.creators) || [];
  return h(
    "span",
    { class: ["tile", place, loose && "loose", "tint-" + entry.tint].filter(Boolean).join(" "), "aria-hidden": "true" },
    name,
    by[0] && h("span", { class: "by" }, by[0]),
  );
}

/** A free poster if there is one, and the card if not. */
export function tile(entry, sizes = "120px") {
  if (!entry.poster) return card(entry);
  const picture = h("img", {
    class: "tile",
    alt: "",
    loading: "lazy",
    decoding: "async",
    sizes,
    srcset: `${entry.poster} 210w, ${entry.poster}&size=large 680w`,
    src: entry.poster,
  });
  picture.addEventListener("error", () => picture.replaceWith(card(entry)), { once: true });
  return picture;
}

/** The typeface has to be there before anything is measured. */
export const ready = Promise.race([
  document.fonts.load("400 100px Archivo").catch(() => {}),
  new Promise((done) => setTimeout(done, 3000)),
]);
