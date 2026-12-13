// hide-model 1212: the settings card never shows the model / vendor / privacy
// mode to ordinary users; administrators get them from the admin endpoint.
import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { MemoryRouter } from "react-router-dom";
import UserSessionDetailsContext from "../../../UserSessionDetailsContext";
import digitalEmployeeClient from "../api/digitalEmployeeClient";
import { DigitalEmployeeProvider } from "../components/DigitalEmployeeContext";
import DigitalEmployeeWidget from "../components/DigitalEmployeeWidget";
import { DIGITAL_EMPLOYEE_MESSAGES as digitalEmployeeMessages } from "../i18n/messages";
import fs from "fs";
import path from "path";

const SECRET_MODEL = "gpt-6-luna-syn";

const mount = (loc, ctx, health) => {
  vi.spyOn(
    digitalEmployeeClient,
    "subscribeNotificationStream",
  ).mockReturnValue(() => {});
  // a server that (wrongly) still sends the old fields must not make the UI show them
  vi.spyOn(digitalEmployeeClient, "checkHealth").mockResolvedValue(
    health || {
      status: "ok",
      assistant_ready: true,
      llm_provider: "azure_openai",
      llm_model: SECRET_MODEL,
      privacy_mode: "dev_hybrid",
    },
  );
  vi.spyOn(digitalEmployeeClient, "getContext").mockResolvedValue({
    user_id: "1",
    login_name: "qa",
    roles: ["Reception", "Results"],
    allowed_templates: [],
    templates: [],
    llm_provider: "azure_openai",
    privacy_mode: "dev_hybrid",
    ...ctx,
  });
  vi.spyOn(digitalEmployeeClient, "listNotifications").mockResolvedValue({
    notifications: [],
  });
  vi.spyOn(digitalEmployeeClient, "listAuditLogs").mockResolvedValue({
    audit_logs: [],
    scope: "SELF",
  });
  vi.spyOn(digitalEmployeeClient, "listWebhooks").mockResolvedValue({
    webhooks: [],
  });
  return render(
    <IntlProvider locale={loc} messages={{}}>
      <MemoryRouter initialEntries={["/Dashboard"]}>
        <UserSessionDetailsContext.Provider
          value={{ userSessionDetails: { authenticated: true } }}
        >
          <DigitalEmployeeProvider>
            <DigitalEmployeeWidget />
          </DigitalEmployeeProvider>
        </UserSessionDetailsContext.Provider>
      </MemoryRouter>
    </IntlProvider>,
  );
};

const openSettings = async () => {
  fireEvent.click(await screen.findByTestId("de-launcher-btn"));
  fireEvent.click(await screen.findByTestId("de-tab-settings"));
  return screen.findByTestId("de-settings-tab");
};

describe("settings card: runtime information", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("ordinary user (zh-TW): only 'AI 助理：已連線' and roles; no model, vendor or privacy mode; admin endpoint never called", async () => {
    const runtime = vi.spyOn(digitalEmployeeClient, "getAssistantRuntime");
    mount("zh-TW", { can_view_runtime_info: false });
    const tab = await openSettings();
    expect(await screen.findByText("已連線")).toBe(
      screen.getByTestId("de-assistant-status"),
    );
    expect(tab).toHaveTextContent("AI 助理");
    expect(tab).toHaveTextContent("Reception");
    const text = tab.textContent;
    for (const leak of [
      SECRET_MODEL,
      "azure_openai",
      "mock",
      "LLM",
      "模型",
      "供應商",
      "隱私安全模式",
      "混合模式",
      "dev_hybrid",
    ]) {
      expect(text).not.toContain(leak);
    }
    expect(screen.queryByTestId("de-admin-runtime")).toBeNull();
    expect(runtime).not.toHaveBeenCalled();
  });

  it("ordinary user (en): 'AI Assistant: Connected'", async () => {
    mount("en", {});
    const tab = await openSettings();
    expect(await screen.findByText("Connected")).toBe(
      screen.getByTestId("de-assistant-status"),
    );
    expect(tab.textContent).not.toMatch(/LLM|Privacy Mode|azure|gpt/i);
  });

  it("administrator: the admin section shows provider, model and privacy mode from the admin endpoint", async () => {
    const runtime = vi
      .spyOn(digitalEmployeeClient, "getAssistantRuntime")
      .mockResolvedValue({
        llm_provider: "azure_openai",
        llm_model: SECRET_MODEL,
        privacy_mode: "dev_hybrid",
      });
    mount("zh-TW", {
      roles: ["Global Administrator"],
      can_view_runtime_info: true,
    });
    await openSettings();
    const box = await screen.findByTestId("de-admin-runtime");
    expect(runtime).toHaveBeenCalled();
    expect(box).toHaveTextContent("系統管理員資訊（僅管理員可見）");
    expect(box).toHaveTextContent("azure_openai");
    expect(box).toHaveTextContent(SECRET_MODEL);
    expect(box).toHaveTextContent("混合模式（PHI 去識別化）");
  });

  it("administrator flag but the endpoint refuses (403): nothing extra is shown", async () => {
    vi.spyOn(digitalEmployeeClient, "getAssistantRuntime").mockRejectedValue(
      new Error("403"),
    );
    mount("en", { can_view_runtime_info: true });
    const tab = await openSettings();
    await new Promise((r) => setTimeout(r, 30));
    expect(digitalEmployeeClient.getAssistantRuntime).toHaveBeenCalled();
    expect(screen.queryByTestId("de-admin-runtime")).toBeNull();
    expect(tab.textContent).not.toContain(SECRET_MODEL);
  });

  it("every locale file has the new keys; widget source no longer reads the removed API fields", () => {
    for (const loc of Object.keys(digitalEmployeeMessages)) {
      for (const k of [
        "assistant",
        "assistantConnected",
        "assistantOffline",
        "adminRuntimeTitle",
      ]) {
        expect(
          digitalEmployeeMessages[loc][`digitalEmployee.settings.${k}`],
          `${loc}:${k}`,
        ).toBeTruthy();
      }
    }
    const src = fs.readFileSync(
      path.resolve(__dirname, "../components/DigitalEmployeeWidget.jsx"),
      "utf8",
    );
    expect(src).not.toMatch(/health\?\.llm_|agentContext\?\.llm_provider/);
    expect(src).not.toMatch(
      /agentContext\?\.privacy_mode|health\?\.privacy_mode/,
    );
    expect(src).not.toContain('"mock"');
  });
});
