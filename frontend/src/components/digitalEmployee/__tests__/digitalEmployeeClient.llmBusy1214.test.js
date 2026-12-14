import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import digitalEmployeeClient, {
  isAssistantReady,
} from "../api/digitalEmployeeClient";

// medgemma-switch 1214: LLM_BUSY is a chat message, not "service offline"; GET /health assistant_ready=false is offline
const jsonResponse = (status, body) => ({
  ok: status < 400,
  status,
  headers: {
    get: (k) => (k.toLowerCase() === "content-type" ? "application/json" : ""),
  },
  json: async () => body,
  text: async () => JSON.stringify(body),
});

const errorBody = (code, message, localized) => ({
  error: {
    code,
    message,
    localized_message: localized,
    request_id: "req_syn",
  },
});

describe("digitalEmployeeClient LLM_BUSY / assistant_ready", () => {
  beforeEach(() => {
    window.__OE_DE_API_BASE__ = "http://x/rest/digital-employee";
  });
  afterEach(() => {
    delete window.__OE_DE_API_BASE__;
    vi.restoreAllMocks();
  });

  it("LLM_BUSY (503) keeps the localized message and is not offline", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(
        503,
        errorBody(
          "LLM_BUSY",
          "The assistant is busy with another request. Please wait a few seconds and try again.",
          "目前有其他人正在使用助理，請稍候幾秒再試一次。",
        ),
      ),
    );
    const err = await digitalEmployeeClient
      .sendChat({ message: "hi", locale: "zh-TW" })
      .catch((e) => e);
    expect(err.code).toBe("LLM_BUSY");
    expect(err.status).toBe(503);
    expect(err.isOffline).toBe(false);
    expect(err.localizedMessage).toBe(
      "目前有其他人正在使用助理，請稍候幾秒再試一次。",
    );
    expect(err.message).toMatch(/busy/);
  });

  it("LLM_UNAVAILABLE (503) is still offline", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      jsonResponse(
        503,
        errorBody(
          "LLM_UNAVAILABLE",
          "The language model service is unavailable.",
          "無法連線至語言模型服務，請稍後再試。",
        ),
      ),
    );
    const err = await digitalEmployeeClient
      .sendChat({ message: "hi", locale: "en" })
      .catch((e) => e);
    expect(err.code).toBe("LLM_UNAVAILABLE");
    expect(err.isOffline).toBe(true);
    expect(err.localizedMessage).toBe("無法連線至語言模型服務，請稍後再試。");
  });

  it("isAssistantReady: only an explicit false is not ready", () => {
    expect(isAssistantReady({ assistant_ready: true })).toBe(true);
    expect(isAssistantReady({ assistant_ready: false })).toBe(false);
    expect(isAssistantReady({ status: "ok" })).toBe(true);
    expect(isAssistantReady(null)).toBe(true);
  });
});
