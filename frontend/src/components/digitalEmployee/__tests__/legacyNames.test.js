import fs from "fs";
import path from "path";
import { describe, expect, it } from "vitest";
import { DIGITAL_EMPLOYEE_MESSAGES } from "../i18n/messages";

// Old assistant names and the removed header subtitle must not appear in ANY user-visible string.
// (i18n KEYS like "digitalEmployee.title" and CSS classes are identifiers, not names.)
const LEGACY = [
  "Digital Employee",
  "數位員工",
  "Digital Lab Technologist",
  "OpenELIS Clinical Assistant",
  "OpenELIS 臨床檢驗助理",
  "Clinical Assistant",
  "臨床檢驗助理",
];
const DIR = path.resolve(__dirname, "..");

describe("assistant name = 數位醫檢師 / Digital MT", () => {
  it("uses the new name as the widget title in both locales", () => {
    expect(DIGITAL_EMPLOYEE_MESSAGES.en["digitalEmployee.title"]).toBe(
      "Digital MT",
    );
    expect(DIGITAL_EMPLOYEE_MESSAGES["zh-TW"]["digitalEmployee.title"]).toBe(
      "數位醫檢師",
    );
  });

  it("has no legacy name in any message value (all locales)", () => {
    for (const [loc, msgs] of Object.entries(DIGITAL_EMPLOYEE_MESSAGES)) {
      for (const [key, value] of Object.entries(msgs)) {
        for (const old of LEGACY) {
          expect(
            String(value).toLowerCase().includes(old.toLowerCase()),
            `${loc} ${key} contains legacy "${old}"`,
          ).toBe(false);
        }
      }
    }
  });

  it("weekly rating question carries the new name", () => {
    expect(DIGITAL_EMPLOYEE_MESSAGES.en["digitalEmployee.rating.question"]).toBe(
      "How would you rate Digital MT's overall performance this week?",
    );
    expect(
      DIGITAL_EMPLOYEE_MESSAGES["zh-TW"]["digitalEmployee.rating.question"],
    ).toBe("你對數位醫檢師本週整體表現的評價？");
  });
});

describe("no header subtitle", () => {
  it("has no subtitle message key and no subtitle text anywhere in the widget components", () => {
    for (const msgs of Object.values(DIGITAL_EMPLOYEE_MESSAGES)) {
      expect(Object.keys(msgs)).not.toContain("digitalEmployee.subtitle");
    }
    const files = fs
      .readdirSync(path.join(DIR, "components"))
      .filter((f) => f.endsWith(".jsx"))
      .map((f) => path.join(DIR, "components", f));
    for (const f of files) {
      const src = fs.readFileSync(f, "utf8");
      for (const s of ["Clinical Assistant", "臨床檢驗助理"]) {
        expect(src.includes(s), `${path.basename(f)} contains "${s}"`).toBe(
          false,
        );
      }
      expect(src).not.toContain("de-header-subtitle");
    }
  });
});
