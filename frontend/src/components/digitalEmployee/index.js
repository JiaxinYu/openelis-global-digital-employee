export {
  DigitalEmployeeProvider,
  useDigitalEmployee,
  useDigitalEmployeeFormBridge,
} from "./components/DigitalEmployeeContext";
export { default as DigitalEmployeeWidget } from "./components/DigitalEmployeeWidget";
export { default as ChartRenderer } from "./components/ChartRenderer";
export { default as HitlActionCard } from "./components/HitlActionCard";
export { default as SafeMarkdown } from "./components/SafeMarkdown";
export {
  default as digitalEmployeeClient,
  DigitalEmployeeApiError,
  getBridgeBaseUrl,
} from "./api/digitalEmployeeClient";
export {
  registerFormAdapter,
  unregisterFormAdapter,
  scanCurrentPageContext,
  applyFormFillPlan,
  undoLastFill,
  getLastFillSnapshot,
  detectLegacyJspPage,
  getFieldExclusionReason,
  isRouteRestrictedForFormFill,
} from "./bridge/FormActionBridge";
export {
  OE_LOCALE_STORAGE_KEY,
  DIGITAL_EMPLOYEE_MESSAGES,
  FONT_SIZE_LEVELS,
  DEFAULT_FONT_SIZE,
  FONT_SIZE_STORAGE_KEY,
  getMessage,
  getStoredFontSize,
  setStoredFontSize,
  normalizeLocale,
  canonicalOeLocale,
  readOpenElisLocale,
} from "./i18n/messages";
