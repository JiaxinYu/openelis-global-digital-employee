// 部署包 digital-mt-rename-pkg/snippet.html 的執行期改名 script，搭配「改名前」的舊字串渲染真實 widget。
// 模擬線上舊 chunk：把 messages 還原成舊名稱（Digital Employee / 數位員工），再執行注入 script，驗證 widget 內看不到舊名。
import React from "react";
import fs from "fs";
import path from "path";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  render,
  screen,
  fireEvent,
  cleanup,
  act,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import DigitalEmployeeWidget from "../../../frontend/src/components/digitalEmployee/components/DigitalEmployeeWidget";
import { DigitalEmployeeProvider } from "../../../frontend/src/components/digitalEmployee/components/DigitalEmployeeContext";
import UserSessionDetailsContext from "../../../frontend/src/UserSessionDetailsContext";
import { DIGITAL_EMPLOYEE_MESSAGES } from "../../../frontend/src/components/digitalEmployee/i18n/messages";
import digitalEmployeeClient from "../../../frontend/src/components/digitalEmployee/api/digitalEmployeeClient";

const waitFor = vi.waitFor;
if (!Element.prototype.scrollIntoView)
  Element.prototype.scrollIntoView = () => {};

const SNIPPET = path.resolve(
  __dirname,
  "../../../deploy/trial-macmini/digital-mt-rename-pkg/snippet.html",
);
const code = fs
  .readFileSync(SNIPPET, "utf8")
  .match(/<script[^>]*>([\s\S]*?)<\/script>/)[1];

const OLD = {
  en: {
    "digitalEmployee.title": "Digital Employee",
    "digitalEmployee.launcher.ariaLabel": "Open Digital Employee Assistant",
    "digitalEmployee.launcher.closeAriaLabel":
      "Close Digital Employee Assistant",
    "digitalEmployee.offline.title": "Digital Employee service is offline",
  },
  "zh-TW": {
    "digitalEmployee.title": "數位員工",
    "digitalEmployee.launcher.ariaLabel": "開啟數位員工助理",
    "digitalEmployee.launcher.closeAriaLabel": "收合數位員工助理",
    "digitalEmployee.offline.title": "數位員工服務目前離線",
    "digitalEmployee.chat.welcomeTitle": "今天需要數位員工協助什麼？",
  },
};
const OLD_RE = /Digital Employee|數位員工/;
const saved = {};
const flush = () => new Promise((r) => setTimeout(r, 0)); // MutationObserver 為 microtask，保險多等一輪

function mount() {
  return render(
    <MemoryRouter initialEntries={["/SamplePatientEntry"]}>
      <UserSessionDetailsContext.Provider
        value={{ userSessionDetails: { authenticated: true } }}
      >
        <DigitalEmployeeProvider>
          <DigitalEmployeeWidget />
        </DigitalEmployeeProvider>
      </UserSessionDetailsContext.Provider>
    </MemoryRouter>,
  );
}
// widget 內所有可見文字 + aria-label/title/placeholder/alt（排除使用者訊息泡泡與輸入框 value）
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

