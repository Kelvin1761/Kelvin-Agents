// 全站樣式只准用 index.css :root 嘅共用設定（K169）。
// 撞到呢個測試：改用 var(--text-*)／var(--weight-*)／var(--color-*)，唔好加例外。
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const read = (name) => fs.readFileSync(new URL(`../${name}`, import.meta.url), "utf8");
const css = read("frontend/src/index.css");
const template = read("static_template.html");
// 讀檔失敗後備畫面：嗰刻 index.css 可能未塞入去，所以要寫死。
const FALLBACK = /if \(typeof DASHBOARD_DATA === 'string'\)[\s\S]*?<\/main>/;
// SVG 圖內文字跟圖嘅座標縮放，唔跟版面字級。
const CHART_TEXT = /(?:\.pf-axis|\.pf-endlabel|\.chart text|\.pnl-chart text)\s*\{[^}]*\}/g;
assert.match(template, FALLBACK);
const sources = {
  "index.css": css.replace(/:root \{[\s\S]*?\n\}/, ""),
  "static_template.html": template.replace(FALLBACK, "").replace(CHART_TEXT, ""),
};

const offenders = (pattern, allowed) => Object.entries(sources).flatMap(([name, text]) =>
  [...text.matchAll(pattern)].filter((m) => !allowed.test(m[1].trim())).map((m) => `${name}: ${m[0].trim()}`));

const token = (name) => {
  const value = css.match(new RegExp(`--${name}: ([^;]+);`))?.[1];
  assert.ok(value, `缺少 --${name}`);
  return value.startsWith("var(") ? token(value.slice(6, -1)) : value;
};
const luminance = (hex) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

test("字體大細只用共用字級", () => {
  assert.deepEqual(offenders(/font-size:([^;}"'`]+)/g,
    /^(?:var\(--text-(?:3xs|2xs|xs|sm|base|md|lg|xl|2xl|3xl|hero)\)|inherit)(?: ?!important)?$/), []);
  assert.deepEqual(offenders(/(?<![-\w])font:([^;}"`]+)/g, /^(?:inherit|var\(--text-)/), []);
});

test("粗幼只用三級", () => {
  assert.deepEqual(offenders(/font-weight:([^;}"'`]+)/g,
    /^(?:var\(--weight-(?:regular|label|strong)\)|inherit)(?: ?!important)?$/), []);
});

// Kelvin 2026-12-26：一律升到 12px 太大太粗，標籤同副資料還原 10／11px
test("最細字級係 10px", () => {
  const sizes = ["3xs", "2xs", "xs", "sm", "base", "md", "lg", "xl", "2xl", "3xl", "hero"].map((n) => parseFloat(token(`text-${n}`)) * 16);
  assert.deepEqual(sizes, [10, 11, 12, 13, 14, 15, 16, 18, 22, 28, 36]);
  assert.deepEqual(["regular", "label", "strong"].map((n) => token(`weight-${n}`)), ["400", "600", "700"]);
});

test("文字、賺蝕同評級字色對底色最少 4.5:1", () => {
  const pairs = [["color-text-secondary", "color-surface-alt"], ["color-text-soft", "color-surface"],
    ["color-text-soft", "color-bg"], ["color-text-soft", "color-surface-alt"], ["color-text-muted", "color-surface-alt"]];
  for (const side of ["up", "down"]) {
    for (const bg of ["color-surface", "color-bg", `color-${side}-soft`]) pairs.push([`color-${side}`, bg]);
  }
  const ratings = [...css.matchAll(/--(rating-[a-z-]+)-bg:/g)].map((m) => m[1]);
  assert.equal(ratings.length, 13);
  for (const name of ratings) pairs.push([name, `${name}-bg`]);
  for (const [fg, bg] of pairs) {
    const ratio = contrast(token(fg), token(bg));
    assert.ok(ratio >= 4.5, `${fg} 對 ${bg} 得 ${ratio.toFixed(2)}`);
  }
});

test("文字灰色同賺蝕色唔准再寫死", () => {
  const RETIRED = /^#(?:94a3b8|64748b|98a2b3|6b7280|9ca3af|667085|8a94a6|7b8798|718096|7c8db5|475467|475569|53657d|52665d|6b7167|344054|0f172a|0f8a5f|cf4040|18734a|b8423a|236145|a83c35)$/i;
  const bad = Object.entries(sources).flatMap(([name, text]) =>
    [...text.matchAll(/(?<![-\w])color ?: ?(#[0-9a-fA-F]{6})\b/g)].filter((m) => RETIRED.test(m[1])).map((m) => `${name}: ${m[0]}`));
  assert.deepEqual(bad, []);
});

test('運動圖示任何闊度都唔准收埋（K180）', () => {
  const hidden = [...(css + template).matchAll(/([^{}]*\.nav-(?:flag|emoji)[^{}]*)\{[^}]*display:\s*none/g)].map(m => m[1].trim());
  assert.deepEqual(hidden, []);
});
