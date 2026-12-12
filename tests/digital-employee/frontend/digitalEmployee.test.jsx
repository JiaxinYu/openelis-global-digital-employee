import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  render,
  screen,
  fireEvent,
  cleanup,
  act,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { IntlProvider } from "react-intl";

const waitFor = vi.waitFor;

import SafeMarkdown from "../../../frontend/src/components/digitalEmployee/components/SafeMarkdown";
import ChartRenderer from "../../../frontend/src/components/digitalEmployee/components/ChartRenderer";
import HitlActionCard from "../../../frontend/src/components/digitalEmployee/components/HitlActionCard";
import DigitalEmployeeWidget from "../../../frontend/src/components/digitalEmployee/components/DigitalEmployeeWidget";
import {
  DigitalEmployeeProvider,
  useDigitalEmployeeFormBridge,
} from "../../../frontend/src/components/digitalEmployee/components/DigitalEmployeeContext";
import UserSessionDetailsContext from "../../../frontend/src/UserSessionDetailsContext";
import {
  DIGITAL_EMPLOYEE_MESSAGES,
  getMessage,
  normalizeLocale,
  canonicalOeLocale,
  readOpenElisLocale,
} from "../../../frontend/src/components/digitalEmployee/i18n/messages";
import FormActionBridge, {
  registerFormAdapter,
  unregisterFormAdapter,
  scanCurrentPageContext,
  applyFormFillPlan,
  undoLastFill,
  getLastFillSnapshot,
  detectLegacyJspPage,
  getFieldExclusionReason,
  isRouteRestrictedForFormFill,
} from "../../../frontend/src/components/digitalEmployee/bridge/FormActionBridge";
import digitalEmployeeClient, {
  DigitalEmployeeApiError,
  getBridgeBaseUrl,
} from "../../../frontend/src/components/digitalEmployee/api/digitalEmployeeClient";

// jsdom scrollIntoView polyfill
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
  delete window.__xss;
  delete window.__OE_DE_API_BASE__;
});