describe("digital-mt-rename snippet + real widget rendered with OLD strings", () => {
  beforeEach(() => {
    for (const loc of Object.keys(OLD)) {
      saved[loc] = {};
      for (const k of Object.keys(OLD[loc])) {
        saved[loc][k] = DIGITAL_EMPLOYEE_MESSAGES[loc][k];
        DIGITAL_EMPLOYEE_MESSAGES[loc][k] = OLD[loc][k];
      }
    }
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
    vi.spyOn(digitalEmployeeClient, "sendChat").mockResolvedValue({
      conversation_id: "c1",
      message_id: "m1",
      content:
        "您好！我是 OpenELIS 數位員工。 Hello! I am the OpenELIS Digital Employee.",
      links: [],
    });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
    for (const loc of Object.keys(saved))
      Object.assign(DIGITAL_EMPLOYEE_MESSAGES[loc], saved[loc]);
  });

  it("sanity: without the snippet the old names are visible (test harness is meaningful)", async () => {
    mount();
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    expect(widgetStrings().some((s) => OLD_RE.test(s))).toBe(true);
  });

  it("en + zh-TW: title / launcher aria-label / panel aria-label / welcome text / assistant reply are renamed; user bubble & input value untouched", async () => {
    window.eval(code); // 先注入（同線上：script 在 head、widget 之後才掛載）
    mount();
    const launcher = await screen.findByTestId("de-launcher-btn");
    await waitFor(() =>
      expect(launcher.getAttribute("aria-label")).toMatch(
        /^Open Digital MT( · |$)/,
      ),
    );
    fireEvent.click(launcher);
    const panel = screen.getByTestId("de-panel");
    await waitFor(() =>
      expect(panel.getAttribute("aria-label")).toBe("Digital MT"),
    );
    expect(panel.querySelector(".de-header-title").textContent).toBe(
      "Digital MT",
    );
    await waitFor(() =>
      expect(
        screen.getByTestId("de-close-btn").getAttribute("aria-label"),
      ).toBe("Close Digital MT"),
    );

    // 使用者輸入：輸入框 value 與送出後的使用者泡泡都不改；助理回覆要改
    const typed = "請問數位員工與 Digital Employee 差在哪？";
    fireEvent.change(screen.getByTestId("de-chat-input"), {
      target: { value: typed },
    });
    expect(screen.getByTestId("de-chat-input").value).toBe(typed);
    await flush();
    expect(screen.getByTestId("de-chat-input").value).toBe(typed);
    fireEvent.click(screen.getByTestId("de-chat-send"));
    await waitFor(() =>
      expect(
        document.querySelector(".de-msg--assistant .de-msg-bubble").textContent,
      ).toContain("數位醫檢師"),
    );
    expect(
      document.querySelector(".de-msg--user .de-msg-user-text").textContent,
    ).toBe(typed);
    const reply = document.querySelector(
      ".de-msg--assistant .de-msg-bubble",
    ).textContent;
    expect(reply).toContain("OpenELIS 數位醫檢師");
    expect(reply).toContain("OpenELIS Digital MT");
    expect(reply).not.toMatch(OLD_RE);

    // OpenELIS 切換到 zh-TW（widget 無自己的語言按鈕；跟隨 localStorage "locale" + storage 事件）
    expect(screen.queryByTestId("de-lang-toggle")).toBeNull();
    act(() => {
      localStorage.setItem("locale", "zh-TW");
      window.dispatchEvent(
        new StorageEvent("storage", { key: "locale", newValue: "zh-TW" }),
      );
    });
    await waitFor(() =>
      expect(panel.getAttribute("aria-label")).toBe("數位醫檢師"),
    );
    expect(panel.querySelector(".de-header-title").textContent).toBe(
      "數位醫檢師",
    );
    await waitFor(() =>
      expect(
        screen.getByTestId("de-close-btn").getAttribute("aria-label"),
      ).toBe("收合數位醫檢師助理"),
    );
    // 使用者泡泡仍保持原文
    expect(
      document.querySelector(".de-msg--user .de-msg-user-text").textContent,
    ).toBe(typed);
    // widget 內（排除使用者泡泡）沒有舊名
    document.querySelectorAll(".de-msg--user").forEach((e) => e.remove());
    expect(widgetStrings().filter((s) => OLD_RE.test(s))).toEqual([]);
  });

  it("zh-TW welcome text and offline banner; widget-external content untouched; no 'Digital MT Assistant'", async () => {
    window.eval(code);
    const outside = document.createElement("p");
    outside.id = "outside";
    outside.setAttribute("title", "數位員工");
    outside.textContent = "數位員工 Digital Employee";
    document.body.appendChild(outside);
    localStorage.setItem("locale", "zh-TW");
    mount();
    const launcher = await screen.findByTestId("de-launcher-btn");
    await waitFor(() =>
      expect(launcher.getAttribute("aria-label")).toMatch(
        /^開啟數位醫檢師助理( · |$)/,
      ),
    );
    fireEvent.click(launcher);
    await waitFor(() =>
      expect(screen.getByTestId("de-panel").textContent).toContain(
        "今天需要數位醫檢師協助什麼？",
      ),
    );
    expect(widgetStrings().filter((s) => OLD_RE.test(s))).toEqual([]);
    expect(document.querySelector(".de-widget-root").textContent).not.toContain(
      "Digital MT Assistant",
    );
    const o = document.getElementById("outside");
    expect(o.textContent).toBe("數位員工 Digital Employee");
    expect(o.getAttribute("title")).toBe("數位員工");
    o.remove();
  });
});
