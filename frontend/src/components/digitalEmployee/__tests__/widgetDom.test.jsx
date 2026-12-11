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
import { DigitalEmployeeProvider } from "../components/DigitalEmployeeContext";
import UserSessionDetailsContext from "../../../UserSessionDetailsContext";
import digitalEmployeeClient from "../api/digitalEmployeeClient";

if (!Element.prototype.scrollIntoView)
  Element.prototype.scrollIntoView = () => {};
const LEGACY =
  /Digital Employee|數位員工|Digital Lab Technologist|OpenELIS Clinical Assistant|OpenELIS 臨床檢驗助理|Clinical Assistant|臨床檢驗助理/i;

const widgetStrings = () => {
  const root = document.querySelector(".de-widget-root");
  const out = [root.textContent];
  root
    .querySelectorAll("[aria-label],[title],[placeholder],[alt]")
    .forEach((e) => {
      for (const a of ["aria-label", "title", "placeholder", "alt"])
        if (e.getAttribute(a)) out.push(e.getAttribute(a));
    });
  return out;
};

describe("real widget DOM (no rename injection): name, no subtitle, no legacy names", () => {
  beforeEach(() => {
    vi.spyOn(
      digitalEmployeeClient,
      "subscribeNotificationStream",
    ).mockReturnValue(() => {});
    vi.spyOn(digitalEmployeeClient, "checkHealth").mockResolvedValue({
      status: "ok",
      llm_provider: "mock",
      llm_model: "mock-v1",
      privacy_mode: "dev_hybrid",
    });
    vi.spyOn(digitalEmployeeClient, "getContext").mockResolvedValue({
      user_id: "1",
      login_name: "qa",
      roles: [],
      allowed_templates: [],
      templates: [],
    });
    vi.spyOn(digitalEmployeeClient, "listNotifications").mockResolvedValue({
      notifications: [],
    });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("en then zh-TW", async () => {
    const tree = (loc) => (
      <IntlProvider locale={loc} messages={{}}>
        <MemoryRouter initialEntries={["/SamplePatientEntry"]}>
          <UserSessionDetailsContext.Provider
            value={{ userSessionDetails: { authenticated: true } }}
          >
            <DigitalEmployeeProvider>
              <DigitalEmployeeWidget />
            </DigitalEmployeeProvider>
          </UserSessionDetailsContext.Provider>
        </MemoryRouter>
      </IntlProvider>
    );
    const { rerender } = render(tree("en"));
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    const panel = screen.getByTestId("de-panel");
    const header = () => panel.querySelector(".de-panel-header");
    expect(header().querySelector(".de-header-title").textContent).toBe(
      "Digital MT",
    );
    expect(header().querySelector(".de-header-subtitle")).toBeNull();
    widgetStrings().forEach((s) => expect(s).not.toMatch(LEGACY));
    expect(screen.queryByTestId("de-lang-toggle")).toBeNull();
    act(() => rerender(tree("zh-TW")));
    await vi.waitFor(() =>
      expect(header().querySelector(".de-header-title").textContent).toBe(
        "數位醫檢師",
      ),
    );
    expect(header().querySelector(".de-header-subtitle")).toBeNull();
    widgetStrings().forEach((s) => expect(s).not.toMatch(LEGACY));
  });
});
