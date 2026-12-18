/**
 * FormActionBridge (Option B — Direct Form Fill)
 *
 * Security Invariants (FR-005.2):
 * 1. NEVER triggers form.submit(), requestSubmit(), or clicks Save / Submit /
 *    Validate / Delete / Approve buttons (No Auto-Submit).
 * 2. Strictly excludes password fields, hidden inputs, CSRF tokens, disabled /
 *    readOnly fields, file inputs, and admin security/permission fields.
 * 3. Only fills fields AFTER explicit user HITL confirmation.
 * 4. Captures a full pre-fill snapshot so Undo restores exact prior values.
 * 5. Marks filled elements with `data-de-filled="true"` for transparent auditability.
 */

const BLOCKED_INPUT_TYPES = new Set([
  "password",
  "hidden",
  "file",
  "submit",
  "button",
  "reset",
  "image",
]);

const SENSITIVE_FIELD_PATTERNS = [
  /password/i,
  /passwd/i,
  /\bpwd\b/i,
  /csrf/i,
  /xsrf/i,
  /secret/i,
  /token/i,
  /api[_-]?key/i,
  /permission/i,
  /privilege/i,
  /authority/i,
  /user[_-]?role/i,
  /\broles?\b/i,
  /global[_-]?admin/i,
  /is[_-]?admin/i,
  /access[_-]?level/i,
  /security[_-]?group/i,
];

const BLOCKED_ADMIN_ROUTE_PREFIXES = [
  "/admin",
  "/MasterListsPage",
  "/ChangePasswordLogin",
  "/login",
];

// Registry of explicit React form adapters keyed by route or adapter id
const registeredAdapters = new Map();

// Last applied fill snapshot for Undo support
let lastFillSnapshot = null;

export function registerFormAdapter(key, adapter) {
  if (!key || !adapter) return () => {};
  registeredAdapters.set(key, adapter);
  return () => {
    if (registeredAdapters.get(key) === adapter) {
      registeredAdapters.delete(key);
    }
  };
}

export function unregisterFormAdapter(key) {
  registeredAdapters.delete(key);
}

export function isRouteRestrictedForFormFill(route = "") {
  const norm = String(route || "").toLowerCase();
  return BLOCKED_ADMIN_ROUTE_PREFIXES.some((prefix) =>
    norm.startsWith(prefix.toLowerCase()),
  );
}

export function getFieldExclusionReason(meta = {}, route = "") {
  if (isRouteRestrictedForFormFill(route)) {
    return "Blocked: security/admin route";
  }

  const type = String(meta.type || "text").toLowerCase();
  if (BLOCKED_INPUT_TYPES.has(type)) {
    return `Blocked field type: ${type}`;
  }

  if (meta.disabled) {
    return "Field is disabled";
  }

  if (meta.readOnly) {
    return "Field is read-only";
  }

  const combined = `${meta.fieldId || ""} ${meta.name || ""} ${meta.label || ""}`;
  for (const regex of SENSITIVE_FIELD_PATTERNS) {
    if (regex.test(combined)) {
      return "Blocked: sensitive security/permission field";
    }
  }

  return null;
}

export function detectLegacyJspPage(route = "") {
  const norm = String(route || "");
  if (/\.do(\?|$)/i.test(norm) || /\/OpenELIS-Global\//i.test(norm)) {
    return true;
  }
  if (typeof document === "undefined") {
    return false;
  }
  if (document.querySelector('[data-legacy-jsp="true"]')) {
    return true;
  }
  // OpenELIS RedirectOldUI renders a legacy iframe/container when routing to JSP
  const legacyIframe = document.querySelector(
    'iframe[src*=".do"], iframe[src*="OpenELIS-Global"]',
  );
  return Boolean(legacyIframe);
}

function isInsideWidget(el) {
  return Boolean(el && el.closest && el.closest('[data-de-widget="true"]'));
}

function isElementVisible(el) {
  if (!el || typeof window === "undefined") return false;
  if (el.hidden) return false;
  const style = window.getComputedStyle ? window.getComputedStyle(el) : null;
  if (style && (style.display === "none" || style.visibility === "hidden")) {
    return false;
  }
  return true;
}

