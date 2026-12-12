import fs from "fs";
import path from "path";
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { MemoryRouter } from "react-router-dom";
import DigitalEmployeeWidget from "../components/DigitalEmployeeWidget";
import {
  CONNECTION_PROBE_MS,
  CONNECTION_PROBE_OFFLINE_MS,
  DigitalEmployeeProvider,
} from "../components/DigitalEmployeeContext";
import UserSessionDetailsContext from "../../../UserSessionDetailsContext";
import digitalEmployeeClient, {
  DigitalEmployeeApiError,
} from "../api/digitalEmployeeClient";

if (!Element.prototype.scrollIntoView)
  Element.prototype.scrollIntoView = () => {};

const scss = fs.readFileSync(
  path.resolve(__dirname, "..", "digitalEmployee.scss"),
  "utf8",
);
const rule = (selector) => {
  const i = scss.indexOf(`${selector} {`);
  expect(i, `rule ${selector}`).toBeGreaterThan(-1);
  return scss.slice(i, scss.indexOf("\n}\n", i));
};

const tree = (loc, authenticated = true, forceVisible = false) => (
  <IntlProvider locale={loc} messages={{}}>
    <MemoryRouter initialEntries={["/SamplePatientEntry"]}>
      <UserSessionDetailsContext.Provider
        value={{ userSessionDetails: { authenticated } }}
      >
        <DigitalEmployeeProvider>
          <DigitalEmployeeWidget forceVisible={forceVisible} />
        </DigitalEmployeeProvider>
      </UserSessionDetailsContext.Provider>
    </MemoryRouter>
  </IntlProvider>
);

const offlineError = (status = 503) =>
  new DigitalEmployeeApiError({
    status,
    code: "AGENT_UNAVAILABLE",
    isOffline: true,
  });

const HEALTH_OK = { status: "ok", llm_provider: "mock", llm_model: "mock-v1" };
const launcher = () => screen.getByTestId("de-launcher-btn");
const waitForState = (state) =>
  vi.waitFor(() =>
    expect(launcher().getAttribute("data-connection")).toBe(state),
  );

