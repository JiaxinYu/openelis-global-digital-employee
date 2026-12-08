import React from "react";
import { render, screen, act } from "@testing-library/react";
import { IntlProvider } from "react-intl";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../api/digitalEmployeeClient", () => ({
  default: new Proxy({}, { get: () => vi.fn().mockResolvedValue({}) }),
}));

import {
  DigitalEmployeeProvider,
  useDigitalEmployee,
} from "../components/DigitalEmployeeContext";
import { DE_LOCALE_STORAGE_KEY } from "../i18n/messages";

const Probe = () => {
  const { locale } = useDigitalEmployee();
  return <span data-testid="de-locale">{locale}</span>;
};

const renderWith = (appLocale) => {
  const tree = (loc) => (
    <IntlProvider locale={loc} messages={{}}>
      <MemoryRouter>
        <DigitalEmployeeProvider>
          <Probe />
        </DigitalEmployeeProvider>
      </MemoryRouter>
    </IntlProvider>
  );
  const utils = render(tree(appLocale));
  return { ...utils, rerenderWith: (loc) => utils.rerender(tree(loc)) };
};

describe("Digital Employee widget follows the application locale", () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it("uses zh-TW when the application locale is zh-TW", () => {
    localStorage.setItem(DE_LOCALE_STORAGE_KEY, "en");
    renderWith("zh-TW");
    expect(screen.getByTestId("de-locale").textContent).toBe("zh-TW");
    expect(localStorage.getItem(DE_LOCALE_STORAGE_KEY)).toBe("zh-TW");
  });

  it("uses en for a non-Chinese application locale even if zh-TW was stored", () => {
    localStorage.setItem(DE_LOCALE_STORAGE_KEY, "zh-TW");
    renderWith("fr");
    expect(screen.getByTestId("de-locale").textContent).toBe("en");
    expect(localStorage.getItem(DE_LOCALE_STORAGE_KEY)).toBe("en");
  });

  it("switches the widget when the application locale changes", () => {
    const { rerenderWith } = renderWith("en");
    expect(screen.getByTestId("de-locale").textContent).toBe("en");
    act(() => rerenderWith("zh-TW"));
    expect(screen.getByTestId("de-locale").textContent).toBe("zh-TW");
    act(() => rerenderWith("en"));
    expect(screen.getByTestId("de-locale").textContent).toBe("en");
  });
});
