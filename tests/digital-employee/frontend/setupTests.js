import { expect } from "vitest";
import * as matchers from "../../../frontend/node_modules/@testing-library/jest-dom/matchers.js";

expect.extend(matchers.default || matchers);

if (typeof window !== "undefined" && !window.matchMedia) {
  window.matchMedia = () => ({
    matches: false,
    media: "",
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
}