let streamOpts;
beforeEach(() => {
  localStorage.clear();
  streamOpts = null;
  vi.spyOn(
    digitalEmployeeClient,
    "subscribeNotificationStream",
  ).mockImplementation((opts) => {
    streamOpts = opts;
    return () => {};
  });
  vi.spyOn(digitalEmployeeClient, "checkHealth").mockResolvedValue(HEALTH_OK);
  vi.spyOn(digitalEmployeeClient, "getContext").mockResolvedValue({
    user_id: "1",
    login_name: "qa",
    roles: [],
    allowed_templates: [],
    templates: [],
  });
  vi.spyOn(digitalEmployeeClient, "listNotifications").mockResolvedValue({
    notifications: [],
    unread_count: 3,
    highest_unread_severity: "INFO",
  });
  vi.spyOn(digitalEmployeeClient, "getRatingStatus").mockResolvedValue({
    should_ask: false,
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("launcher: collapsed avatar thumbnail, no floating close button", () => {
  it("collapsed: avatar + unread badge; expanded: the launcher (and its badge) is gone, only the header X closes", async () => {
    render(tree("en"));
    const btn = await screen.findByTestId("de-launcher-btn");
    expect(screen.getByTestId("de-launcher-avatar").tagName).toBe("IMG");
    await vi.waitFor(() =>
      expect(screen.getByTestId("de-unread-badge").textContent).toBe("3"),
    );
    expect(btn.querySelector("svg")).toBeNull();
    expect(btn.getAttribute("aria-expanded")).toBe("false");
    expect(btn.getAttribute("aria-haspopup")).toBe("dialog");

    fireEvent.click(btn);
    expect(screen.getByTestId("de-panel")).toBeInTheDocument();
    expect(screen.queryByTestId("de-launcher-btn")).toBeNull();
    expect(document.querySelector(".de-launcher-fab")).toBeNull();
    expect(document.querySelector(".de-launcher-fab--open")).toBeNull();
    expect(screen.queryByTestId("de-unread-badge")).toBeNull();

    const close = screen.getByTestId("de-close-btn");
    expect(close.tagName).toBe("BUTTON");
    expect(close.getAttribute("type")).toBe("button");
    expect(close.getAttribute("aria-label")).toBe("Close Digital MT");
    expect(close.getAttribute("tabindex")).toBeNull(); // natively focusable
    fireEvent.click(close);
    expect(screen.queryByTestId("de-panel")).toBeNull();
    expect(screen.getByTestId("de-launcher-avatar")).toBeInTheDocument();
    expect(screen.getByTestId("de-unread-badge").textContent).toBe("3");
  });

  it("badge caps at 99+ and is absent when nothing is unread", async () => {
    digitalEmployeeClient.listNotifications.mockResolvedValue({
      notifications: [],
      unread_count: 120,
    });
    render(tree("en"));
    await vi.waitFor(() =>
      expect(screen.getByTestId("de-unread-badge").textContent).toBe("99+"),
    );
    expect(launcher().getAttribute("aria-label")).toContain(
      "99+ unread notifications",
    );
    act(() => streamOpts.onPollData({ notifications: [], unread_count: 0 }));
    expect(screen.queryByTestId("de-unread-badge")).toBeNull();
    expect(launcher().getAttribute("aria-label")).not.toMatch(/unread/);
  });

  it("styles: 112px ring button, panel sits 24px from the bottom, no --open variant left", () => {
    const fab = rule(".de-launcher-fab");
    expect(fab).toMatch(/width:\s*112px/);
    expect(fab).toMatch(/border:\s*5px solid/);
    expect(fab).toMatch(/&--online \{\s*border-color:\s*#34c759/);
    expect(fab).toMatch(/&--offline \{\s*border-color:\s*\$de-offline-grey/);
    expect(fab).toMatch(/filter:\s*grayscale\(0\.85\) brightness\(0\.82\)/);
    expect(fab).not.toContain("&--open");
    expect(scss).not.toContain("de-fab-offline-dot");
    const panel = rule(".de-panel");
    expect(panel).toMatch(/bottom:\s*24px/);
    expect(panel).not.toContain("148px");
    expect(panel).toMatch(/max-height:\s*calc\(100vh - 44px\)/);
  });
});

describe("launcher: connection ring", () => {
  it("online: green ring class and an accessible name that says connected (en / zh-TW)", async () => {
    const { rerender } = render(tree("en"));
    await screen.findByTestId("de-launcher-btn");
    await waitForState("online");
    expect(launcher().className).toContain("de-launcher-fab--online");
    expect(launcher().className).not.toContain("de-launcher-fab--offline");
    await vi.waitFor(() =>
      expect(launcher().getAttribute("aria-label")).toBe(
        "Open Digital MT · connected · 3 unread notifications",
      ),
    );
    expect(launcher().getAttribute("title")).toBe(
      launcher().getAttribute("aria-label"),
    );
    act(() => rerender(tree("zh-TW")));
    expect(launcher().getAttribute("aria-label")).toBe(
      "開啟數位醫檢師助理 · 已連線 · 3 則未讀通知",
    );
  });

  it("offline (health answers 503): grey ring class, accessible name says offline, badge keeps the last known count", async () => {
    render(tree("en"));
    await waitForState("online");
    await vi.waitFor(() =>
      expect(screen.getByTestId("de-unread-badge").textContent).toBe("3"),
    );
    // the 30 s poll fails -> offline immediately, without waiting for another API call
    act(() => streamOpts.onPollError(offlineError(503)));
    expect(launcher().getAttribute("data-connection")).toBe("offline");
    expect(launcher().className).toContain("de-launcher-fab--offline");
    expect(launcher().className).not.toContain("de-launcher-fab--online");
    expect(launcher().getAttribute("aria-label")).toBe(
      "Open Digital MT · offline · 3 unread notifications",
    );
    expect(screen.getByTestId("de-unread-badge").textContent).toBe("3");
    // a poll that works again -> back to online
    act(() => streamOpts.onPollData({ notifications: [], unread_count: 4 }));
    expect(launcher().getAttribute("data-connection")).toBe("online");
    expect(screen.getByTestId("de-unread-badge").textContent).toBe("4");
  });

  it("offline from the very first health check", async () => {
    digitalEmployeeClient.checkHealth.mockRejectedValue(offlineError(502));
    render(tree("fr"));
    await waitForState("offline");
    expect(launcher().getAttribute("aria-label")).toBe(
      "Ouvrir Digital MT · hors ligne",
    );
  });

  it("a non-connectivity error (403) does not flip the ring to offline", async () => {
    render(tree("en"));
    await waitForState("online");
    act(() =>
      streamOpts.onPollError(
        new DigitalEmployeeApiError({ status: 403, code: "RBAC_FORBIDDEN" }),
      ),
    );
    expect(launcher().getAttribute("data-connection")).toBe("online");
  });

  it("unknown until the first answer: neutral ring, no connected/offline wording", async () => {
    let resolveHealth;
    digitalEmployeeClient.checkHealth.mockReturnValue(
      new Promise((r) => {
        resolveHealth = r;
      }),
    );
    render(tree("en"));
    await screen.findByTestId("de-launcher-btn");
    expect(launcher().getAttribute("data-connection")).toBe("unknown");
    expect(launcher().className).toContain("de-launcher-fab--unknown");
    expect(launcher().getAttribute("aria-label")).toBe("Open Digital MT");
    await act(async () => resolveHealth(HEALTH_OK));
    await waitForState("online");
  });

  it("not signed in: nothing is rendered; forced visible: neutral ring and no backend calls", async () => {
    const { unmount } = render(tree("en", false));
    expect(screen.queryByTestId("de-launcher-btn")).toBeNull();
    unmount();
    render(tree("en", false, true));
    expect(launcher().getAttribute("data-connection")).toBe("unknown");
    expect(launcher().getAttribute("aria-label")).toBe("Open Digital MT");
    expect(digitalEmployeeClient.checkHealth).not.toHaveBeenCalled();
  });

  it("offline colour is one grey: launcher ring, header dot and banner accent use the same variable; no orange left", () => {
    expect(scss).toMatch(/^\$de-offline-grey:\s*#8e8e93;$/m);
    const dot = rule(".de-status-dot");
    expect(dot).toMatch(
      /&--offline \{\s*background-color:\s*\$de-offline-grey;/,
    );
    expect(dot).toMatch(/&--online \{\s*background-color:\s*#34c759/);
    expect(rule(".de-launcher-fab")).toMatch(
      /&--offline \{\s*border-color:\s*\$de-offline-grey;/,
    );
    expect(rule(".de-offline-banner")).toMatch(
      /border-bottom:\s*1px solid \$de-offline-grey/,
    );
    // the literal grey is written once (the variable); the old orange dot colour is gone
    expect(scss.match(/#8e8e93/gi)).toHaveLength(1);
    expect(scss).not.toMatch(/#ff9f0a|255,\s*159,\s*10/i);
  });

  it("header dot has an accessible name (not colour only) that follows the state", async () => {
    render(tree("en"));
    await waitForState("online");
    fireEvent.click(launcher());
    const dot = screen.getByTestId("de-status-dot");
    expect(dot.getAttribute("role")).toBe("img");
    expect(dot.getAttribute("aria-label")).toBe("Online");
    expect(dot.className).toContain("de-status-dot--online");
    act(() => streamOpts.onPollError(offlineError(503)));
    expect(dot.getAttribute("aria-label")).toBe("Offline");
    expect(dot.getAttribute("title")).toBe("Offline");
    expect(dot.className).toContain("de-status-dot--offline");
    expect(dot.className).not.toContain("de-status-dot--online");
  });

  it("header dot and launcher ring share the same state", async () => {
    render(tree("en"));
    await waitForState("online");
    act(() => streamOpts.onPollError(offlineError(504)));
    fireEvent.click(launcher());
    const panel = screen.getByTestId("de-panel");
    expect(panel.querySelector(".de-status-dot--offline")).not.toBeNull();
    expect(screen.getByTestId("de-offline-banner")).toBeInTheDocument();
    // "retry" succeeds (health is mocked ok) -> dot online, and after closing the ring is online too
    fireEvent.click(screen.getByTestId("de-retry-btn"));
    await vi.waitFor(() =>
      expect(panel.querySelector(".de-status-dot--online")).not.toBeNull(),
    );
    fireEvent.click(screen.getByTestId("de-close-btn"));
    expect(launcher().getAttribute("data-connection")).toBe("online");
  });

  it("severity outline is independent of the connection ring", async () => {
    digitalEmployeeClient.listNotifications.mockResolvedValue({
      notifications: [],
      unread_count: 2,
      highest_unread_severity: "CRITICAL",
    });
    render(tree("en"));
    await waitForState("online");
    await vi.waitFor(() =>
      expect(launcher().className).toContain("de-launcher-fab--critical"),
    );
    expect(launcher().className).toContain("de-launcher-fab--online");
    act(() => streamOpts.onPollError(offlineError()));
    expect(launcher().className).toContain("de-launcher-fab--critical");
    expect(launcher().className).toContain("de-launcher-fab--offline");
    // outline is drawn outside the ring behind a white gap
    const fab = rule(".de-launcher-fab");
    expect(fab).toMatch(
      /&--critical \{\s*box-shadow:\s*0 0 0 3px #ffffff,\s*0 0 0 6px #da1e28/,
    );
  });
});

describe("launcher: heartbeat keeps a collapsed, idle widget up to date", () => {
  it("probes /health every 30s (every 10s while offline): ok -> 503 -> ok flips online -> offline -> online", async () => {
    vi.useFakeTimers();
    render(tree("en"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(launcher().getAttribute("data-connection")).toBe("online");
    const calls0 = digitalEmployeeClient.checkHealth.mock.calls.length;

    digitalEmployeeClient.checkHealth.mockRejectedValue(offlineError(503));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CONNECTION_PROBE_MS + 10);
    });
    expect(digitalEmployeeClient.checkHealth.mock.calls.length).toBe(
      calls0 + 1,
    );
    expect(launcher().getAttribute("data-connection")).toBe("offline");

    // still unreachable: re-checked on the short interval
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CONNECTION_PROBE_OFFLINE_MS + 10);
    });
    expect(digitalEmployeeClient.checkHealth.mock.calls.length).toBe(
      calls0 + 2,
    );
    expect(launcher().getAttribute("data-connection")).toBe("offline");

    digitalEmployeeClient.checkHealth.mockResolvedValue(HEALTH_OK);
    const lists0 = digitalEmployeeClient.listNotifications.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CONNECTION_PROBE_OFFLINE_MS + 10);
    });
    expect(launcher().getAttribute("data-connection")).toBe("online");
    // coming back online refreshes the badge
    expect(
      digitalEmployeeClient.listNotifications.mock.calls.length,
    ).toBeGreaterThan(lists0);
    // connected again: back to the long interval
    const calls1 = digitalEmployeeClient.checkHealth.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CONNECTION_PROBE_OFFLINE_MS + 10);
    });
    expect(digitalEmployeeClient.checkHealth.mock.calls.length).toBe(calls1);
  });

  it("does not probe while the tab is hidden and probes at once when it becomes visible", async () => {
    vi.useFakeTimers();
    render(tree("en"));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    const calls0 = digitalEmployeeClient.checkHealth.mock.calls.length;
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CONNECTION_PROBE_MS * 3);
    });
    expect(digitalEmployeeClient.checkHealth.mock.calls.length).toBe(calls0);
    hidden.mockReturnValue(false);
    digitalEmployeeClient.checkHealth.mockRejectedValue(offlineError(503));
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await vi.advanceTimersByTimeAsync(10);
    });
    expect(digitalEmployeeClient.checkHealth.mock.calls.length).toBe(
      calls0 + 1,
    );
    expect(launcher().getAttribute("data-connection")).toBe("offline");
  });

  it("client: a failed poll is reported through onPollError and polling goes on", async () => {
    vi.useFakeTimers();
    digitalEmployeeClient.subscribeNotificationStream.mockRestore();
    window.__DE_DISABLE_SSE__ = true;
    try {
      const err = offlineError(503);
      digitalEmployeeClient.listNotifications
        .mockRejectedValueOnce(err)
        .mockResolvedValue({ notifications: [], unread_count: 1 });
      const onPollError = vi.fn();
      const onPollData = vi.fn();
      const stop = digitalEmployeeClient.subscribeNotificationStream({
        onPollError,
        onPollData,
        pollIntervalMs: 1000,
      });
      await vi.advanceTimersByTimeAsync(1001);
      expect(onPollError).toHaveBeenCalledWith(err);
      expect(onPollData).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1001);
      expect(onPollData).toHaveBeenCalledTimes(1);
      stop();
    } finally {
      delete window.__DE_DISABLE_SSE__;
    }
  });
});

