import { readFileSync } from "node:fs";
import { join } from "node:path";

// Vitest turns a CSS import into an empty string, so the stylesheet is read from disk.
const css = readFileSync(join(process.cwd(), "src", "styles.css"), "utf8");

// Every text/background pair the stylesheet relies on, in both colour schemes, must meet WCAG 2.1 AA (4.5:1 for text).
function vars(block) {
  return Object.fromEntries([...block.matchAll(/--([a-z0-9-]+):\s*(#[0-9a-f]{6})/gi)].map((m) => [m[1], m[2].toLowerCase()]));
}
const light = vars(css.match(/^:root\{([^}]*)\}/m)[1]);
const dark = { ...light, ...vars(css.match(/prefers-color-scheme:dark\)\{:root\{([^}]*)\}/)[1]) };

function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
const ratio = (a, b) => { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

// [foreground token, background token, where it is used]
const PAIRS = [
  ["fg", "bg", "body text"], ["fg", "card", "text on a card"], ["fg", "soft", "text on a soft surface"],
  ["mut", "bg", "secondary text"], ["mut", "card", "secondary text on a card"], ["mut", "soft", "table headers"],
  ["acc", "accsoft", "running chip / selected link"], ["acc", "card", "links"], ["acc", "bg", "links on the page"],
  ["ok", "oksoft", "done chip"], ["ok", "card", "ok text"], ["warn", "warnsoft", "needs-you chip and notices"],
  ["warn", "card", "warning text"], ["bad", "badsoft", "stopped chip"], ["bad", "card", "error text"],
  ["on-acc", "acc", "primary button, info badge"], ["on-bad", "bad", "danger button, count badge"], ["on-warn", "warn", "waiting badge"],
];

for (const [scheme, tokens] of [["light", light], ["dark", dark]]) {
  test(`${scheme}: every text/background pair meets AA contrast (4.5:1)`, () => {
    const failures = PAIRS.filter(([f, b]) => ratio(tokens[f], tokens[b]) < 4.5)
      .map(([f, b, use]) => `${use}: ${f} ${tokens[f]} on ${b} ${tokens[b]} = ${ratio(tokens[f], tokens[b]).toFixed(2)}`);
    expect(failures).toEqual([]);
  });
}

test("the focus ring is visible against both surfaces (3:1 for non-text)", () => {
  for (const tokens of [light, dark]) {
    expect(ratio(tokens.focus, tokens.bg)).toBeGreaterThanOrEqual(3);
    expect(ratio(tokens.focus, tokens.card)).toBeGreaterThanOrEqual(3);
  }
});

test("the stylesheet defines the dark scheme for every colour token it changes in light", () => {
  const colourTokens = Object.keys(light).filter((k) => /^#/.test(light[k]));
  const dark_only = vars(css.match(/prefers-color-scheme:dark\)\{:root\{([^}]*)\}/)[1]);
  expect(colourTokens.filter((k) => !(k in dark_only) && !["shadow"].includes(k))).toEqual([]);
});

test("headings and table headers are sentence case, not tracked capitals", () => {
  expect(css).not.toMatch(/h2\{[^}]*text-transform:uppercase/);
  expect(css).not.toMatch(/th\{[^}]*text-transform:uppercase/);
});

test("motion is switched off under prefers-reduced-motion", () => {
  expect(css).toMatch(/prefers-reduced-motion:reduce\)\{[^}]*animation:none/);
});

test("no rule removes the focus ring from a control (only the skip target <main> may have outline:0)", () => {
  const css = readFileSync(join(process.cwd(), "src", "styles.css"), "utf8");
  const offenders = [...css.matchAll(/([^{}]+)\{[^{}]*outline\s*:\s*(?:0|none)\b[^{}]*\}/g)].map((m) => m[1].trim()).filter((sel) => sel !== "main:focus");
  expect(offenders).toEqual([]);
});
