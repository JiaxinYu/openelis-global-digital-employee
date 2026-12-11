import fs from "fs";
import path from "path";
import { describe, expect, it } from "vitest";

const DIR = path.resolve(__dirname, "..");
const scss = fs.readFileSync(path.join(DIR, "digitalEmployee.scss"), "utf8");

const SUPPORTS = /@supports\s*\(\s*\(backdrop-filter: blur\(1px\)\)/;

const rule = (selector) => {
  const i = scss.indexOf(`${selector} {`);
  expect(i, `rule ${selector}`).toBeGreaterThan(-1);
  return scss.slice(i, scss.indexOf("\n}\n", i));
};

describe("glass B: dark translucent header + tabs", () => {
  it("panel frame is transparent with a dark hairline border and heavy shadow", () => {
    const r = rule(".de-panel");
    expect(r).toMatch(/background-color:\s*transparent/);
    expect(r).toMatch(/border:\s*1px solid rgba\(255, 255, 255, 0\.18\)/);
    expect(r).toMatch(/border-radius:\s*14px/);
    expect(r).toContain("0 22px 56px rgba(0, 0, 0, 0.45)");
  });

  it("header and tab bar have an opaque dark fallback and a blur under @supports", () => {
    expect(rule(".de-panel-header")).toMatch(/background-color:\s*#2c2c2e/);
    expect(rule(".de-tabs-bar")).toMatch(/background-color:\s*#262628/);
    const i = scss.search(SUPPORTS);
    expect(i).toBeGreaterThan(-1);
    const block = scss.slice(i, scss.indexOf("\n}\n\n", i));
    expect(block).toContain(
      "-webkit-backdrop-filter: blur(24px) saturate(160%)",
    );
    expect(block).toMatch(
      /\.de-panel-header \{\s*background-color: rgba\(28, 28, 30, 0\.82\)/,
    );
    expect(block).toMatch(
      /\.de-tabs-bar \{\s*background-color: rgba\(28, 28, 30, 0\.8\)/,
    );
  });

  it("the blur is NOT applied outside @supports (so the fallback stays opaque)", () => {
    const before = scss.slice(0, scss.search(SUPPORTS));
    expect(before).not.toMatch(/backdrop-filter:\s*blur/);
  });

  it("prefers-reduced-transparency turns the blur off", () => {
    const i = scss.indexOf("@media (prefers-reduced-transparency: reduce)");
    expect(i).toBeGreaterThan(-1);
    expect(scss.slice(i, i + 400)).toMatch(/backdrop-filter:\s*none/);
  });

  it("content area stays light", () => {
    expect(rule(".de-tab-content")).toMatch(/background-color:\s*#ffffff/);
  });

  it("uses light text on the dark header, with a visible green status dot", () => {
    expect(rule(".de-panel-header")).toMatch(/color:\s*#f5f5f7/);
    expect(rule(".de-icon-btn")).toMatch(/color:\s*#f5f5f7/);
    expect(scss).toMatch(/background-color:\s*#34c759/);
  });

  it("Aa menu is dark with a highlighted active item and a check mark", () => {
    expect(rule(".de-fontsize-menu")).toMatch(/color:\s*#f5f5f7/);
    expect(rule(".de-fontsize-item")).toMatch(/color:\s*#f5f5f7/);
    expect(scss).toContain("rgba(10, 132, 255, 0.35)");
    expect(rule(".de-fontsize-check")).toMatch(/margin-left:\s*auto/);
  });

  it("uses the system font stack first", () => {
    const m = scss.match(/\.de-widget-root \{[^}]*font-family:([^;]*);/);
    expect(m[1].replace(/\s+/g, " ")).toMatch(
      /^ -apple-system, BlinkMacSystemFont, "SF Pro Text"/,
    );
  });
});
