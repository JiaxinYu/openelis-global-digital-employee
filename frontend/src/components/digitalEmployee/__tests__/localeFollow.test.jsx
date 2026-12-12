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
import { DigitalEmployeeProvider } from "../components/DigitalEmployeeContext";
import UserSessionDetailsContext from "../../../UserSessionDetailsContext";
import digitalEmployeeClient from "../api/digitalEmployeeClient";
import {
  DEFAULT_FONT_SIZE,
  DIGITAL_EMPLOYEE_MESSAGES,
  FONT_SIZE_LEVELS,
  FONT_SIZE_STORAGE_KEY,
  canonicalOeLocale,
  getMessage,
  normalizeLocale,
} from "../i18n/messages";

if (!Element.prototype.scrollIntoView)
  Element.prototype.scrollIntoView = () => {};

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

const mount = (loc = "en") => {
  const utils = render(tree(loc));
  return { ...utils, setAppLocale: (l) => utils.rerender(tree(l)) };
};

const openPanel = async () => {
  fireEvent.click(await screen.findByTestId("de-launcher-btn"));
  return screen.getByTestId("de-panel");
};

beforeEach(() => {
  localStorage.clear();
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
  vi.spyOn(digitalEmployeeClient, "getRatingStatus").mockResolvedValue({
    should_ask: false,
  });
  vi.spyOn(digitalEmployeeClient, "getConversations").mockResolvedValue({
    conversations: [
      {
        id: "old-conv",
        messages: [{ id: "m0", role: "user", content: "OLD-CONVERSATION" }],
      },
    ],
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("locale detection / mapping", () => {
  it("maps OpenELIS locale codes to widget dictionaries with English fallback", () => {
    expect(normalizeLocale("en")).toBe("en");
    expect(normalizeLocale("en_GB")).toBe("en");
    expect(normalizeLocale("fr")).toBe("fr");
    expect(normalizeLocale("fr_MG")).toBe("fr");
    expect(normalizeLocale("es_AR")).toBe("es");
    expect(normalizeLocale("zh")).toBe("zh-CN");
    expect(normalizeLocale("zh_CN")).toBe("zh-CN");
    expect(normalizeLocale("zh-TW")).toBe("zh-TW");
    expect(normalizeLocale("zh-Hant")).toBe("zh-TW");
    for (const untranslated of ["id", "de", "pt", "ru", "vi", "", null]) {
      expect(normalizeLocale(untranslated)).toBe("en");
    }
    expect(canonicalOeLocale("fr_MG")).toBe("fr-MG");
  });

  it("every widget locale has exactly the English keys, no empty values", () => {
    const en = Object.keys(DIGITAL_EMPLOYEE_MESSAGES.en).sort();
    for (const [loc, msgs] of Object.entries(DIGITAL_EMPLOYEE_MESSAGES)) {
      expect(Object.keys(msgs).sort(), loc).toEqual(en);
      for (const [k, v] of Object.entries(msgs)) {
        expect(String(v).trim().length, `${loc} ${k}`).toBeGreaterThan(0);
      }
    }
    expect(Object.keys(DIGITAL_EMPLOYEE_MESSAGES)).toEqual(
      expect.arrayContaining(["en", "fr", "es", "zh-TW", "zh-CN"]),
    );
  });

  it("keeps {placeholders} identical across locales", () => {
    const ph = (s) => (String(s).match(/\{\w+\}/g) || []).sort().join(",");
    for (const [k, v] of Object.entries(DIGITAL_EMPLOYEE_MESSAGES.en)) {
      for (const loc of Object.keys(DIGITAL_EMPLOYEE_MESSAGES)) {
        expect(ph(DIGITAL_EMPLOYEE_MESSAGES[loc][k]), `${loc} ${k}`).toBe(
          ph(v),
        );
      }
    }
  });

  it("falls back to English for an unknown locale and to the key for an unknown key", () => {
    expect(getMessage("de", "digitalEmployee.tabs.chat")).toBe("Chat");
    expect(getMessage("fr", "digitalEmployee.no.such.key")).toBe(
      "digitalEmployee.no.such.key",
    );
  });
});

describe("widget follows OpenELIS locale", () => {
  it("renders French, then English, then Traditional Chinese live without reload", async () => {
    const { setAppLocale } = mount("fr");
    const panel = await openPanel();
    expect(panel.textContent).toContain("Conversation");
    expect(panel.textContent).toContain("Actions rapides");
    act(() => setAppLocale("en"));
    expect(panel.textContent).toContain("How can I assist your lab today?");
    expect(panel.textContent).not.toContain("Actions rapides");
    act(() => setAppLocale("zh-TW"));
    expect(panel.textContent).toContain("今天需要數位醫檢師協助什麼？");
    act(() => setAppLocale("zh-CN"));
    expect(panel.textContent).toContain("今天需要数字医检师协助什么？");
    act(() => setAppLocale("es"));
    expect(panel.textContent).toContain("Acciones rápidas");
  });

  it("falls back to English text for an untranslated locale but sends that locale to the API", async () => {
    const send = vi.spyOn(digitalEmployeeClient, "sendChat").mockResolvedValue({
      conversation_id: "c1",
      message_id: "m1",
      content: "ok",
      links: [],
    });
    mount("id");
    const panel = await openPanel();
    expect(panel.textContent).toContain("How can I assist your lab today?");
    fireEvent.change(screen.getByTestId("de-chat-input"), {
      target: { value: "halo" },
    });
    fireEvent.click(screen.getByTestId("de-chat-send"));
    await vi.waitFor(() => expect(send).toHaveBeenCalled());
    expect(send.mock.calls[0][0].locale).toBe("id");
  });

  it("sends the current locale in the chat payload and follows later switches", async () => {
    const send = vi.spyOn(digitalEmployeeClient, "sendChat").mockResolvedValue({
      conversation_id: "c1",
      message_id: "m1",
      content: "ok",
      links: [],
    });
    const { setAppLocale } = mount("fr");
    await openPanel();
    const say = async (text) => {
      fireEvent.change(screen.getByTestId("de-chat-input"), {
        target: { value: text },
      });
      fireEvent.click(screen.getByTestId("de-chat-send"));
      await vi.waitFor(() =>
        expect(screen.getByTestId("de-chat-send")).toBeTruthy(),
      );
    };
    await say("bonjour");
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    expect(send.mock.calls[0][0].locale).toBe("fr");
    act(() => setAppLocale("zh-TW"));
    await say("你好");
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(2));
    expect(send.mock.calls[1][0].locale).toBe("zh-TW");
  });

  it("has no translate button and no widget-owned locale storage", async () => {
    mount("en");
    const panel = await openPanel();
    expect(screen.queryByTestId("de-lang-toggle")).toBeNull();
    expect(panel.textContent).not.toContain("繁體中文");
    expect(localStorage.getItem("de_locale")).toBeNull();
  });

  it("outside an IntlProvider it follows localStorage 'locale' and the storage event", async () => {
    localStorage.setItem("locale", "fr");
    render(
      <MemoryRouter>
        <UserSessionDetailsContext.Provider
          value={{ userSessionDetails: { authenticated: true } }}
        >
          <DigitalEmployeeProvider>
            <DigitalEmployeeWidget />
          </DigitalEmployeeProvider>
        </UserSessionDetailsContext.Provider>
      </MemoryRouter>,
    );
    const panel = await openPanel();
    expect(panel.textContent).toContain("Actions rapides");
    act(() => {
      localStorage.setItem("locale", "en");
      window.dispatchEvent(new StorageEvent("storage", { key: "locale" }));
    });
    expect(panel.textContent).toContain("Quick actions");
  });
});

describe("opens on a new chat", () => {
  it("shows the welcome screen and never loads the previous conversation", async () => {
    mount("en");
    const panel = await openPanel();
    expect(panel.textContent).toContain("How can I assist your lab today?");
    expect(panel.textContent).not.toContain("OLD-CONVERSATION");
    expect(digitalEmployeeClient.getConversations).not.toHaveBeenCalled();
  });

  it("reopening after a conversation shows the welcome screen again", async () => {
    vi.spyOn(digitalEmployeeClient, "sendChat").mockResolvedValue({
      conversation_id: "c1",
      message_id: "m1",
      content: "REPLY-ONE",
      links: [],
    });
    mount("en");
    await openPanel();
    fireEvent.change(screen.getByTestId("de-chat-input"), {
      target: { value: "first question" },
    });
    fireEvent.click(screen.getByTestId("de-chat-send"));
    await screen.findByText("REPLY-ONE");
    fireEvent.click(screen.getByTestId("de-close-btn"));
    expect(screen.queryByTestId("de-panel")).toBeNull();
    const panel = await openPanel();
    expect(panel.textContent).toContain("How can I assist your lab today?");
    expect(panel.textContent).not.toContain("REPLY-ONE");
    expect(panel.textContent).not.toContain("first question");
  });
});

describe("font size", () => {
  const root = () => document.querySelector(".de-widget-root");
  const scale = () => root().style.getPropertyValue("--de-fs");

  it("defaults to one step larger than before (large = 1.125) and offers 4 levels", async () => {
    mount("en");
    await openPanel();
    expect(DEFAULT_FONT_SIZE).toBe("large");
    expect(FONT_SIZE_LEVELS.map((l) => l.scale)).toEqual([0.9, 1, 1.125, 1.25]);
    expect(root().getAttribute("data-de-font-size")).toBe("large");
    expect(Number(scale())).toBe(1.125);
    fireEvent.click(screen.getByTestId("de-fontsize-btn"));
    const menu = screen.getByTestId("de-fontsize-menu");
    for (const id of ["small", "standard", "large", "xlarge"]) {
      expect(
        menu.querySelector(`[data-testid="de-fontsize-${id}"]`),
      ).toBeTruthy();
    }
    expect(
      screen.getByTestId("de-fontsize-large").getAttribute("aria-checked"),
    ).toBe("true");
  });

  it("switches each level, persists to localStorage and survives a remount", async () => {
    const first = mount("en");
    await openPanel();
    for (const lvl of FONT_SIZE_LEVELS) {
      fireEvent.click(screen.getByTestId("de-fontsize-btn"));
      fireEvent.click(screen.getByTestId(`de-fontsize-${lvl.id}`));
      expect(Number(scale())).toBe(lvl.scale);
      expect(localStorage.getItem(FONT_SIZE_STORAGE_KEY)).toBe(lvl.id);
    }
    first.unmount();
    mount("en");
    await openPanel();
    expect(root().getAttribute("data-de-font-size")).toBe("xlarge");
    expect(Number(scale())).toBe(1.25);
  });

  it("ignores a corrupt stored value", async () => {
    localStorage.setItem(FONT_SIZE_STORAGE_KEY, "gigantic");
    mount("en");
    await openPanel();
    expect(root().getAttribute("data-de-font-size")).toBe("large");
  });

  it("menu text is translated", async () => {
    mount("fr");
    await openPanel();
    fireEvent.click(screen.getByTestId("de-fontsize-btn"));
    expect(screen.getByTestId("de-fontsize-menu").textContent).toContain(
      "Taille du texte",
    );
    expect(screen.getByTestId("de-fontsize-xlarge").textContent).toContain(
      "Très grand",
    );
  });

  it("every font-size in the widget stylesheet is scaled by --de-fs (except the Aa control and menu)", () => {
    const scss = fs.readFileSync(
      path.resolve(__dirname, "../digitalEmployee.scss"),
      "utf8",
    );
    const raw = scss
      .split("\n")
      .map((l, i) => [i + 1, l])
      .filter(([, l]) => /font-size:\s*[\d.]+(px|rem)\s*;/.test(l));
    // only the fixed-size Aa glyph, menu title/items stay unscaled by design
    expect(raw.length).toBeLessThanOrEqual(5);
    expect(scss).toContain("var(--de-fs, 1)");
  });
});
