import { afterEach, describe, expect, it } from "vitest";
import { isSseDisabled, MAX_SSE_FAILURES } from "../realtimeConfig";

describe("realtimeConfig", () => {
  afterEach(() => {
    delete window.__DE_DISABLE_SSE__;
  });

  it("keeps SSE enabled by default", () => {
    expect(isSseDisabled()).toBe(false);
  });

  it("honours the runtime override", () => {
    window.__DE_DISABLE_SSE__ = true;
    expect(isSseDisabled()).toBe(true);
    window.__DE_DISABLE_SSE__ = "false";
    expect(isSseDisabled()).toBe(false);
    window.__DE_DISABLE_SSE__ = "1";
    expect(isSseDisabled()).toBe(true);
  });

  it("gives up on SSE after a few failures", () => {
    expect(MAX_SSE_FAILURES).toBeGreaterThan(0);
    expect(MAX_SSE_FAILURES).toBeLessThanOrEqual(5);
  });
});
