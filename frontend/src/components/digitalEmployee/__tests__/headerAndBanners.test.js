import fs from "fs";
import path from "path";
import { describe, expect, it } from "vitest";
import { DIGITAL_EMPLOYEE_MESSAGES } from "../i18n/messages";

const DIR = path.resolve(__dirname, "..");
const scss = fs.readFileSync(path.join(DIR, "digitalEmployee.scss"), "utf8");
const widget = fs.readFileSync(
  path.join(DIR, "components/DigitalEmployeeWidget.jsx"),
  "utf8",
);

describe("header subtitle removed", () => {
  it("has no subtitle i18n key in any locale", () => {
    for (const [locale, msgs] of Object.entries(DIGITAL_EMPLOYEE_MESSAGES)) {
      expect(Object.keys(msgs), locale).not.toContain(
        "digitalEmployee.subtitle",
      );
    }
  });

  it("does not render a subtitle element or its style", () => {
    expect(widget).not.toContain("de-header-subtitle");
    expect(scss).not.toContain(".de-header-subtitle");
  });

  it("keeps the privacy label, now only in the administrator section of the Settings tab (hide-model 1212)", () => {
    expect(widget).not.toContain("privacyLabel");
    expect(widget).toContain("de-admin-runtime");
    expect(widget).toContain("digitalEmployee.status.privacyHybrid");
  });
});

describe("header avatar size", () => {
  it("is 64px (2x the former 32px)", () => {
    const m = scss.match(/\.de-header-icon \{([^}]*)\}/);
    expect(m).not.toBeNull();
    expect(m[1]).toMatch(/width:\s*64px/);
    expect(m[1]).toMatch(/height:\s*64px/);
  });
});

describe("inline notification contrast overrides", () => {
  it("forces dark text on Carbon inline notifications inside the widget", () => {
    const i = scss.indexOf(".cds--inline-notification {");
    expect(i).toBeGreaterThan(-1);
    const block = scss.slice(i, i + 700);
    expect(block).toMatch(/color:\s*#161616/);
    expect(block).toContain("__title");
    expect(block).toContain("__subtitle");
    expect(block).toContain("__close-button");
  });
});