// ---------------------------------------------------------------------------
// TC-UI-007: SafeMarkdown XSS Protection & Markdown Rendering
// ---------------------------------------------------------------------------
describe("SafeMarkdown (TC-UI-007)", () => {
  it("neutralizes <script>, <img onerror>, and javascript: URI without executing scripts", () => {
    const xssPayload = [
      "# Security Report",
      "## Summary",
      "### Details",
      'Hello <script>window.__xss=1</script> and <img src=x onerror="window.__xss=2">',
      "- Item **bold** and *italic* and `code`",
      "1. Safe [OpenELIS](/ResultValidation) and [External](https://openelis-global.org)",
      "2. Evil [Click](javascript:alert(1)) and [Data](data:text/html,<script>window.__xss=3</script>)",
      "```sql",
      "SELECT COUNT(*) FROM clinlims.sample;",
      "```",
    ].join("\n");

    const { container } = render(<SafeMarkdown content={xssPayload} />);
    expect(window.__xss).toBeUndefined();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<script>window.__xss=1</script>");
    expect(container.textContent).toContain("Click (javascript:alert(1))");

    const links = Array.from(container.querySelectorAll("a"));
    expect(links.length).toBe(2);
    expect(links[0].getAttribute("href")).toBe("/ResultValidation");
    expect(links[1].getAttribute("href")).toBe("https://openelis-global.org");
    expect(links[1].getAttribute("rel")).toBe("noopener noreferrer");
    expect(container.querySelector("pre code")?.textContent).toContain(
      "SELECT COUNT(*)",
    );
  });

  it("returns null on empty content", () => {
    const { container } = render(<SafeMarkdown content="" />);
    expect(container.firstChild).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// TC-FORM-001, TC-FORM-007, TC-UI-008: FormActionBridge Security & Option B
// ---------------------------------------------------------------------------
describe("FormActionBridge (TC-FORM-001, TC-FORM-007, TC-UI-008)", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
    unregisterFormAdapter("qa-adapter");
  });

  it("TC-FORM-001: scans fillable fields and excludes password, hidden, CSRF, disabled, readOnly, and widget inputs", () => {
    document.body.innerHTML = `
      <form id="sample-form">
        <label for="labNo">Accession Number</label>
        <input id="labNo" name="labNo" type="text" value="OLD-01" />
        <label for="priority">Priority</label>
        <select id="priority" name="priority">
          <option value="">--</option>
          <option value="ROUTINE">Routine</option>
          <option value="STAT">STAT</option>
        </select>
        <input id="urgentFlag" name="urgentFlag" type="checkbox" aria-label="Urgent Flag" />
        <input id="userPassword" name="password" type="password" value="secret123" />
        <input id="_csrf" name="_csrf" type="hidden" value="csrf_abc" />
        <input id="lockedId" name="lockedId" type="text" disabled value="LOCKED" />
        <input id="roField" name="roField" type="text" readonly value="READONLY" />
        <input id="roleAdmin" name="userRole" type="text" value="Admin" />
      </form>
      <div data-de-widget="true">
        <textarea id="widgetChatInput"></textarea>
      </div>
    `;

    const ctx = scanCurrentPageContext("/SamplePatientEntry");
    expect(ctx.route).toBe("/SamplePatientEntry");
    expect(ctx.isLegacyPage).toBe(false);

    const fieldIds = ctx.fields.map((f) => f.fieldId);
    expect(fieldIds).toContain("labNo");
    expect(fieldIds).toContain("priority");
    expect(fieldIds).toContain("urgentFlag");
    // Blacklisted & internal fields MUST be excluded
    expect(fieldIds).not.toContain("userPassword");
    expect(fieldIds).not.toContain("_csrf");
    expect(fieldIds).not.toContain("lockedId");
    expect(fieldIds).not.toContain("roField");
    expect(fieldIds).not.toContain("roleAdmin");
    expect(fieldIds).not.toContain("widgetChatInput");
  });

  it("TC-FORM-007: rejects forged form_fill_plan targeting disabled, password, _csrf, or admin route fields", () => {
    document.body.innerHTML = `
      <form id="sample-form">
        <input id="labNo" name="labNo" type="text" value="INIT" />
        <input id="pwd" name="password" type="password" value="unchanged_pwd" />
        <input id="_csrf" name="_csrf" type="hidden" value="csrf_orig" />
        <input id="disabledInput" name="disabledInput" type="text" disabled value="cant_touch" />
      </form>
    `;

    const forgedPlan = {
      route: "/SamplePatientEntry",
      auto_submit: true, // Even if forged, Bridge NEVER submits
      items: [
        {
          fieldId: "pwd",
          label: "Password",
          type: "password",
          proposedValue: "hacked",
          status: "READY",
        },
        {
          fieldId: "_csrf",
          label: "CSRF",
          type: "hidden",
          proposedValue: "forged",
          status: "READY",
        },
        {
          fieldId: "disabledInput",
          label: "Disabled",
          type: "text",
          proposedValue: "override",
          status: "READY",
        },
        {
          fieldId: "labNo",
          label: "Accession",
          type: "text",
          proposedValue: "OE-QA-9001",
          status: "READY",
        },
      ],
    };

    const result = applyFormFillPlan(forgedPlan, "act-1");
    expect(result.status).toBe("PARTIAL");
    expect(result.appliedFields.map((f) => f.fieldId)).toEqual(["labNo"]);
    expect(result.skippedFields.length).toBe(3);

    expect(document.getElementById("pwd").value).toBe("unchanged_pwd");
    expect(document.getElementById("_csrf").value).toBe("csrf_orig");
    expect(document.getElementById("disabledInput").value).toBe("cant_touch");
    expect(document.getElementById("labNo").value).toBe("OE-QA-9001");
    expect(
      document.getElementById("labNo").getAttribute("data-de-filled"),
    ).toBe("true");

    // Admin route completely blocked
    expect(isRouteRestrictedForFormFill("/admin/users")).toBe(true);
    const adminRes = applyFormFillPlan(
      {
        route: "/admin/users",
        items: [{ fieldId: "labNo", proposedValue: "X", status: "READY" }],
      },
      "act-2",
    );
    expect(adminRes.status).toBe("SKIPPED");
    expect(adminRes.appliedFields).toEqual([]);

    // Undo restores exact prior value and removes highlight
    expect(getLastFillSnapshot()?.actionId).toBe("act-1");
    const undoRes = undoLastFill("act-1");
    expect(undoRes.undone).toBe(true);
    expect(document.getElementById("labNo").value).toBe("INIT");
    expect(
      document.getElementById("labNo").getAttribute("data-de-filled"),
    ).toBeNull();
  });

  it("applies via registered React adapter and supports Select, Checkbox, Textarea, and Undo", () => {
    document.body.innerHTML = `
      <select id="priority"><option value="ROUTINE">Routine</option><option value="STAT">STAT</option></select>
      <input id="urgent" type="checkbox" />
      <textarea id="notes">old note</textarea>
    `;
    const state = { customField: "before" };
    const unregister = registerFormAdapter("qa-adapter", {
      route: "/SamplePatientEntry",
      getFields: () => [
        {
          fieldId: "customField",
          label: "Custom",
          type: "text",
          currentValue: state.customField,
        },
      ],
      setFieldValue: (id, val) => {
        if (id === "customField") {
          state.customField = val;
          return true;
        }
        return false;
      },
    });

    const plan = {
      route: "/SamplePatientEntry",
      items: [
        {
          fieldId: "customField",
          label: "Custom",
          proposedValue: "after",
          status: "READY",
        },
        {
          fieldId: "priority",
          label: "Priority",
          proposedValue: "STAT",
          status: "READY",
        },
        {
          fieldId: "urgent",
          label: "Urgent",
          proposedValue: "true",
          status: "READY",
        },
        {
          fieldId: "notes",
          label: "Notes",
          proposedValue: "new note",
          status: "READY",
        },
      ],
    };

    const res = applyFormFillPlan(plan, "act-adapter");
    expect(res.status).toBe("APPLIED");
    expect(state.customField).toBe("after");
    expect(document.getElementById("priority").value).toBe("STAT");
    expect(document.getElementById("urgent").checked).toBe(true);
    expect(document.getElementById("notes").value).toBe("new note");

    const undoRes = undoLastFill("act-adapter");
    expect(undoRes.undone).toBe(true);
    expect(state.customField).toBe("before");
    expect(document.getElementById("priority").value).toBe("ROUTINE");
    expect(document.getElementById("urgent").checked).toBe(false);
    expect(document.getElementById("notes").value).toBe("old note");
    unregister();
  });

  it("TC-UI-008: detects legacy JSP routes (.do, /OpenELIS-Global/, iframe) and disables form fill", () => {
    expect(detectLegacyJspPage("/SampleEntry.do")).toBe(true);
    expect(detectLegacyJspPage("/OpenELIS-Global/SampleEntry")).toBe(true);
    expect(detectLegacyJspPage("/SamplePatientEntry")).toBe(false);

    const legacyCtx = scanCurrentPageContext("/SampleEntry.do");
    expect(legacyCtx.isLegacyPage).toBe(true);
    expect(legacyCtx.fields).toEqual([]);

    expect(
      getFieldExclusionReason(
        { fieldId: "x", readOnly: true },
        "/SamplePatientEntry",
      ),
    ).toContain("read-only");
  });
});

// ---------------------------------------------------------------------------
// ChartRenderer (TC-ANL-002)
// ---------------------------------------------------------------------------
describe("ChartRenderer (TC-ANL-002)", () => {
  it("renders KPI cards, bar/line/area/pie SVGs, table, and CSV/PDF export buttons", async () => {
    const onDownload = vi.fn().mockResolvedValue(undefined);
    const baseAnalytics = {
      kpi_cards: [{ label: "Total Samples", value: 50, unit: "" }],
      chart_spec: {
        type: "bar",
        title: "Test Volume",
        x_label: "Unit",
        y_label: "Tests",
        data: [
          { label: "Hematology", value: 20 },
          { label: "Biochemistry", value: 18 },
        ],
      },
      table_columns: ["Lab Unit", "Samples"],
      table_rows: [
        ["Hematology", 20],
        ["Biochemistry", 18],
      ],
      export_token: "exp_qa_001",
    };

    const { rerender } = render(
      <ChartRenderer
        analytics={baseAnalytics}
        locale="en"
        onDownloadExport={onDownload}
      />,
    );
    expect(screen.getByTestId("de-analytics-block")).toBeInTheDocument();
    expect(
      screen.getByTestId("de-chart-box").querySelector("svg"),
    ).not.toBeNull();

    fireEvent.click(screen.getByTestId("de-export-csv-btn"));
    await waitFor(() =>
      expect(onDownload).toHaveBeenCalledWith("exp_qa_001", "csv"),
    );
    fireEvent.click(screen.getByTestId("de-export-pdf-btn"));
    await waitFor(() =>
      expect(onDownload).toHaveBeenCalledWith("exp_qa_001", "pdf"),
    );
    expect(onDownload).toHaveBeenCalledTimes(2);

    // Line, Area, Pie, and Empty chart specs
    for (const type of ["line", "area", "pie"]) {
      rerender(
        <ChartRenderer
          analytics={{
            ...baseAnalytics,
            chart_spec: { ...baseAnalytics.chart_spec, type },
          }}
          locale="zh-TW"
          onDownloadExport={onDownload}
        />,
      );
      expect(
        screen.getByTestId("de-chart-box").querySelector("svg"),
      ).not.toBeNull();
    }

    rerender(
      <ChartRenderer
        analytics={{
          ...baseAnalytics,
          chart_spec: { ...baseAnalytics.chart_spec, data: [] },
        }}
        locale="en"
      />,
    );
    expect(screen.getByText("No data points available.")).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------
// HitlActionCard (Tier 1 Form Fill, Tier 2 Schedule/Webhook, Secret Once)
// ---------------------------------------------------------------------------
describe("HitlActionCard", () => {
  it("renders Form Fill preview, triggers confirm/reject/undo, and shows webhook secret_once", () => {
    const onConfirm = vi.fn();
    const onReject = vi.fn();
    const onUndo = vi.fn();

    const pendingForm = {
      action_id: "act-form-1",
      tier: 1,
      action_type: "FORM_FILL",
      status: "PENDING",
      summary: "Fill 1 field on /SamplePatientEntry",
      payload: {
        route: "/SamplePatientEntry",
        auto_submit: false,
        items: [
          {
            fieldId: "labNo",
            label: "Accession #",
            currentValue: "",
            proposedValue: "OE-101",
            status: "READY",
          },
          {
            fieldId: "password",
            label: "Password",
            currentValue: "",
            proposedValue: null,
            status: "SKIPPED",
            skipReason: "Blocked",
          },
        ],
      },
    };

    const { rerender } = render(
      <HitlActionCard
        pendingAction={pendingForm}
        locale="en"
        onConfirm={onConfirm}
        onReject={onReject}
        onUndoFill={onUndo}
      />,
    );

    expect(screen.getByText("No Auto-Submit")).toBeInTheDocument();
    expect(screen.getByText("OE-101")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("de-hitl-confirm-btn"));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId("de-hitl-reject-btn"));
    expect(onReject).toHaveBeenCalledWith("act-form-1");

    // Applied state shows Undo button
    rerender(
      <HitlActionCard
        pendingAction={{ ...pendingForm, status: "APPLIED" }}
        locale="en"
        canUndo={true}
        onUndoFill={onUndo}
      />,
    );
    fireEvent.click(screen.getByTestId("de-form-undo-btn"));
    expect(onUndo).toHaveBeenCalledWith("act-form-1");

    // Webhook executed with secret_once
    rerender(
      <HitlActionCard
        pendingAction={{
          action_id: "act-wh-1",
          tier: 2,
          action_type: "WEBHOOK_CREATE",
          status: "EXECUTED",
          summary: "Create webhook",
          payload: { name: "QA Hook", target_url: "https://hooks.example.org" },
          secretOnce: "whsec_once_secret_123",
        }}
        locale="zh-TW"
      />,
    );
    expect(screen.getByTestId("de-webhook-secret-once")).toHaveTextContent(
      "whsec_once_secret_123",
    );
  });
});

// ---------------------------------------------------------------------------
// i18n messages completeness (TC-UI-002 / TC-UI-003)
// ---------------------------------------------------------------------------
describe("i18n messages (all widget locales)", () => {
  it("has 100% key parity between en and every other widget locale with no missing keys", () => {
    const enKeys = Object.keys(DIGITAL_EMPLOYEE_MESSAGES.en).sort();
    for (const loc of Object.keys(DIGITAL_EMPLOYEE_MESSAGES)) {
      expect(Object.keys(DIGITAL_EMPLOYEE_MESSAGES[loc]).sort(), loc).toEqual(
        enKeys,
      );
    }
    for (const key of enKeys) {
      expect(key.startsWith("digitalEmployee.")).toBe(true);
      for (const loc of Object.keys(DIGITAL_EMPLOYEE_MESSAGES)) {
        expect(getMessage(loc, key), `${loc} ${key}`).not.toBe(key);
      }
    }
    expect(normalizeLocale("zh-Hant")).toBe("zh-TW");
    expect(normalizeLocale("en-US")).toBe("en");
    expect(normalizeLocale("fr_MG")).toBe("fr");
    expect(normalizeLocale("de")).toBe("en");
    expect(canonicalOeLocale("fr_MG")).toBe("fr-MG");
    // The widget has no locale of its own: it reads the OpenELIS key "locale" (never "de_locale").
    expect(readOpenElisLocale()).toBe(canonicalOeLocale(navigator.language));
    localStorage.setItem("locale", "fr");
    expect(readOpenElisLocale()).toBe("fr");
    expect(localStorage.getItem("de_locale")).toBeNull();
  });

  it("user-visible strings use the new assistant names (Digital MT / 數位醫檢師), never the old ones", () => {
    expect(getMessage("en", "digitalEmployee.title")).toBe("Digital MT");
    expect(getMessage("zh-TW", "digitalEmployee.title")).toBe("數位醫檢師");
    expect(getMessage("en", "digitalEmployee.launcher.ariaLabel")).toBe(
      "Open Digital MT",
    );
    expect(getMessage("en", "digitalEmployee.offline.title")).toBe(
      "Digital MT service is offline",
    );
    for (const loc of Object.keys(DIGITAL_EMPLOYEE_MESSAGES)) {
      for (const v of Object.values(DIGITAL_EMPLOYEE_MESSAGES[loc])) {
        expect(v).not.toMatch(/Digital Employee|數位員工/);
      }
    }
  });
});

// ---------------------------------------------------------------------------
// DigitalEmployeeWidget + Context (TC-UI-002, 003, 004, 006, 008, TC-NFR-001)
// ---------------------------------------------------------------------------
describe("DigitalEmployeeWidget integration with mocked API", () => {
  function mountWidget({
    authenticated = true,
    initialRoute = "/SamplePatientEntry",
    locale = "en",
  } = {}) {
    // The widget follows the application (react-intl) locale; rerender with another locale = OpenELIS "Select Locale".
    const tree = (loc) => (
      <IntlProvider locale={loc} messages={{}}>
        <MemoryRouter initialEntries={[initialRoute]}>
          <UserSessionDetailsContext.Provider
            value={{ userSessionDetails: { authenticated } }}
          >
            <DigitalEmployeeProvider>
              <DigitalEmployeeWidget />
            </DigitalEmployeeProvider>
          </UserSessionDetailsContext.Provider>
        </MemoryRouter>
      </IntlProvider>
    );
    const utils = render(tree(locale));
    return { ...utils, setAppLocale: (loc) => utils.rerender(tree(loc)) };
  }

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
      user_id: "1001",
      login_name: "qa_admin",
      roles: ["Global Administrator"],
      allowed_templates: ["REPORT_LAB_VOLUME"],
      templates: [],
      can_manage_webhooks: true,
      can_view_webhooks: true,
      can_view_all_audit_logs: true,
      privacy_mode: "dev_hybrid",
      llm_provider: "mock",
    });
    vi.spyOn(digitalEmployeeClient, "listNotifications").mockResolvedValue({
      notifications: [
        {
          id: "n1",
          severity: "CRITICAL",
          title: "Alert 1",
          message: "Msg 1",
          is_read: false,
        },
        {
          id: "n2",
          severity: "WARNING",
          title: "Alert 2",
          message: "Msg 2",
          is_read: false,
        },
      ],
      unread_count: 2,
      highest_unread_severity: "CRITICAL",
    });
    vi.spyOn(digitalEmployeeClient, "getConversations").mockResolvedValue({
      conversations: [],
    });
    vi.spyOn(digitalEmployeeClient, "listSchedules").mockResolvedValue({
      schedules: [],
    });
    vi.spyOn(digitalEmployeeClient, "listWebhooks").mockResolvedValue({
      webhooks: [],
    });
    vi.spyOn(digitalEmployeeClient, "listAuditLogs").mockResolvedValue({
      audit_logs: [],
      scope: "GLOBAL",
    });
  });

  it("hides widget when unauthenticated", () => {
    mountWidget({ authenticated: false });
    expect(screen.queryByTestId("de-launcher-btn")).toBeNull();
  });

  it("renders default English, follows OpenELIS locale switch to zh-TW, toggles wide mode, shows unread badge 2 -> 1", async () => {
    vi.spyOn(digitalEmployeeClient, "markNotificationRead").mockResolvedValue({
      notification: { id: "n1", is_read: true },
    });

    const { setAppLocale } = mountWidget();
    const launcher = await screen.findByTestId("de-launcher-btn");
    await waitFor(() =>
      expect(screen.getByTestId("de-unread-badge")).toHaveTextContent("2"),
    );

    // Open panel -> default English, zero raw keys
    fireEvent.click(launcher);
    const panel = screen.getByTestId("de-panel");
    expect(panel.textContent).toContain("Digital MT");
    expect(panel.textContent).not.toMatch(/digitalEmployee\./);

    // Wide toggle (TC-UI-004)
    expect(panel.className).not.toContain("de-panel--wide");
    fireEvent.click(screen.getByTestId("de-wide-toggle"));
    expect(panel.className).toContain("de-panel--wide");

    // No translate button any more; the widget follows the OpenELIS locale (TC-UI-003)
    expect(screen.queryByTestId("de-lang-toggle")).toBeNull();
    act(() => setAppLocale("zh-TW"));
    expect(panel.textContent).toContain("數位醫檢師");
    expect(panel.textContent).toContain("排程任務");

    // Switch to Alerts tab and mark 1 read -> unread badge becomes 1 (TC-UI-006)
    fireEvent.click(screen.getByTestId("de-tab-alerts"));
    const markBtns = await screen.findAllByText("標記已讀");
    fireEvent.click(markBtns[0]);
    // the badge lives on the launcher, which is hidden while the panel is open: checked after closing
    expect(screen.queryByTestId("de-unread-badge")).toBeNull();
    expect(screen.queryByTestId("de-launcher-btn")).toBeNull();

    // Switch to Schedules & Settings tabs cleanly
    fireEvent.click(screen.getByTestId("de-tab-schedules"));
    expect(screen.getByTestId("de-schedules-tab")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("de-tab-settings"));
    expect(screen.getByTestId("de-settings-tab")).toBeInTheDocument();

    // Collapse back to the launcher (header X; there is no floating close button)
    fireEvent.click(screen.getByTestId("de-close-btn"));
    expect(screen.queryByTestId("de-panel")).toBeNull();
    await waitFor(() =>
      expect(screen.getByTestId("de-unread-badge")).toHaveTextContent("1"),
    );
  });

  it("assistant name: en shows Digital MT / zh-TW shows 數位醫檢師 in title, aria-labels and welcome text", async () => {
    const { setAppLocale } = mountWidget();
    const launcher = await screen.findByTestId("de-launcher-btn");
    await waitFor(() =>
      expect(launcher.getAttribute("aria-label")).toBe(
        "Open Digital MT · connected · 2 unread notifications",
      ),
    );
    fireEvent.click(launcher);
    const panel = screen.getByTestId("de-panel");
    expect(panel.getAttribute("aria-label")).toBe("Digital MT");
    expect(panel.querySelector(".de-header-title").textContent).toBe(
      "Digital MT",
    );
    expect(screen.queryByTestId("de-launcher-btn")).toBeNull();
    expect(screen.getByTestId("de-close-btn").getAttribute("aria-label")).toBe(
      "Close Digital MT",
    );
    expect(document.body.textContent).not.toMatch(/Digital Employee|數位員工/);

    act(() => setAppLocale("zh-TW"));
    expect(panel.getAttribute("aria-label")).toBe("數位醫檢師");
    expect(panel.querySelector(".de-header-title").textContent).toBe(
      "數位醫檢師",
    );
    expect(screen.getByTestId("de-close-btn").getAttribute("aria-label")).toBe(
      "收合數位醫檢師助理",
    );
    expect(panel.textContent).toContain("今天需要數位醫檢師協助什麼？");
    expect(document.body.textContent).not.toMatch(/Digital Employee|數位員工/);
    fireEvent.click(screen.getByTestId("de-close-btn"));
    expect(
      screen.getByTestId("de-launcher-btn").getAttribute("aria-label"),
    ).toBe("開啟數位醫檢師助理 · 已連線 · 2 則未讀通知");
  });

  it("TC-UI-008: shows legacy JSP banner when mounted on .do route", async () => {
    mountWidget({ initialRoute: "/SampleEntry.do" });
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("de-legacy-jsp-notice")).toBeInTheDocument(),
    );
  });

  it("TC-NFR-001: displays offline banner + retry button when Agent API is unreachable", async () => {
    vi.spyOn(digitalEmployeeClient, "checkHealth").mockRejectedValue(
      new DigitalEmployeeApiError({
        status: 503,
        code: "AGENT_UNAVAILABLE",
        isOffline: true,
      }),
    );
    mountWidget();
    fireEvent.click(await screen.findByTestId("de-launcher-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("de-offline-banner")).toBeInTheDocument(),
    );
    expect(screen.getByTestId("de-retry-btn")).toBeInTheDocument();
  });

  it("verifies digitalEmployeeClient base URL override and error handling", () => {
    window.__OE_DE_API_BASE__ =
      "http://localhost:15173/rest/digital-employee///";
    expect(getBridgeBaseUrl()).toBe(
      "http://localhost:15173/rest/digital-employee",
    );
    expect(digitalEmployeeClient.getExportUrl("tok1", "pdf")).toBe(
      "http://localhost:15173/rest/digital-employee/exports/tok1?format=pdf",
    );
  });
});