function resolveLabelForElement(el) {
  if (!el) return "";
  const ariaLabel = el.getAttribute("aria-label");
  if (ariaLabel && ariaLabel.trim()) return ariaLabel.trim();

  const labelledBy = el.getAttribute("aria-labelledby");
  if (labelledBy && typeof document !== "undefined") {
    const labelEl = document.getElementById(labelledBy);
    if (labelEl && labelEl.textContent) return labelEl.textContent.trim();
  }

  if (el.id && typeof document !== "undefined") {
    try {
      const escapedId =
        typeof CSS !== "undefined" && CSS.escape ? CSS.escape(el.id) : el.id;
      const explicitLabel = document.querySelector(`label[for="${escapedId}"]`);
      if (explicitLabel && explicitLabel.textContent) {
        return explicitLabel.textContent.trim();
      }
    } catch {
      // Fallback to ancestor search
    }
  }

  const formItem = el.closest
    ? el.closest(
        ".cds--form-item, .bx--form-item, .cds--text-input-wrapper, label",
      )
    : null;
  if (formItem) {
    const lbl = formItem.querySelector("label, .cds--label, .bx--label");
    if (lbl && lbl.textContent) return lbl.textContent.trim();
  }

  if (el.placeholder && el.placeholder.trim()) return el.placeholder.trim();
  return el.name || el.id || "";
}

function readElementValue(el) {
  if (!el) return "";
  const tag = (el.tagName || "").toLowerCase();
  const type = String(el.type || "").toLowerCase();
  if (tag === "input" && (type === "checkbox" || type === "radio")) {
    return el.checked ? "true" : "false";
  }
  return el.value != null ? String(el.value) : "";
}

