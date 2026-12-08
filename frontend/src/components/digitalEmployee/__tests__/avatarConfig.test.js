import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_DE_AVATAR_URL,
  getDigitalEmployeeAvatarUrl,
} from "../avatarConfig";

describe("digital employee avatar configuration", () => {
  afterEach(() => {
    delete window.__DE_AVATAR_URL__;
    vi.unstubAllEnvs();
  });

  it("uses the bundled default avatar when nothing is configured", () => {
    expect(getDigitalEmployeeAvatarUrl()).toBe(DEFAULT_DE_AVATAR_URL);
    expect(DEFAULT_DE_AVATAR_URL).toMatch(/digital-employee-avatar.*\.png/);
  });

  it("lets a runtime window.__DE_AVATAR_URL__ override the default", () => {
    window.__DE_AVATAR_URL__ = "  /custom/avatar.png ";
    expect(getDigitalEmployeeAvatarUrl()).toBe("/custom/avatar.png");
  });

  it("lets the build-time VITE_DE_AVATAR_URL override the default", () => {
    vi.stubEnv("VITE_DE_AVATAR_URL", "/build/avatar.webp");
    expect(getDigitalEmployeeAvatarUrl()).toBe("/build/avatar.webp");
  });

  it("prefers the runtime override over the build-time one", () => {
    vi.stubEnv("VITE_DE_AVATAR_URL", "/build/avatar.webp");
    window.__DE_AVATAR_URL__ = "/runtime/avatar.png";
    expect(getDigitalEmployeeAvatarUrl()).toBe("/runtime/avatar.png");
  });

  it("ignores blank overrides", () => {
    window.__DE_AVATAR_URL__ = "   ";
    vi.stubEnv("VITE_DE_AVATAR_URL", "");
    expect(getDigitalEmployeeAvatarUrl()).toBe(DEFAULT_DE_AVATAR_URL);
  });
});