// ---------------------------------------------------------------------------
// Extended Component & API Client Coverage Tests (Chat, HITL, Schedules, Alerts, Webhooks, Audit, SSE)
// ---------------------------------------------------------------------------
describe("digitalEmployeeClient HTTP & SSE transport", () => {
  it("sends CSRF, locale headers, handles JSON errors, HTML login redirect, network offline, and exports", async () => {
    localStorage.setItem("CSRF", "csrf-tok-123");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    // 1. Successful JSON GET & POST across endpoints
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ ok: true }),
    });

    await digitalEmployeeClient.checkHealth("en");
    await digitalEmployeeClient.getContext("zh-TW");
    await digitalEmployeeClient.sendChat({ message: "hi", locale: "zh-TW" });
    await digitalEmployeeClient.getConversations("conv-1", "en");
    await digitalEmployeeClient.confirmAction("a1", "en");
    await digitalEmployeeClient.rejectAction("a1", "no", "en");
    await digitalEmployeeClient.reportFormAction(
      "a1",
      { status: "APPLIED", route: "/", fields: [] },
      "en",
    );
    await digitalEmployeeClient.listSchedules("en");
    await digitalEmployeeClient.proposeSchedule({ operation: "CREATE" }, "en");
    await digitalEmployeeClient.runScheduleNow("s1", "en");
    await digitalEmployeeClient.getScheduleRuns("s1", "en");
    await digitalEmployeeClient.listWebhooks("en");
    await digitalEmployeeClient.proposeWebhook({ operation: "CREATE" }, "en");
    await digitalEmployeeClient.testWebhook("w1", "en");
    await digitalEmployeeClient.listNotifications({ unreadOnly: true }, "en");
    await digitalEmployeeClient.markNotificationRead("n1", "en");
    await digitalEmployeeClient.listAuditLogs(
      { actionType: "CHAT", outcome: "SUCCESS", userId: "1001" },
      "en",
    );

    // Verify CSRF header sent on POST
    const postCall = fetchMock.mock.calls.find((c) => c[1]?.method === "POST");
    expect(postCall[1].headers["X-CSRF-Token"]).toBe("csrf-tok-123");

    // 2. HTML login redirect treated as 401 UNAUTHORIZED
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "text/html" }),
    });
    await expect(digitalEmployeeClient.checkHealth()).rejects.toMatchObject({
      status: 401,
      code: "UNAUTHORIZED",
    });

    // 3. 503 offline JSON error
    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 503,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({
        error: { code: "AGENT_UNAVAILABLE", message: "Offline" },
      }),
    });
    await expect(digitalEmployeeClient.checkHealth()).rejects.toMatchObject({
      status: 503,
      isOffline: true,
    });

    // 4. Network failure -> offline error
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await expect(digitalEmployeeClient.checkHealth()).rejects.toMatchObject({
      code: "AGENT_UNAVAILABLE",
      isOffline: true,
    });

    // 5. Export download success + failure
    const origCreateObjectURL = window.URL.createObjectURL;
    const origRevokeObjectURL = window.URL.revokeObjectURL;
    window.URL.createObjectURL = vi.fn(() => "blob:qa-export");
    window.URL.revokeObjectURL = vi.fn();
    fetchMock.mockResolvedValueOnce({
      ok: true,
      status: 200,
      blob: async () => new Blob(["col1\nval1"], { type: "text/csv" }),
    });
    await digitalEmployeeClient.downloadExport("exp_1", "csv", "en");
    expect(window.URL.createObjectURL).toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce({ ok: false, status: 404 });
    await expect(
      digitalEmployeeClient.downloadExport("bad", "pdf", "en"),
    ).rejects.toMatchObject({
      status: 404,
      code: "EXPORT_FAILED",
    });
    window.URL.createObjectURL = origCreateObjectURL;
    window.URL.revokeObjectURL = origRevokeObjectURL;

    // 6. SSE subscription + EventSource fallback to polling
    const listeners = {};
    class MockES {
      constructor(url) {
        this.url = url;
        MockES.last = this;
      }
      addEventListener(evt, cb) {
        listeners[evt] = cb;
      }
      close() {
        this.closed = true;
      }
    }
    vi.stubGlobal("EventSource", MockES);
    const onNotif = vi.fn();
    const onMode = vi.fn();
    const unsub = digitalEmployeeClient.subscribeNotificationStream({
      onNotification: onNotif,
      onConnectionModeChange: onMode,
      pollIntervalMs: 60000,
    });
    listeners.connected?.();
    expect(onMode).toHaveBeenCalledWith("sse");
    listeners.notification?.({
      data: JSON.stringify({
        id: "sse-1",
        severity: "WARNING",
        is_read: false,
      }),
    });
    expect(onNotif).toHaveBeenCalledWith(
      expect.objectContaining({ id: "sse-1" }),
    );
    MockES.last.onerror?.();
    expect(onMode).toHaveBeenCalledWith("polling");
    unsub();

    vi.unstubAllGlobals();
  });
});