function writeElementValueReactSafe(el, newValue) {
  if (!el) return false;
  const tag = (el.tagName || "").toLowerCase();
  const type = String(el.type || "").toLowerCase();

  if (tag === "input" && (type === "checkbox" || type === "radio")) {
    const boolVal =
      newValue === true ||
      String(newValue).toLowerCase() === "true" ||
      String(newValue) === "1" ||
      String(newValue).toLowerCase() === "yes";

    if (Boolean(el.checked) === boolVal) {
      return true;
    }

    const prevChecked = Boolean(el.checked);
    const tracker = el._valueTracker;

    // React 17 maps checkbox/radio onChange to click events and compares against _valueTracker.
    // Clicking an input[type="checkbox"] or input[type="radio"] NEVER submits a form.
    if (type === "checkbox" || boolVal) {
      if (tracker && typeof tracker.setValue === "function") {
        tracker.setValue(String(prevChecked));
      }
      el.click();
      // Fallback for non-React or prevented checkboxes if DOM state did not flip
      if (Boolean(el.checked) !== boolVal) {
        const descriptor = Object.getOwnPropertyDescriptor(
          window.HTMLInputElement.prototype,
          "checked",
        );
        if (descriptor && descriptor.set) {
          descriptor.set.call(el, boolVal);
        } else {
          el.checked = boolVal;
        }
        if (tracker && typeof tracker.setValue === "function") {
          tracker.setValue(String(!boolVal));
        }
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      }
      return true;
    }

    // Unchecking a radio button (e.g. Undo): native click cannot uncheck a selected radio
    const descriptor = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "checked",
    );
    if (descriptor && descriptor.set) {
      descriptor.set.call(el, boolVal);
    } else {
      el.checked = boolVal;
    }
    if (tracker && typeof tracker.setValue === "function") {
      tracker.setValue(String(prevChecked));
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  if (tag === "select") {
    const strVal = String(newValue ?? "");
    const options = Array.from(el.options || []);
    const matched = options.find(
      (opt) =>
        opt.value === strVal ||
        opt.text.trim().toLowerCase() === strVal.trim().toLowerCase(),
    );
    const targetVal = matched ? matched.value : strVal;
    const descriptor = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    );
    if (descriptor && descriptor.set) {
      descriptor.set.call(el, targetVal);
    } else {
      el.value = targetVal;
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }

  const proto =
    tag === "textarea"
      ? window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement.prototype;
  const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
  const strVal = String(newValue ?? "");
  if (descriptor && descriptor.set) {
    descriptor.set.call(el, strVal);
  } else {
    el.value = strVal;
  }
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
  return true;
}

function findDomElementByFieldId(fieldId) {
  if (!fieldId || typeof document === "undefined") return null;
  const candidates = [];

  const byId = document.getElementById(fieldId);
  if (byId) candidates.push(byId);

  const allInputs = Array.from(
    document.querySelectorAll("input, select, textarea"),
  );
  for (const el of allInputs) {
    if (isInsideWidget(el)) continue;
    if (
      el.id === fieldId ||
      el.name === fieldId ||
      el.getAttribute("data-field-id") === fieldId ||
      el.getAttribute("data-testid") === fieldId
    ) {
      if (!candidates.includes(el)) candidates.push(el);
    }
  }

  return candidates.find((el) => !isInsideWidget(el)) || null;
}

/**
 * Inspects the current route, registered React adapters, and visible Carbon/DOM
 * form fields to produce a safe PageContext payload for the Agent.
 */
export function scanCurrentPageContext(route = "/") {
  const isLegacy = detectLegacyJspPage(route);
  const pageTitle =
    typeof document !== "undefined" ? document.title || "OpenELIS Global" : "";

  if (isLegacy || isRouteRestrictedForFormFill(route)) {
    return {
      route,
      pageTitle,
      isLegacyPage: isLegacy,
      isLegacyJsp: isLegacy,
      fields: [],
    };
  }

  const seenIds = new Set();
  const fields = [];

  // 1. Registered React form adapters take priority
  for (const adapter of registeredAdapters.values()) {
    if (
      adapter.route &&
      adapter.route !== route &&
      !route.startsWith(adapter.route)
    ) {
      continue;
    }
    const adapterFields =
      typeof adapter.getFields === "function" ? adapter.getFields() : [];
    for (const f of adapterFields || []) {
      const fid = String(f.fieldId || f.id || f.name || "").trim();
      if (!fid || seenIds.has(fid)) continue;
      if (getFieldExclusionReason(f, route)) continue;
      seenIds.add(fid);
      fields.push({
        fieldId: fid,
        label: String(f.label || fid),
        type: String(f.type || "text"),
        currentValue: String(f.currentValue ?? ""),
        disabled: Boolean(f.disabled),
        readOnly: Boolean(f.readOnly),
        options: Array.isArray(f.options) ? f.options : null,
      });
    }
  }

  // 2. Scan visible Carbon / standard DOM form controls outside the Widget
  if (typeof document !== "undefined") {
    const nodes = document.querySelectorAll("input, select, textarea");
    nodes.forEach((el) => {
      if (isInsideWidget(el) || !isElementVisible(el)) return;
      const tag = (el.tagName || "").toLowerCase();
      const type =
        tag === "select"
          ? "select"
          : tag === "textarea"
            ? "textarea"
            : String(el.type || "text").toLowerCase();
      const fid = el.getAttribute("data-field-id") || el.id || el.name || "";
      if (!fid || seenIds.has(fid)) return;

      const label = resolveLabelForElement(el);
      const meta = {
        fieldId: fid,
        name: el.name || "",
        label,
        type,
        disabled: Boolean(el.disabled),
        readOnly: Boolean(el.readOnly),
      };

      if (getFieldExclusionReason(meta, route)) {
        return;
      }

      let options = null;
      if (tag === "select") {
        options = Array.from(el.options || [])
          .filter((o) => o.value !== "")
          .slice(0, 50)
          .map((o) => ({ value: o.value, label: o.text.trim() }));
      }

      seenIds.add(fid);
      fields.push({
        fieldId: fid,
        label: label || fid,
        type,
        currentValue: readElementValue(el),
        disabled: false,
        readOnly: false,
        options,
      });
    });
  }

  return {
    route,
    pageTitle,
    isLegacyPage: false,
    isLegacyJsp: false,
    fields: fields.slice(0, 80),
  };
}

/**
 * Applies a HITL-confirmed FormFillPlan safely to the current page.
 * Strictly NEVER submits any form or clicks any action button.
 */
export function applyFormFillPlan(plan, actionId = "") {
  if (!plan || !Array.isArray(plan.items)) {
    return {
      status: "SKIPPED",
      appliedFields: [],
      skippedFields: [],
      snapshot: null,
    };
  }

  const route =
    plan.route ||
    (typeof window !== "undefined" ? window.location.pathname : "/");

  if (isRouteRestrictedForFormFill(route) || detectLegacyJspPage(route)) {
    return {
      status: "SKIPPED",
      appliedFields: [],
      skippedFields: plan.items.map((item) => ({
        fieldId: item.fieldId,
        reason: "Current page does not permit direct form filling.",
      })),
      snapshot: null,
    };
  }

  const UI_CHROME_RE = /^(?:selector|locale|language)$/i;
  const UI_PAGINATION_RE = /^cds-pagination-/i;
  const appliedFields = [];
  const skippedFields = [];
  const snapshotEntries = [];

  for (const item of plan.items) {
    if (!item || item.status !== "READY") {
      skippedFields.push({
        fieldId: item?.fieldId || "",
        reason: item?.skipReason || "Not marked READY",
      });
      continue;
    }

    const fieldId = String(item.fieldId || "").trim();
    const proposedValue = item.proposedValue ?? "";
    if (
      UI_CHROME_RE.test(fieldId) ||
      UI_PAGINATION_RE.test(fieldId) ||
      String(proposedValue).trim() === ""
    ) {
      skippedFields.push({
        fieldId,
        reason: "Protected UI chrome control or empty value",
      });
      continue;
    }

    // Re-check security blacklist at apply time (defense-in-depth)
    const blockReason = getFieldExclusionReason(
      { fieldId, label: item.label, type: item.type || "text" },
      route,
    );
    if (blockReason) {
      skippedFields.push({ fieldId, reason: blockReason });
      continue;
    }

    // 1. Try registered React adapter first
    let appliedViaAdapter = false;
    for (const adapter of registeredAdapters.values()) {
      if (
        adapter.route &&
        adapter.route !== route &&
        !route.startsWith(adapter.route)
      ) {
        continue;
      }
      if (typeof adapter.setFieldValue === "function") {
        const adapterFields =
          typeof adapter.getFields === "function" ? adapter.getFields() : [];
        const matchedField = (adapterFields || []).find(
          (f) =>
            f.fieldId === fieldId || f.id === fieldId || f.name === fieldId,
        );
        if (matchedField) {
          const prevVal = String(matchedField.currentValue ?? "");
          const ok = adapter.setFieldValue(fieldId, proposedValue);
          if (ok !== false) {
            const domEl = findDomElementByFieldId(fieldId);
            if (domEl) {
              domEl.setAttribute("data-de-filled", "true");
              domEl.classList.add("de-field-highlighted");
            }
            snapshotEntries.push({
              fieldId,
              label: item.label || fieldId,
              previousValue: prevVal,
              appliedValue: String(proposedValue),
              adapter,
              element: domEl,
            });
            appliedFields.push({
              fieldId,
              label: item.label || fieldId,
              previousValue: prevVal,
              appliedValue: String(proposedValue),
            });
            appliedViaAdapter = true;
            break;
          }
        }
      }
    }

    if (appliedViaAdapter) {
      continue;
    }

    // 2. Fallback: safe React-compatible native DOM value setter + synthetic events
    const el = findDomElementByFieldId(fieldId);
    if (!el) {
      skippedFields.push({
        fieldId,
        reason: "Field not found on current page",
      });
      continue;
    }

    const domBlockReason = getFieldExclusionReason(
      {
        fieldId,
        name: el.name || "",
        label: item.label || resolveLabelForElement(el),
        type:
          (el.tagName || "").toLowerCase() === "select"
            ? "select"
            : String(el.type || "text").toLowerCase(),
        disabled: Boolean(el.disabled),
        readOnly: Boolean(el.readOnly),
      },
      route,
    );
    if (domBlockReason) {
      skippedFields.push({ fieldId, reason: domBlockReason });
      continue;
    }

    const previousValue = readElementValue(el);
    writeElementValueReactSafe(el, proposedValue);
    el.setAttribute("data-de-filled", "true");
    el.classList.add("de-field-highlighted");

    snapshotEntries.push({
      fieldId,
      label: item.label || fieldId,
      previousValue,
      appliedValue: String(proposedValue),
      adapter: null,
      element: el,
    });
    appliedFields.push({
      fieldId,
      label: item.label || fieldId,
      previousValue,
      appliedValue: String(proposedValue),
    });
  }

  const snapshot =
    snapshotEntries.length > 0
      ? {
          actionId,
          route,
          appliedAt: new Date().toISOString(),
          entries: snapshotEntries,
        }
      : null;

  if (snapshot) {
    lastFillSnapshot = snapshot;
  }

  let status = "SKIPPED";
  if (appliedFields.length > 0 && skippedFields.length === 0) {
    status = "APPLIED";
  } else if (appliedFields.length > 0) {
    status = "PARTIAL";
  }

  return {
    status,
    route,
    appliedFields,
    skippedFields,
    snapshot,
  };
}

/**
 * Reverts the most recent applied form fill back to its exact pre-fill values.
 */
export function undoLastFill(targetActionId = null) {
  if (!lastFillSnapshot) {
    return { undone: false, actionId: null, route: "/", fields: [] };
  }
  if (targetActionId && lastFillSnapshot.actionId !== targetActionId) {
    return { undone: false, actionId: null, route: "/", fields: [] };
  }

  const snapshot = lastFillSnapshot;
  const restoredFields = [];

  for (const entry of snapshot.entries) {
    if (entry.adapter && typeof entry.adapter.setFieldValue === "function") {
      entry.adapter.setFieldValue(entry.fieldId, entry.previousValue);
    }
    const el = entry.element || findDomElementByFieldId(entry.fieldId);
    if (el) {
      if (!entry.adapter) {
        writeElementValueReactSafe(el, entry.previousValue);
      }
      el.removeAttribute("data-de-filled");
      el.classList.remove("de-field-highlighted");
    }
    restoredFields.push({
      fieldId: entry.fieldId,
      label: entry.label,
      restoredValue: entry.previousValue,
    });
  }

  lastFillSnapshot = null;
  return {
    undone: true,
    actionId: snapshot.actionId,
    route: snapshot.route,
    fields: restoredFields,
  };
}

export function getLastFillSnapshot() {
  return lastFillSnapshot;
}

export default {
  registerFormAdapter,
  unregisterFormAdapter,
  scanCurrentPageContext,
  applyFormFillPlan,
  undoLastFill,
  getLastFillSnapshot,
  detectLegacyJspPage,
  getFieldExclusionReason,
  isRouteRestrictedForFormFill,
};
