import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import digitalEmployeeClient from "../api/digitalEmployeeClient";

const jsonResponse = (status, body) => ({
  ok: status < 400,
  status,
  headers: {
    get: (k) => (k.toLowerCase() === "content-type" ? "application/json" : ""),
  },
  json: async () => body,
});

describe("digitalEmployeeClient weekly rating", () => {
  beforeEach(() => {
    window.__OE_DE_API_BASE__ = "http://x/rest/digital-employee";
  });
  afterEach(() => {
    delete window.__OE_DE_API_BASE__;
    vi.restoreAllMocks();
  });

  it("GET /rating/status", async () => {
    const f = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(
        jsonResponse(200, { should_ask: true, week: "2026-W50" }),
      );
    const r = await digitalEmployeeClient.getRatingStatus("en");
    expect(r.should_ask).toBe(true);
    expect(f.mock.calls[0][0]).toBe(
      "http://x/rest/digital-employee/rating/status",
    );
    expect(f.mock.calls[0][1].method).toBe("GET");
  });

  it("POST /rating/submit sends stars and comment; skip posts to /rating/skip", async () => {
    const f = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(jsonResponse(200, { recorded: true }));
    await digitalEmployeeClient.submitRating(
      { stars: 3, comment: "good" },
      "zh-TW",
    );
    expect(f.mock.calls[0][0]).toMatch(/\/rating\/submit$/);
    expect(JSON.parse(f.mock.calls[0][1].body)).toEqual({
      stars: 3,
      comment: "good",
    });
    await digitalEmployeeClient.skipRating("en");
    expect(f.mock.calls[1][0]).toMatch(/\/rating\/skip$/);
    expect(f.mock.calls[1][1].method).toBe("POST");
  });

  it("a rejected comment surfaces as a 400 error with the localized message", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(400, {
        error: {
          code: "RATING_COMMENT_REJECTED",
          message: "m",
          localized_message: "未儲存",
        },
      }),
    );
    await expect(
      digitalEmployeeClient.submitRating({ stars: 1, comment: "x" }),
    ).rejects.toMatchObject({
      status: 400,
      code: "RATING_COMMENT_REJECTED",
      localizedMessage: "未儲存",
    });
  });
});