describe("launcher: keyboard and focus", () => {
  it("opening moves focus into the panel (chat input); closing with the header X returns it to the launcher", async () => {
    render(tree("en"));
    const btn = await screen.findByTestId("de-launcher-btn");
    btn.focus();
    fireEvent.click(btn);
    const panel = screen.getByTestId("de-panel");
    expect(panel.getAttribute("role")).toBe("dialog");
    expect(panel.getAttribute("aria-label")).toBe("Digital MT");
    expect(panel.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(screen.getByTestId("de-chat-input"));
    fireEvent.click(screen.getByTestId("de-close-btn"));
    expect(document.activeElement).toBe(launcher());
  });

  it("Esc inside the panel closes it and returns focus to the launcher", async () => {
    render(tree("en"));
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    fireEvent.keyDown(screen.getByTestId("de-chat-input"), { key: "Escape" });
    expect(screen.queryByTestId("de-panel")).toBeNull();
    expect(document.activeElement).toBe(launcher());
  });

  it("Esc with the Aa menu open only closes the menu; a second Esc closes the panel", async () => {
    render(tree("en"));
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    const aa = screen.getByTestId("de-fontsize-btn");
    fireEvent.click(aa);
    expect(screen.getByTestId("de-fontsize-menu")).toBeInTheDocument();
    fireEvent.keyDown(aa, { key: "Escape" });
    expect(screen.queryByTestId("de-fontsize-menu")).toBeNull();
    expect(screen.getByTestId("de-panel")).toBeInTheDocument();
    fireEvent.keyDown(aa, { key: "Escape" });
    expect(screen.queryByTestId("de-panel")).toBeNull();
  });

  it("Esc that cancels an IME composition does not close the panel; Esc outside the panel does nothing", async () => {
    render(tree("zh-TW"));
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    fireEvent.keyDown(screen.getByTestId("de-chat-input"), {
      key: "Escape",
      isComposing: true,
    });
    expect(screen.getByTestId("de-panel")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByTestId("de-chat-input"), {
      key: "Escape",
      keyCode: 229,
    });
    expect(screen.getByTestId("de-panel")).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.getByTestId("de-panel")).toBeInTheDocument();
  });

  it("the launcher is a real button: Enter / Space activation comes from the browser, no key handler needed", async () => {
    render(tree("en"));
    const btn = await screen.findByTestId("de-launcher-btn");
    expect(btn.tagName).toBe("BUTTON");
    expect(btn.getAttribute("type")).toBe("button");
    expect(btn.hasAttribute("disabled")).toBe(false);
  });
});