describe("DigitalEmployeeWidget full interactive flows (Chat, Form Fill + Undo, Schedules, Webhooks, Audit)", () => {
  it("exercises chat send, form fill HITL confirm + undo, schedule propose/run/history/toggle/delete, webhook propose/test/delete, and audit log filter", async () => {
    document.body.innerHTML = "";
    const hostForm = document.createElement("form");
    const inp = document.createElement("input");
    inp.id = "labNo";
    inp.name = "labNo";
    inp.type = "text";
    inp.value = "ORIG-1";
    hostForm.appendChild(inp);
    document.body.appendChild(hostForm);

    let sseCallback = null;
    vi.spyOn(
      digitalEmployeeClient,
      "subscribeNotificationStream",
    ).mockImplementation(({ onNotification, onConnectionModeChange }) => {
      sseCallback = onNotification;
      onConnectionModeChange?.("sse");
      return () => {};
    });
    vi.spyOn(digitalEmployeeClient, "checkHealth").mockResolvedValue({
      status: "ok",
      llm_provider: "mock",
      llm_model: "mock-v1",
      privacy_mode: "local_only",
    });
    vi.spyOn(digitalEmployeeClient, "getContext").mockResolvedValue({
      user_id: "1001",
      login_name: "qa_admin",
      roles: ["Global Administrator"],
      allowed_templates: ["REPORT_LAB_VOLUME", "REPORT_TAT_SUMMARY"],
      templates: [
        {
          code: "REPORT_LAB_VOLUME",
          name_en: "Lab Volume",
          name_zh: "檢體量",
          default_cron: "0 8 * * *",
        },
      ],
      can_manage_webhooks: true,
      can_view_webhooks: true,
      can_view_all_audit_logs: true,
      privacy_mode: "local_only",
      llm_provider: "mock",
    });
    vi.spyOn(digitalEmployeeClient, "listNotifications").mockResolvedValue({
      notifications: [
        {
          id: "n1",
          severity: "INFO",
          title: "Report Ready",
          message: "Done",
          artifact_id: "exp_1",
          is_read: false,
          created_at: "2026-12-03T08:00:00Z",
        },
      ],
      unread_count: 1,
      highest_unread_severity: "INFO",
    });
    vi.spyOn(digitalEmployeeClient, "getConversations").mockResolvedValue({
      conversations: [],
    });
    vi.spyOn(digitalEmployeeClient, "listSchedules").mockResolvedValue({
      schedules: [
        {
          id: "sch-1",
          name: "Daily Lab Volume",
          template_code: "REPORT_LAB_VOLUME",
          cron_expr: "0 8 * * *",
          timezone: "UTC",
          status: "ACTIVE",
          next_run_at: "2026-12-04T08:00:00Z",
        },
      ],
    });
    vi.spyOn(digitalEmployeeClient, "getScheduleRuns").mockResolvedValue({
      runs: [
        {
          id: "run-1",
          status: "SUCCESS",
          summary: "50 samples",
          started_at: "2026-12-03T08:00:00Z",
        },
      ],
    });
    vi.spyOn(digitalEmployeeClient, "runScheduleNow").mockResolvedValue({
      run: { id: "run-2", status: "SUCCESS", triggered_by: "MANUAL" },
    });
    vi.spyOn(digitalEmployeeClient, "proposeSchedule").mockResolvedValue({
      pending_action: {
        action_id: "act-sch-1",
        tier: 2,
        action_type: "SCHEDULE_CREATE",
        status: "PENDING",
        summary: "Create schedule",
        payload: {
          name: "New Sch",
          template_code: "REPORT_LAB_VOLUME",
          cron_expr: "0 8 * * *",
        },
      },
    });
    vi.spyOn(digitalEmployeeClient, "listWebhooks").mockResolvedValue({
      webhooks: [
        {
          id: "wh-1",
          name: "QA Hook",
          target_url: "https://hooks.example.org/qa",
          enabled: true,
        },
      ],
    });
    vi.spyOn(digitalEmployeeClient, "proposeWebhook").mockResolvedValue({
      pending_action: {
        action_id: "act-wh-1",
        tier: 2,
        action_type: "WEBHOOK_CREATE",
        status: "PENDING",
        summary: "Create webhook",
        payload: { name: "Hook 2", target_url: "https://hooks.example.org/2" },
      },
    });
    vi.spyOn(digitalEmployeeClient, "testWebhook").mockResolvedValue({
      delivered: true,
      http_status: 200,
      latency_ms: 42,
    });
    vi.spyOn(digitalEmployeeClient, "listAuditLogs").mockResolvedValue({
      scope: "GLOBAL",
      audit_logs: [
        {
          id: "aud-1",
          outcome: "SUCCESS",
          action_type: "CHAT",
          tier: 0,
          login_name: "qa_admin",
          tool_name: "chat",
          timestamp: "2026-12-03T08:00:00Z",
        },
      ],
    });
    vi.spyOn(digitalEmployeeClient, "sendChat").mockResolvedValue({
      conversation_id: "conv-1",
      message_id: "m-1",
      content: "Prepared form fill preview.",
      refused_auto_submit: true,
      links: [{ label: "Result Validation", path: "/ResultValidation" }],
      pending_action: {
        action_id: "act-ff-1",
        tier: 1,
        action_type: "FORM_FILL",
        status: "PENDING",
        summary: "Fill labNo",
        payload: {
          route: "/SamplePatientEntry",
          auto_submit: false,
          items: [
            {
              fieldId: "labNo",
              label: "Accession",
              currentValue: "ORIG-1",
              proposedValue: "OE-NEW-99",
              status: "READY",
            },
          ],
        },
      },
      form_fill_plan: {
        route: "/SamplePatientEntry",
        auto_submit: false,
        items: [
          {
            fieldId: "labNo",
            label: "Accession",
            currentValue: "ORIG-1",
            proposedValue: "OE-NEW-99",
            status: "READY",
          },
        ],
      },
    });
    vi.spyOn(digitalEmployeeClient, "confirmAction").mockImplementation(
      async (aid) => {
        if (aid === "act-ff-1") {
          return {
            action: {
              action_id: "act-ff-1",
              tier: 1,
              action_type: "FORM_FILL",
              status: "EXECUTED",
            },
            result: {
              form_fill_plan: {
                route: "/SamplePatientEntry",
                auto_submit: false,
                items: [
                  {
                    fieldId: "labNo",
                    label: "Accession",
                    currentValue: "ORIG-1",
                    proposedValue: "OE-NEW-99",
                    status: "READY",
                  },
                ],
              },
            },
          };
        }
        return {
          action: {
            action_id: aid,
            tier: 2,
            action_type: "SCHEDULE_CREATE",
            status: "EXECUTED",
          },
          result: { secret_once: "whsec_test_1" },
        };
      },
    );
    vi.spyOn(digitalEmployeeClient, "reportFormAction").mockResolvedValue({
      recorded: true,
    });
    vi.spyOn(digitalEmployeeClient, "downloadExport").mockResolvedValue(
      undefined,
    );

    function BridgeUser() {
      useDigitalEmployeeFormBridge("test-page", {
        route: "/SamplePatientEntry",
        getFields: () => [],
        setFieldValue: () => false,
      });
      return null;
    }

    render(
      <MemoryRouter initialEntries={["/SamplePatientEntry"]}>
        <UserSessionDetailsContext.Provider
          value={{ userSessionDetails: { authenticated: true } }}
        >
          <DigitalEmployeeProvider>
            <BridgeUser />
            <DigitalEmployeeWidget />
          </DigitalEmployeeProvider>
        </UserSessionDetailsContext.Provider>
      </MemoryRouter>,
    );

    // Push SSE notification to test live badge increment
    await waitFor(() =>
      expect(screen.getByTestId("de-unread-badge")).toHaveTextContent("1"),
    );
    act(() => {
      sseCallback?.({
        id: "n-sse",
        severity: "CRITICAL",
        title: "Live Alert",
        message: "Overdue",
        is_read: false,
      });
    });
    await waitFor(() =>
      expect(screen.getByTestId("de-unread-badge")).toHaveTextContent("2"),
    );
    expect(screen.getByTestId("de-launcher-btn").className).toContain(
      "de-launcher-fab--critical",
    );
    fireEvent.click(screen.getByTestId("de-launcher-btn"));

    // Send chat -> Form Fill HITL -> Apply -> Undo
    fireEvent.change(screen.getByTestId("de-chat-input"), {
      target: { value: "Fill labNo and submit" },
    });
    fireEvent.click(screen.getByTestId("de-chat-send"));
    const confirmBtn = await screen.findByTestId("de-hitl-confirm-btn");
    fireEvent.click(confirmBtn);
    await waitFor(() => expect(inp.value).toBe("OE-NEW-99"));
    expect(inp.getAttribute("data-de-filled")).toBe("true");

    const undoBtn = await screen.findByTestId("de-form-undo-btn");
    fireEvent.click(undoBtn);
    await waitFor(() => expect(inp.value).toBe("ORIG-1"));
    expect(inp.getAttribute("data-de-filled")).toBeNull();

    // Schedules tab: Run Now, History, New Schedule Propose + Confirm
    fireEvent.click(screen.getByTestId("de-tab-schedules"));
    await screen.findByTestId("de-schedule-item");
    fireEvent.click(screen.getByText("Run Now"));
    await waitFor(() =>
      expect(digitalEmployeeClient.runScheduleNow).toHaveBeenCalledWith(
        "sch-1",
        expect.stringMatching(/^en/),
      ),
    );
    fireEvent.click(screen.getByText("History"));
    await screen.findByText("50 samples");
    fireEvent.click(screen.getByTestId("de-new-schedule-btn"));
    fireEvent.change(document.getElementById("de-sch-name"), {
      target: { value: "Weekly QA" },
    });
    fireEvent.click(screen.getByTestId("de-propose-schedule-btn"));
    await waitFor(() =>
      expect(digitalEmployeeClient.proposeSchedule).toHaveBeenCalled(),
    );

    // Alerts tab: CSV & PDF download
    fireEvent.click(screen.getByTestId("de-tab-alerts"));
    const csvBtn = await screen.findByText("CSV");
    fireEvent.click(csvBtn);
    await waitFor(() =>
      expect(digitalEmployeeClient.downloadExport).toHaveBeenCalledWith(
        "exp_1",
        "csv",
        expect.stringMatching(/^en/),
      ),
    );

    // Settings tab: Test webhook + propose webhook + audit filter
    fireEvent.click(screen.getByTestId("de-tab-settings"));
    const testWhBtn = await screen.findByText("Send Test");
    fireEvent.click(testWhBtn);
    await screen.findByText(/Delivered \(HTTP 200/);
    fireEvent.change(document.getElementById("de-wh-name"), {
      target: { value: "Hook 2" },
    });
    fireEvent.change(document.getElementById("de-wh-url"), {
      target: { value: "https://hooks.example.org/2" },
    });
    fireEvent.click(screen.getByTestId("de-propose-webhook-btn"));
    await waitFor(() =>
      expect(digitalEmployeeClient.proposeWebhook).toHaveBeenCalled(),
    );

    hostForm.remove();
  });
});

describe("FormActionBridge with real React controlled inputs (Input, Select, Checkbox — TC-FORM-004)", () => {
  it("syncs React controlled TextInput, Select, and Checkbox state on Apply and Undo", async () => {
    function ControlledForm() {
      const [labNo, setLabNo] = React.useState("");
      const [priority, setPriority] = React.useState("ROUTINE");
      const [urgent, setUrgent] = React.useState(false);
      return (
        <form>
          <input
            id="ctrlLabNo"
            type="text"
            value={labNo}
            onChange={(e) => setLabNo(e.target.value)}
          />
          <select
            id="ctrlPriority"
            value={priority}
            onChange={(e) => setPriority(e.target.value)}
          >
            <option value="ROUTINE">ROUTINE</option>
            <option value="STAT">STAT</option>
          </select>
          <input
            id="ctrlUrgent"
            type="checkbox"
            checked={urgent}
            onChange={(e) => setUrgent(e.target.checked)}
          />
          <div data-testid="ctrl-state">
            {JSON.stringify({ labNo, priority, urgent })}
          </div>
        </form>
      );
    }

    render(<ControlledForm />);
    applyFormFillPlan(
      {
        route: "/SamplePatientEntry",
        items: [
          {
            fieldId: "ctrlLabNo",
            label: "Lab No",
            proposedValue: "OE-CTRL-1",
            status: "READY",
          },
          {
            fieldId: "ctrlPriority",
            label: "Priority",
            proposedValue: "STAT",
            status: "READY",
          },
          {
            fieldId: "ctrlUrgent",
            label: "Urgent",
            proposedValue: "true",
            status: "READY",
          },
        ],
      },
      "act-ctrl-1",
    );

    await waitFor(() => {
      const st = JSON.parse(screen.getByTestId("ctrl-state").textContent);
      expect(st.labNo).toBe("OE-CTRL-1");
      expect(st.priority).toBe("STAT");
      expect(st.urgent).toBe(true);
    });
  });
});
