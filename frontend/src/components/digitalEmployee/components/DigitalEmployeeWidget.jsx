import React, { useEffect, useRef, useState } from "react";
import { useHistory } from "react-router-dom";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Search,
  Select,
  SelectItem,
  Tag,
  TextInput,
  Toggle,
} from "@carbon/react";
import {
  Activity,
  Add,
  Chat,
  Close,
  Download,
  Launch,
  Maximize,
  Minimize,
  Notification,
  Pause,
  Play,
  Renew,
  Security,
  Send,
  Settings,
  Time,
  TrashCan,
  WarningAlt,
} from "@carbon/icons-react";
import digitalEmployeeClient from "../api/digitalEmployeeClient";
import { useDigitalEmployee } from "./DigitalEmployeeContext";
import SafeMarkdown from "./SafeMarkdown";
import ChartRenderer from "./ChartRenderer";
import DigitalEmployeeAvatar from "./DigitalEmployeeAvatar";
import HitlActionCard from "./HitlActionCard";
import WeeklyRatingCard from "./WeeklyRatingCard";
import { FONT_SIZE_LEVELS, isChineseLocale } from "../i18n/messages";
import "../digitalEmployee.scss";

const DEFAULT_TEMPLATES = [
  {
    code: "REPORT_LAB_VOLUME",
    name_en: "Lab Sample & Test Volume Summary",
    name_zh: "實驗室檢體與檢驗量統計報表",
    default_cron: "0 8 * * *",
  },
  {
    code: "REPORT_TAT_SUMMARY",
    name_en: "Turnaround Time (TAT) Summary",
    name_zh: "檢驗週轉時間 (TAT) 統計報表",
    default_cron: "0 8 * * 1",
  },
  {
    code: "REPORT_PENDING_VALIDATION",
    name_en: "Pending Validation Summary",
    name_zh: "待驗證檢驗案件彙整",
    default_cron: "0 */4 * * *",
  },
  {
    code: "MONITOR_OVERDUE_TESTS",
    name_en: "Overdue Tests Monitor",
    name_zh: "逾期未完成檢驗巡檢警示",
    default_cron: "0 * * * *",
  },
  {
    code: "MONITOR_ABNORMAL_RESULTS",
    name_en: "Abnormal & Critical Results Monitor",
    name_zh: "異常與危急值結果巡檢警示",
    default_cron: "*/30 * * * *",
  },
  {
    code: "MONITOR_OPEN_NONCONFORMITIES",
    name_en: "Open Non-Conformity Events (NCE) Monitor",
    name_zh: "未結案不合格事件 (NCE) 巡檢警示",
    default_cron: "0 9 * * *",
  },
];

function formatTs(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return String(iso);
  }
}

function severityTagType(severity) {
  const s = String(severity || "INFO").toUpperCase();
  if (s === "CRITICAL") return "red";
  if (s === "WARNING") return "magenta";
  return "blue";
}

function extractQuickReplies(content) {
  if (!content || typeof content !== "string") return [];
  const markerIdx = Math.max(
    content.indexOf("建議下一步"),
    content.indexOf("也可以直接告訴我"),
    content.indexOf("也可以接著"),
    content.indexOf("Suggested next steps"),
    content.indexOf("Next you can"),
  );
  if (markerIdx < 0) return [];
  const tail = content.slice(markerIdx);
  const out = [];
  const seen = new Set();
  const re = /[「"]([^「」"\n]{4,48})[」"]/g;
  let m;
  while ((m = re.exec(tail)) !== null && out.length < 4) {
    const cmd = m[1].trim();
    if (cmd && !seen.has(cmd)) {
      seen.add(cmd);
      out.push(cmd);
    }
  }
  return out;
}

function scheduleStatusTag(status, t) {
  const s = String(status || "").toUpperCase();
  if (s === "ACTIVE")
    return {
      type: "green",
      label: t("digitalEmployee.schedules.statusActive"),
    };
  if (s === "PAUSED_AUTH_REVOKED")
    return { type: "red", label: t("digitalEmployee.schedules.statusRevoked") };
  return { type: "gray", label: t("digitalEmployee.schedules.statusPaused") };
}

export default function DigitalEmployeeWidget({ forceVisible = false }) {
  const history = useHistory();
  const {
    isAuthenticated,
    locale,
    oeLocale,
    fontSize,
    setFontSize,
    fontScale,
    t,
    isOpen,
    setIsOpen,
    isWide,
    toggleWide,
    activeTab,
    setActiveTab,
    isOffline,
    connectionState,
    agentContext,
    retryConnection,
    messages,
    isSending,
    guardLockedUntil,
    ratingDue,
    submitRating,
    skipRating,
    sendMessage,
    startNewChat,
    pageContext,
    notifications,
    unreadCount,
    highestUnreadSeverity,
    streamMode,
    refreshNotifications,
    markNotificationRead,
    schedules,
    refreshSchedules,
    webhooks,
    refreshWebhooks,
    auditLogs,
    auditScope,
    refreshAuditLogs,
    standalonePendingAction,
    setStandalonePendingAction,
    processingActionId,
    activeFillActionId,
    confirmPendingAction,
    rejectPendingAction,
    undoFormFill,
    downloadExport,
  } = useDigitalEmployee();

  // Font-size menu (header "Aa")
  const [fontMenuOpen, setFontMenuOpen] = useState(false);
  const fontMenuRef = useRef(null);
  useEffect(() => {
    if (!fontMenuOpen) return undefined;
    const onDown = (e) => {
      if (fontMenuRef.current && !fontMenuRef.current.contains(e.target)) {
        setFontMenuOpen(false);
      }
    };
    const onKey = (e) => {
      if (e.key === "Escape") setFontMenuOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [fontMenuOpen]);

  // Open / close focus management. The launcher is only rendered while the panel is closed and
  // the panel only while it is open, so focus is handed over explicitly in both directions.
  const panelRef = useRef(null);
  const launcherRef = useRef(null);
  const prevOpenRef = useRef(isOpen);
  useEffect(() => {
    const wasOpen = prevOpenRef.current;
    prevOpenRef.current = isOpen;
    if (isOpen && !wasOpen) {
      const panel = panelRef.current;
      if (!panel) return;
      const input = panel.querySelector('[data-testid="de-chat-input"]');
      const target = input && !input.disabled ? input : panel;
      target.focus({ preventScroll: true });
    } else if (!isOpen && wasOpen && launcherRef.current) {
      launcherRef.current.focus({ preventScroll: true });
    }
  }, [isOpen]);

  // Esc closes the panel when the keyboard focus is inside it. Not while an IME composition is
  // being cancelled, not when a nested control (Aa menu, Carbon dropdown / modal) already used the key.
  const onPanelKeyDown = (e) => {
    if (e.key !== "Escape") return;
    const composing =
      (e.nativeEvent && e.nativeEvent.isComposing) || e.keyCode === 229;
    if (e.defaultPrevented || composing) return;
    if (fontMenuOpen) return; // the Aa menu closes itself first
    if (e.target && e.target.closest && e.target.closest(".cds--modal")) return;
    e.stopPropagation();
    setIsOpen(false);
  };

  // Chat composer state
  const [chatInput, setChatInput] = useState("");
  const messagesEndRef = useRef(null);

  // Schedules tab state
  const [scheduleSearch, setScheduleSearch] = useState("");
  const [showNewSchedule, setShowNewSchedule] = useState(false);
  const [schName, setSchName] = useState("");
  const [schTemplate, setSchTemplate] = useState("REPORT_TAT_SUMMARY");
  const [schCron, setSchCron] = useState("0 8 * * 1");
  const [schTz, setSchTz] = useState("UTC");
  const [schError, setSchError] = useState("");
  const [schInfo, setSchInfo] = useState("");
  const [runningScheduleId, setRunningScheduleId] = useState(null);
  const [expandedRuns, setExpandedRuns] = useState({});

  // Alerts tab state
  const [unreadOnly, setUnreadOnly] = useState(false);

  // Settings & Audit tab state
  const [whName, setWhName] = useState("");
  const [whUrl, setWhUrl] = useState("");
  const [whError, setWhError] = useState("");
  const [whTestResults, setWhTestResults] = useState({});
  const [testingWhId, setTestingWhId] = useState(null);
  const [auditOutcomeFilter, setAuditOutcomeFilter] = useState("");
  // Model / vendor / privacy mode: administrators only, fetched from the admin
  // endpoint. Ordinary users never receive these values from any API.
  const [runtimeInfo, setRuntimeInfo] = useState(null);

  // Auto-scroll chat to latest message
  useEffect(() => {
    if (isOpen && activeTab === "chat" && messagesEndRef.current) {
      messagesEndRef.current.scrollIntoView({ behavior: "smooth" });
    }
  }, [isOpen, activeTab, messages.length, isSending]);

  useEffect(() => {
    if (
      !isOpen ||
      activeTab !== "settings" ||
      !agentContext?.can_view_runtime_info
    ) {
      setRuntimeInfo(null);
      return undefined;
    }
    let cancelled = false;
    digitalEmployeeClient
      .getAssistantRuntime(locale)
      .then((info) => {
        if (!cancelled) setRuntimeInfo(info || null);
      })
      .catch(() => {
        if (!cancelled) setRuntimeInfo(null);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, activeTab, agentContext?.can_view_runtime_info, locale]);

  // Load tab data lazily when opened/switched
  useEffect(() => {
    if (!isOpen || (!isAuthenticated && !forceVisible)) return;
    if (activeTab === "schedules") {
      refreshSchedules();
    } else if (activeTab === "alerts") {
      refreshNotifications({ unreadOnly });
    } else if (activeTab === "settings") {
      if (
        agentContext?.can_view_webhooks ||
        agentContext?.can_manage_webhooks
      ) {
        refreshWebhooks();
      }
      refreshAuditLogs({ outcome: auditOutcomeFilter || undefined });
    }
  }, [
    isOpen,
    activeTab,
    isAuthenticated,
    forceVisible,
    unreadOnly,
    auditOutcomeFilter,
    agentContext?.can_view_webhooks,
    agentContext?.can_manage_webhooks,
    refreshSchedules,
    refreshNotifications,
    refreshWebhooks,
    refreshAuditLogs,
  ]);

  if (!isAuthenticated && !forceVisible) {
    return null;
  }

  const handleChatSubmit = (e) => {
    e?.preventDefault();
    if (!chatInput.trim() || isSending) return;
    const text = chatInput;
    setChatInput("");
    sendMessage(text);
  };

  const handleChatKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleChatSubmit();
    }
  };

  const handleDeepLink = (path) => {
    if (!path || typeof path !== "string") return;
    if (path.startsWith("/") && history && typeof history.push === "function") {
      history.push(path);
    }
  };

  const handleProposeNewSchedule = async (e) => {
    e.preventDefault();
    setSchError("");
    setSchInfo("");
    try {
      const resp = await digitalEmployeeClient.proposeSchedule(
        {
          operation: "CREATE",
          name: schName.trim() || schTemplate,
          template_code: schTemplate,
          cron_expr: schCron.trim(),
          timezone: schTz.trim() || "UTC",
        },
        oeLocale,
      );
      if (resp?.pending_action) {
        setStandalonePendingAction(resp.pending_action);
        setShowNewSchedule(false);
        setSchName("");
      }
    } catch (err) {
      setSchError(
        (isChineseLocale(oeLocale)
          ? err?.localizedMessage || err?.message
          : err?.message) || "Failed to propose schedule",
      );
    }
  };

  const handleScheduleToggleProposal = async (sch) => {
    setSchError("");
    setSchInfo("");
    const nextStatus = sch.status === "ACTIVE" ? "PAUSED" : "ACTIVE";
    try {
      const resp = await digitalEmployeeClient.proposeSchedule(
        {
          operation: "TOGGLE",
          schedule_id: sch.id,
          status: nextStatus,
        },
        oeLocale,
      );
      if (resp?.pending_action) {
        setStandalonePendingAction(resp.pending_action);
      }
    } catch (err) {
      setSchError(
        (isChineseLocale(oeLocale)
          ? err?.localizedMessage || err?.message
          : err?.message) || "Failed to propose schedule toggle",
      );
    }
  };

  const handleScheduleDeleteProposal = async (sch) => {
    setSchError("");
    setSchInfo("");
    try {
      const resp = await digitalEmployeeClient.proposeSchedule(
        {
          operation: "DELETE",
          schedule_id: sch.id,
        },
        oeLocale,
      );
      if (resp?.pending_action) {
        setStandalonePendingAction(resp.pending_action);
      }
    } catch (err) {
      setSchError(
        (isChineseLocale(oeLocale)
          ? err?.localizedMessage || err?.message
          : err?.message) || "Failed to propose schedule deletion",
      );
    }
  };

  const handleRunScheduleNow = async (schId) => {
    setRunningScheduleId(schId);
    setSchError("");
    setSchInfo("");
    try {
      const resp = await digitalEmployeeClient.runScheduleNow(schId, oeLocale);
      const runStatus = resp?.run?.status || "SUCCESS";
      setSchInfo(
        t("digitalEmployee.schedules.runTriggered", { status: runStatus }),
      );
      refreshSchedules();
      refreshNotifications();
      if (expandedRuns[schId]) {
        const runsResp = await digitalEmployeeClient.getScheduleRuns(
          schId,
          oeLocale,
        );
        setExpandedRuns((prev) => ({ ...prev, [schId]: runsResp?.runs || [] }));
      }
    } catch (err) {
      setSchError(
        (isChineseLocale(oeLocale)
          ? err?.localizedMessage || err?.message
          : err?.message) || "Manual run failed",
      );
    } finally {
      setRunningScheduleId(null);
    }
  };

  const handleToggleRunsHistory = async (schId) => {
    if (expandedRuns[schId]) {
      setExpandedRuns((prev) => {
        const next = { ...prev };
        delete next[schId];
        return next;
      });
      return;
    }
    try {
      const resp = await digitalEmployeeClient.getScheduleRuns(schId, oeLocale);
      setExpandedRuns((prev) => ({ ...prev, [schId]: resp?.runs || [] }));
    } catch (err) {
      setSchError(
        err?.localizedMessage || err?.message || "Failed to load run history",
      );
    }
  };

  const handleProposeWebhook = async (e) => {
    e.preventDefault();
    setWhError("");
    try {
      const resp = await digitalEmployeeClient.proposeWebhook(
        {
          operation: "CREATE",
          name: whName.trim() || "Lab Alert Webhook",
          target_url: whUrl.trim(),
          enabled: true,
        },
        oeLocale,
      );
      if (resp?.pending_action) {
        setStandalonePendingAction(resp.pending_action);
        setWhName("");
        setWhUrl("");
      }
    } catch (err) {
      setWhError(
        (isChineseLocale(oeLocale)
          ? err?.localizedMessage || err?.message
          : err?.message) || "Failed to propose webhook",
      );
    }
  };

  const handleDeleteWebhookProposal = async (wh) => {
    setWhError("");
    try {
      const resp = await digitalEmployeeClient.proposeWebhook(
        {
          operation: "DELETE",
          webhook_id: wh.id,
        },
        oeLocale,
      );
      if (resp?.pending_action) {
        setStandalonePendingAction(resp.pending_action);
      }
    } catch (err) {
      setWhError(
        (isChineseLocale(oeLocale)
          ? err?.localizedMessage || err?.message
          : err?.message) || "Failed to propose webhook deletion",
      );
    }
  };

  const handleTestWebhook = async (whId) => {
    setTestingWhId(whId);
    setWhError("");
    try {
      const resp = await digitalEmployeeClient.testWebhook(whId, oeLocale);
      setWhTestResults((prev) => ({ ...prev, [whId]: resp }));
    } catch (err) {
      setWhTestResults((prev) => ({
        ...prev,
        [whId]: {
          delivered: false,
          error: err?.localizedMessage || err?.message || "Test failed",
        },
      }));
    } finally {
      setTestingWhId(null);
    }
  };

  const templateOptions =
    Array.isArray(agentContext?.templates) && agentContext.templates.length > 0
      ? agentContext.templates
      : DEFAULT_TEMPLATES;

  const filteredSchedules = schedules.filter((sch) => {
    if (!scheduleSearch.trim()) return true;
    const q = scheduleSearch.toLowerCase();
    return (
      String(sch.name || "")
        .toLowerCase()
        .includes(q) ||
      String(sch.template_code || "")
        .toLowerCase()
        .includes(q) ||
      String(sch.cron_expr || "")
        .toLowerCase()
        .includes(q)
    );
  });

  const assistantStatusLabel =
    connectionState === "offline" || isOffline
      ? t("digitalEmployee.settings.assistantOffline")
      : t("digitalEmployee.settings.assistantConnected");

  const preValidationPrompt =
    (locale || "").toLowerCase().startsWith("zh")
      ? "幫我整理待驗證檢體的優先分流與通報草稿"
      : "Prepare pre-validation triage and notification drafts";

  const quickPrompts = [
    ...(String(pageContext?.route || "").includes("validation")
      ? [preValidationPrompt]
      : []),
    t("digitalEmployee.chat.prompt.volume"),
    t("digitalEmployee.chat.prompt.tat"),
    t("digitalEmployee.chat.prompt.overdue"),
    t("digitalEmployee.chat.prompt.schedule"),
    t("digitalEmployee.chat.prompt.formFill"),
    t("digitalEmployee.chat.prompt.todo"),
    ...(!String(pageContext?.route || "").includes("validation")
      ? [preValidationPrompt]
      : []),
  ];

  const launcherAlertClass =
    unreadCount > 0 && highestUnreadSeverity === "CRITICAL"
      ? "de-launcher-fab--critical"
      : unreadCount > 0 && highestUnreadSeverity === "WARNING"
        ? "de-launcher-fab--warning"
        : "";

  // Accessible name: action + connection (never colour alone) + unread count.
  const launcherLabel = [
    t("digitalEmployee.launcher.ariaLabel"),
    connectionState === "online"
      ? t("digitalEmployee.launcher.connected")
      : connectionState === "offline"
        ? t("digitalEmployee.launcher.offline")
        : "",
    unreadCount > 0
      ? t("digitalEmployee.launcher.unread", {
          count: unreadCount > 99 ? "99+" : unreadCount,
        })
      : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const standaloneIsSchedule = String(
    standalonePendingAction?.action_type || "",
  ).startsWith("SCHEDULE_");
  const standaloneIsWebhook = String(
    standalonePendingAction?.action_type || "",
  ).startsWith("WEBHOOK_");

  return (
    <div
      className="de-widget-root"
      data-de-widget="true"
      data-de-font-size={fontSize}
      lang={locale}
      style={{ "--de-fs": fontScale }}
    >
      {isOpen && (
        <section
          className={`de-panel ${isWide ? "de-panel--wide" : ""}`}
          data-testid="de-panel"
          role="dialog"
          aria-modal="false"
          aria-label={t("digitalEmployee.title")}
          tabIndex={-1}
          ref={panelRef}
          onKeyDown={onPanelKeyDown}
        >
          {/* Header */}
          <header className="de-panel-header">
            <div className="de-header-brand">
              <div className="de-header-icon">
                <DigitalEmployeeAvatar testId="de-header-avatar" />
              </div>
              <div className="de-header-titles">
                <div className="de-header-title-row">
                  <span className="de-header-title">
                    {t("digitalEmployee.title")}
                  </span>
                  <span
                    className={`de-status-dot ${isOffline ? "de-status-dot--offline" : "de-status-dot--online"}`}
                    data-testid="de-status-dot"
                    role="img"
                    aria-label={
                      isOffline
                        ? t("digitalEmployee.status.offline")
                        : t("digitalEmployee.status.online")
                    }
                    title={
                      isOffline
                        ? t("digitalEmployee.status.offline")
                        : t("digitalEmployee.status.online")
                    }
                  />
                </div>
              </div>
            </div>

            <div className="de-header-controls">
              <div className="de-fontsize" ref={fontMenuRef}>
                <button
                  type="button"
                  className="de-icon-btn de-fontsize-btn"
                  onClick={() => setFontMenuOpen((v) => !v)}
                  aria-label={t("digitalEmployee.header.fontSizeAria")}
                  title={t("digitalEmployee.header.fontSize")}
                  aria-haspopup="menu"
                  aria-expanded={fontMenuOpen}
                  data-testid="de-fontsize-btn"
                >
                  <span className="de-fontsize-glyph" aria-hidden="true">
                    Aa
                  </span>
                </button>
                {fontMenuOpen && (
                  <div
                    className="de-fontsize-menu"
                    role="menu"
                    aria-label={t("digitalEmployee.header.fontSize")}
                    data-testid="de-fontsize-menu"
                  >
                    <div className="de-fontsize-menu-title">
                      {t("digitalEmployee.header.fontSize")}
                    </div>
                    {FONT_SIZE_LEVELS.map((lvl) => (
                      <button
                        key={lvl.id}
                        type="button"
                        role="menuitemradio"
                        aria-checked={fontSize === lvl.id}
                        className={`de-fontsize-item ${fontSize === lvl.id ? "de-fontsize-item--active" : ""}`}
                        onClick={() => {
                          setFontSize(lvl.id);
                          setFontMenuOpen(false);
                        }}
                        data-testid={`de-fontsize-${lvl.id}`}
                      >
                        <span
                          className="de-fontsize-sample"
                          style={{ fontSize: `${13 * lvl.scale}px` }}
                          aria-hidden="true"
                        >
                          A
                        </span>
                        <span>{t(`digitalEmployee.fontSize.${lvl.id}`)}</span>
                        {fontSize === lvl.id && (
                          <span
                            className="de-fontsize-check"
                            aria-hidden="true"
                          >
                            ✓
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <button
                type="button"
                className="de-icon-btn"
                onClick={toggleWide}
                aria-label={
                  isWide
                    ? t("digitalEmployee.header.collapseNarrow")
                    : t("digitalEmployee.header.expandWide")
                }
                title={
                  isWide
                    ? t("digitalEmployee.header.collapseNarrow")
                    : t("digitalEmployee.header.expandWide")
                }
                data-testid="de-wide-toggle"
              >
                {isWide ? <Minimize size={16} /> : <Maximize size={16} />}
              </button>
              <button
                type="button"
                className="de-icon-btn"
                onClick={() => setIsOpen(false)}
                aria-label={t("digitalEmployee.launcher.closeAriaLabel")}
                title={t("digitalEmployee.header.close")}
                data-testid="de-close-btn"
              >
                <Close size={16} />
              </button>
            </div>
          </header>

          {/* Offline Degradation Banner (NFR-002) */}
          {isOffline && (
            <div
              className="de-offline-banner"
              data-testid="de-offline-banner"
              role="alert"
            >
              <div className="de-offline-text">
                <strong>
                  <WarningAlt size={14} /> {t("digitalEmployee.offline.title")}
                </strong>
                <span>{t("digitalEmployee.offline.description")}</span>
              </div>
              <Button
                kind="ghost"
                size="sm"
                renderIcon={Renew}
                onClick={retryConnection}
                data-testid="de-retry-btn"
              >
                {t("digitalEmployee.offline.retry")}
              </Button>
            </div>
          )}

          {/* 4-Tab Bar (FR-001.2) */}
          <nav className="de-tabs-bar" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "chat"}
              className={`de-tab-btn ${activeTab === "chat" ? "de-tab-btn--active" : ""}`}
              onClick={() => setActiveTab("chat")}
              data-testid="de-tab-chat"
            >
              <Chat size={14} />
              <span>{t("digitalEmployee.tabs.chat")}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "schedules"}
              className={`de-tab-btn ${activeTab === "schedules" ? "de-tab-btn--active" : ""}`}
              onClick={() => setActiveTab("schedules")}
              data-testid="de-tab-schedules"
            >
              <Time size={14} />
              <span>{t("digitalEmployee.tabs.schedules")}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "alerts"}
              className={`de-tab-btn ${activeTab === "alerts" ? "de-tab-btn--active" : ""}`}
              onClick={() => setActiveTab("alerts")}
              data-testid="de-tab-alerts"
            >
              <Notification size={14} />
              <span>{t("digitalEmployee.tabs.alerts")}</span>
              {unreadCount > 0 && (
                <span className="de-tab-count">
                  {unreadCount > 99 ? "99+" : unreadCount}
                </span>
              )}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "settings"}
              className={`de-tab-btn ${activeTab === "settings" ? "de-tab-btn--active" : ""}`}
              onClick={() => setActiveTab("settings")}
              data-testid="de-tab-settings"
            >
              <Settings size={14} />
              <span>{t("digitalEmployee.tabs.settings")}</span>
            </button>
          </nav>

          {/* TAB 1: CHAT */}
          {activeTab === "chat" && (
            <div className="de-tab-content de-chat-tab">
              <div className="de-page-context-bar">
                {pageContext?.isLegacyPage ? (
                  <div
                    className="de-legacy-notice"
                    data-testid="de-legacy-jsp-notice"
                  >
                    <WarningAlt size={14} />
                    <span>{t("digitalEmployee.chat.legacyNotice")}</span>
                  </div>
                ) : (
                  <div className="de-context-row">
                    <span
                      className="de-context-pill"
                      title={pageContext?.route || "/"}
                    >
                      {t("digitalEmployee.chat.pageContextBadge", {
                        route: pageContext?.route || "/",
                        count: pageContext?.fields?.length || 0,
                      })}
                    </span>
                    {messages.length > 0 && (
                      <button
                        type="button"
                        className="de-link-btn"
                        onClick={startNewChat}
                        data-testid="de-new-chat-btn"
                      >
                        {t("digitalEmployee.header.newChat")}
                      </button>
                    )}
                  </div>
                )}
              </div>

              <div className="de-chat-messages" data-testid="de-chat-messages">
                {ratingDue && !guardLockedUntil && (
                  <WeeklyRatingCard
                    t={t}
                    onSubmit={submitRating}
                    onSkip={skipRating}
                  />
                )}
                {messages.length === 0 ? (
                  <div className="de-chat-welcome">
                    <h4>{t("digitalEmployee.chat.welcomeTitle")}</h4>
                    <p>{t("digitalEmployee.chat.welcomeSubtitle")}</p>
                    <div className="de-quick-prompts-label">
                      {t("digitalEmployee.chat.quickPromptsLabel")}
                    </div>
                    <div className="de-quick-prompts">
                      {quickPrompts.map((promptText, idx) => (
                        <button
                          key={`qp-${idx}`}
                          type="button"
                          className="de-quick-prompt-chip"
                          disabled={isSending}
                          onClick={() => sendMessage(promptText)}
                        >
                          {promptText}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  messages.map((msg) => {
                    const isUser = msg.role === "user";
                    const paId =
                      msg.pendingAction?.action_id || msg.pendingAction?.id;
                    return (
                      <div
                        key={msg.id}
                        className={`de-msg de-msg--${isUser ? "user" : "assistant"} ${
                          msg.isError ? "de-msg--error" : ""
                        }`}
                      >
                        <div className="de-msg-bubble">
                          {isUser ? (
                            <div className="de-msg-user-text">
                              {msg.content}
                            </div>
                          ) : (
                            <>
                              <SafeMarkdown content={msg.content} />
                              {(() => {
                                const chips = extractQuickReplies(msg.content);
                                if (!chips.length) return null;
                                return (
                                  <div
                                    className="de-quick-prompts"
                                    style={{ marginTop: "0.5rem" }}
                                    data-testid="de-followup-chips"
                                  >
                                    {chips.map((cmd, cIdx) => (
                                      <button
                                        key={`fq-${cIdx}`}
                                        type="button"
                                        className="de-quick-prompt-chip"
                                        disabled={isSending}
                                        onClick={() => sendMessage(cmd)}
                                      >
                                        {cmd}
                                      </button>
                                    ))}
                                  </div>
                                );
                              })()}
                            </>
                          )}

                          {msg.refusedAutoSubmit && (
                            <div className="de-safety-callout">
                              <Security size={14} />
                              <span>
                                {t("digitalEmployee.chat.noAutoSubmitNotice")}
                              </span>
                            </div>
                          )}

                          {Array.isArray(msg.links) && msg.links.length > 0 && (
                            <div className="de-deep-links">
                              {msg.links.map((lnk, idx) => (
                                <Button
                                  key={`lnk-${idx}`}
                                  kind="tertiary"
                                  size="sm"
                                  renderIcon={Launch}
                                  onClick={() =>
                                    handleDeepLink(lnk.path || lnk.route)
                                  }
                                  data-testid="de-deep-link"
                                >
                                  {t("digitalEmployee.chat.navigateTo", {
                                    label: lnk.label || lnk.path,
                                  })}
                                </Button>
                              ))}
                            </div>
                          )}

                          {msg.analytics && (
                            <ChartRenderer
                              analytics={msg.analytics}
                              locale={locale}
                              onDownloadExport={downloadExport}
                            />
                          )}

                          {msg.pendingAction && (
                            <HitlActionCard
                              pendingAction={msg.pendingAction}
                              formFillPlan={msg.formFillPlan}
                              locale={locale}
                              onConfirm={confirmPendingAction}
                              onReject={rejectPendingAction}
                              onUndoFill={undoFormFill}
                              canUndo={Boolean(
                                paId && activeFillActionId === paId,
                              )}
                              isProcessing={Boolean(
                                paId && processingActionId === paId,
                              )}
                            />
                          )}
                        </div>
                      </div>
                    );
                  })
                )}

                {isSending && (
                  <div className="de-msg de-msg--assistant">
                    <div className="de-msg-bubble de-msg-thinking">
                      <InlineLoading
                        description={t("digitalEmployee.chat.thinking")}
                      />
                    </div>
                  </div>
                )}
                <div ref={messagesEndRef} />
              </div>

              {guardLockedUntil && (
                <div
                  className="de-guard-lock"
                  role="alert"
                  data-testid="de-guard-lock"
                >
                  {t("digitalEmployee.guard.locked", {
                    time: new Date(guardLockedUntil).toLocaleString(),
                  })}
                </div>
              )}
              <form className="de-chat-composer" onSubmit={handleChatSubmit}>
                <textarea
                  className="de-chat-input"
                  rows={2}
                  value={chatInput}
                  onChange={(e) => setChatInput(e.target.value)}
                  onKeyDown={handleChatKeyDown}
                  placeholder={
                    guardLockedUntil
                      ? t("digitalEmployee.guard.lockedPlaceholder")
                      : t("digitalEmployee.chat.placeholder")
                  }
                  disabled={isSending || Boolean(guardLockedUntil)}
                  data-testid="de-chat-input"
                />
                <Button
                  kind="primary"
                  size="md"
                  type="submit"
                  renderIcon={Send}
                  disabled={
                    isSending || Boolean(guardLockedUntil) || !chatInput.trim()
                  }
                  className="de-chat-send-btn"
                  data-testid="de-chat-send"
                >
                  {t("digitalEmployee.chat.send")}
                </Button>
              </form>
            </div>
          )}

          {/* TAB 2: SCHEDULES */}
          {activeTab === "schedules" && (
            <div
              className="de-tab-content de-scroll-body"
              data-testid="de-schedules-tab"
            >
              <div className="de-toolbar">
                <Search
                  size="sm"
                  labelText={t("digitalEmployee.schedules.searchPlaceholder")}
                  placeholder={t("digitalEmployee.schedules.searchPlaceholder")}
                  value={scheduleSearch}
                  onChange={(e) => setScheduleSearch(e.target.value)}
                />
                <Button
                  kind="ghost"
                  size="sm"
                  hasIconOnly
                  iconDescription={t("digitalEmployee.schedules.refresh")}
                  renderIcon={Renew}
                  onClick={refreshSchedules}
                />
                <Button
                  kind="primary"
                  size="sm"
                  renderIcon={Add}
                  onClick={() => setShowNewSchedule((v) => !v)}
                  data-testid="de-new-schedule-btn"
                >
                  {showNewSchedule
                    ? t("digitalEmployee.schedules.cancelNew")
                    : t("digitalEmployee.schedules.newSchedule")}
                </Button>
              </div>

              {schError && (
                <InlineNotification
                  kind="error"
                  lowContrast
                  hideCloseButton
                  title={schError}
                  className="de-inline-notif"
                />
              )}
              {schInfo && (
                <InlineNotification
                  kind="success"
                  lowContrast
                  hideCloseButton
                  title={schInfo}
                  className="de-inline-notif"
                />
              )}

              {showNewSchedule && (
                <form
                  className="de-subform"
                  onSubmit={handleProposeNewSchedule}
                >
                  <TextInput
                    id="de-sch-name"
                    size="sm"
                    labelText={t("digitalEmployee.schedules.nameLabel")}
                    placeholder={t("digitalEmployee.schedules.namePlaceholder")}
                    value={schName}
                    onChange={(e) => setSchName(e.target.value)}
                    required
                  />
                  <Select
                    id="de-sch-template"
                    size="sm"
                    labelText={t("digitalEmployee.schedules.templateLabel")}
                    value={schTemplate}
                    onChange={(e) => {
                      const code = e.target.value;
                      setSchTemplate(code);
                      const found = templateOptions.find(
                        (tpl) => tpl.code === code,
                      );
                      if (found?.default_cron) setSchCron(found.default_cron);
                    }}
                  >
                    {templateOptions.map((tpl) => (
                      <SelectItem
                        key={tpl.code}
                        value={tpl.code}
                        text={`${isChineseLocale(oeLocale) ? tpl.name_zh || tpl.name_en : tpl.name_en} (${tpl.code})`}
                      />
                    ))}
                  </Select>
                  <div className="de-subform-row">
                    <TextInput
                      id="de-sch-cron"
                      size="sm"
                      labelText={t("digitalEmployee.schedules.cronLabel")}
                      value={schCron}
                      onChange={(e) => setSchCron(e.target.value)}
                      required
                    />
                    <TextInput
                      id="de-sch-tz"
                      size="sm"
                      labelText={t("digitalEmployee.schedules.timezoneLabel")}
                      value={schTz}
                      onChange={(e) => setSchTz(e.target.value)}
                    />
                  </div>
                  <Button
                    kind="primary"
                    size="sm"
                    type="submit"
                    data-testid="de-propose-schedule-btn"
                  >
                    {t("digitalEmployee.schedules.proposeBtn")}
                  </Button>
                </form>
              )}

              {standalonePendingAction && standaloneIsSchedule && (
                <HitlActionCard
                  pendingAction={standalonePendingAction}
                  locale={locale}
                  onConfirm={confirmPendingAction}
                  onReject={rejectPendingAction}
                  isProcessing={
                    processingActionId ===
                    (standalonePendingAction.action_id ||
                      standalonePendingAction.id)
                  }
                />
              )}

              {filteredSchedules.length === 0 ? (
                <div className="de-empty-state">
                  {t("digitalEmployee.schedules.empty")}
                </div>
              ) : (
                <div className="de-card-list">
                  {filteredSchedules.map((sch) => {
                    const st = scheduleStatusTag(sch.status, t);
                    const runs = expandedRuns[sch.id];
                    return (
                      <div
                        key={sch.id}
                        className="de-item-card"
                        data-testid="de-schedule-item"
                      >
                        <div className="de-item-card-top">
                          <div>
                            <div className="de-item-title">{sch.name}</div>
                            <div className="de-item-meta">
                              <code>{sch.template_code}</code> ·{" "}
                              <code>{sch.cron_expr}</code> ({sch.timezone})
                            </div>
                            {sch.next_run_at && (
                              <div className="de-item-meta">
                                {t("digitalEmployee.schedules.nextRun")}:{" "}
                                {formatTs(sch.next_run_at)}
                              </div>
                            )}
                          </div>
                          <Tag size="sm" type={st.type}>
                            {st.label}
                          </Tag>
                        </div>
                        <div className="de-item-actions">
                          <Button
                            kind="tertiary"
                            size="sm"
                            renderIcon={Play}
                            disabled={runningScheduleId === sch.id}
                            onClick={() => handleRunScheduleNow(sch.id)}
                          >
                            {t("digitalEmployee.schedules.runNow")}
                          </Button>
                          <Button
                            kind="ghost"
                            size="sm"
                            renderIcon={Activity}
                            onClick={() => handleToggleRunsHistory(sch.id)}
                          >
                            {runs
                              ? t("digitalEmployee.schedules.hideHistory")
                              : t("digitalEmployee.schedules.history")}
                          </Button>
                          <Button
                            kind="ghost"
                            size="sm"
                            renderIcon={sch.status === "ACTIVE" ? Pause : Play}
                            onClick={() => handleScheduleToggleProposal(sch)}
                          >
                            {sch.status === "ACTIVE"
                              ? t("digitalEmployee.schedules.pause")
                              : t("digitalEmployee.schedules.resume")}
                          </Button>
                          <Button
                            kind="ghost"
                            size="sm"
                            hasIconOnly
                            className="de-danger-icon-btn"
                            iconDescription={t(
                              "digitalEmployee.schedules.delete",
                            )}
                            renderIcon={TrashCan}
                            onClick={() => handleScheduleDeleteProposal(sch)}
                          />
                        </div>

                        {runs && (
                          <div className="de-runs-history">
                            {runs.length === 0 ? (
                              <div className="de-item-meta">
                                {t("digitalEmployee.schedules.noRuns")}
                              </div>
                            ) : (
                              runs.slice(0, 10).map((r) => (
                                <div key={r.id} className="de-run-row">
                                  <Tag
                                    size="sm"
                                    type={
                                      r.status === "SUCCESS"
                                        ? "green"
                                        : r.status === "FAILED"
                                          ? "red"
                                          : "warm-gray"
                                    }
                                  >
                                    {r.status}
                                  </Tag>
                                  <span className="de-run-summary">
                                    {r.summary || r.error_message || "-"}
                                  </span>
                                  <span className="de-run-time">
                                    {formatTs(r.started_at)}
                                  </span>
                                </div>
                              ))
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* TAB 3: ALERTS & REPORTS */}
          {activeTab === "alerts" && (
            <div
              className="de-tab-content de-scroll-body"
              data-testid="de-alerts-tab"
            >
              <div className="de-toolbar de-toolbar--between">
                <Tag
                  size="sm"
                  type={streamMode === "sse" ? "green" : "cool-gray"}
                >
                  {streamMode === "sse"
                    ? t("digitalEmployee.alerts.sseConnected")
                    : t("digitalEmployee.alerts.ssePolling")}
                </Tag>
                <div className="de-toolbar-right">
                  <Toggle
                    id="de-unread-only-toggle"
                    size="sm"
                    labelA={t("digitalEmployee.alerts.unreadOnly")}
                    labelB={t("digitalEmployee.alerts.unreadOnly")}
                    toggled={unreadOnly}
                    onToggle={(checked) => setUnreadOnly(checked)}
                  />
                  <Button
                    kind="ghost"
                    size="sm"
                    hasIconOnly
                    iconDescription={t("digitalEmployee.alerts.refresh")}
                    renderIcon={Renew}
                    onClick={() => refreshNotifications({ unreadOnly })}
                  />
                </div>
              </div>

              {notifications.length === 0 ? (
                <div className="de-empty-state">
                  {t("digitalEmployee.alerts.empty")}
                </div>
              ) : (
                <div className="de-card-list">
                  {notifications.map((n) => (
                    <div
                      key={n.id}
                      className={`de-item-card ${n.is_read ? "de-item-card--read" : "de-item-card--unread"}`}
                      data-testid="de-notification-item"
                    >
                      <div className="de-item-card-top">
                        <div className="de-item-title-row">
                          <Tag size="sm" type={severityTagType(n.severity)}>
                            {n.severity || "INFO"}
                          </Tag>
                          <span className="de-item-title">{n.title}</span>
                        </div>
                        <span className="de-item-meta">
                          {formatTs(n.created_at)}
                        </span>
                      </div>
                      <p className="de-item-body">{n.message}</p>
                      <div className="de-item-actions">
                        {!n.is_read ? (
                          <Button
                            kind="ghost"
                            size="sm"
                            onClick={() => markNotificationRead(n.id)}
                          >
                            {t("digitalEmployee.alerts.markRead")}
                          </Button>
                        ) : (
                          <Tag size="sm" type="gray">
                            {t("digitalEmployee.alerts.read")}
                          </Tag>
                        )}
                        {n.artifact_id && (
                          <>
                            <Button
                              kind="tertiary"
                              size="sm"
                              renderIcon={Download}
                              onClick={() =>
                                downloadExport(n.artifact_id, "csv")
                              }
                            >
                              {t("digitalEmployee.alerts.downloadCsv")}
                            </Button>
                            <Button
                              kind="tertiary"
                              size="sm"
                              renderIcon={Download}
                              onClick={() =>
                                downloadExport(n.artifact_id, "pdf")
                              }
                            >
                              {t("digitalEmployee.alerts.downloadPdf")}
                            </Button>
                          </>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 4: SETTINGS & AUDIT */}
          {activeTab === "settings" && (
            <div
              className="de-tab-content de-scroll-body"
              data-testid="de-settings-tab"
            >
              {/* System Environment Card */}
              <div className="de-section-card">
                <h5 className="de-section-title">
                  {t("digitalEmployee.settings.systemInfo")}
                </h5>
                <dl className="de-env-grid">
                  <div>
                    <dt>{t("digitalEmployee.settings.assistant")}</dt>
                    <dd data-testid="de-assistant-status">
                      {assistantStatusLabel}
                    </dd>
                  </div>
                  <div>
                    <dt>{t("digitalEmployee.settings.roles")}</dt>
                    <dd className="de-role-tags">
                      {(agentContext?.roles || []).map((r) => (
                        <Tag key={r} size="sm" type="cool-gray">
                          {r}
                        </Tag>
                      ))}
                    </dd>
                  </div>
                </dl>
                {agentContext?.can_view_runtime_info && runtimeInfo && (
                  <div data-testid="de-admin-runtime">
                    <h6 className="de-section-title">
                      {t("digitalEmployee.settings.adminRuntimeTitle")}
                    </h6>
                    <dl className="de-env-grid">
                      <div>
                        <dt>{t("digitalEmployee.settings.provider")}</dt>
                        <dd>
                          <code>{runtimeInfo.llm_provider}</code>
                          {runtimeInfo.llm_model
                            ? ` (${runtimeInfo.llm_model})`
                            : ""}
                        </dd>
                      </div>
                      <div>
                        <dt>{t("digitalEmployee.settings.privacyMode")}</dt>
                        <dd>
                          {runtimeInfo.privacy_mode === "local_only"
                            ? t("digitalEmployee.status.privacyLocal")
                            : t("digitalEmployee.status.privacyHybrid")}
                        </dd>
                      </div>
                    </dl>
                  </div>
                )}
              </div>

              {/* Webhooks Management */}
              <div className="de-section-card">
                <h5 className="de-section-title">
                  {t("digitalEmployee.settings.webhooksTitle")}
                </h5>
                {!agentContext?.can_manage_webhooks ? (
                  <p className="de-muted-text">
                    {t("digitalEmployee.settings.webhooksNoPermission")}
                  </p>
                ) : (
                  <>
                    <form
                      className="de-subform"
                      onSubmit={handleProposeWebhook}
                    >
                      <TextInput
                        id="de-wh-name"
                        size="sm"
                        labelText={t("digitalEmployee.settings.webhookName")}
                        value={whName}
                        onChange={(e) => setWhName(e.target.value)}
                        required
                      />
                      <TextInput
                        id="de-wh-url"
                        size="sm"
                        labelText={t("digitalEmployee.settings.webhookUrl")}
                        placeholder="https://hooks.example.org/openelis"
                        value={whUrl}
                        onChange={(e) => setWhUrl(e.target.value)}
                        required
                      />
                      <Button
                        kind="primary"
                        size="sm"
                        type="submit"
                        data-testid="de-propose-webhook-btn"
                      >
                        {t("digitalEmployee.settings.webhookPropose")}
                      </Button>
                    </form>

                    {whError && (
                      <div className="de-inline-error">{whError}</div>
                    )}

                    {standalonePendingAction && standaloneIsWebhook && (
                      <HitlActionCard
                        pendingAction={standalonePendingAction}
                        locale={locale}
                        onConfirm={confirmPendingAction}
                        onReject={rejectPendingAction}
                        isProcessing={
                          processingActionId ===
                          (standalonePendingAction.action_id ||
                            standalonePendingAction.id)
                        }
                      />
                    )}

                    {webhooks.length === 0 ? (
                      <div className="de-muted-text">
                        {t("digitalEmployee.settings.webhookEmpty")}
                      </div>
                    ) : (
                      <div className="de-card-list">
                        {webhooks.map((wh) => {
                          const testRes = whTestResults[wh.id];
                          return (
                            <div key={wh.id} className="de-item-card">
                              <div className="de-item-title">{wh.name}</div>
                              <div className="de-item-meta">
                                <code>{wh.target_url}</code>
                              </div>
                              <div className="de-item-actions">
                                <Button
                                  kind="tertiary"
                                  size="sm"
                                  disabled={testingWhId === wh.id}
                                  onClick={() => handleTestWebhook(wh.id)}
                                >
                                  {t("digitalEmployee.settings.webhookTest")}
                                </Button>
                                <Button
                                  kind="danger--ghost"
                                  size="sm"
                                  renderIcon={TrashCan}
                                  onClick={() =>
                                    handleDeleteWebhookProposal(wh)
                                  }
                                >
                                  {t("digitalEmployee.settings.webhookDelete")}
                                </Button>
                              </div>
                              {testRes && (
                                <div
                                  className={
                                    testRes.delivered
                                      ? "de-inline-success"
                                      : "de-inline-error"
                                  }
                                >
                                  {testRes.delivered
                                    ? t(
                                        "digitalEmployee.settings.webhookTestOk",
                                        {
                                          status: testRes.http_status || 200,
                                          latency: Math.round(
                                            testRes.latency_ms || 0,
                                          ),
                                        },
                                      )
                                    : t(
                                        "digitalEmployee.settings.webhookTestFail",
                                        {
                                          error:
                                            testRes.error ||
                                            testRes.status ||
                                            "Failed",
                                        },
                                      )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* Append-Only Audit Log */}
              <div className="de-section-card">
                <div className="de-section-header">
                  <div>
                    <h5 className="de-section-title">
                      {t("digitalEmployee.settings.auditTitle")}
                    </h5>
                    <div className="de-item-meta">
                      {auditScope === "GLOBAL"
                        ? t("digitalEmployee.settings.auditScopeGlobal")
                        : t("digitalEmployee.settings.auditScopeSelf")}{" "}
                      · {t("digitalEmployee.settings.auditAppendOnly")}
                    </div>
                  </div>
                  <Button
                    kind="ghost"
                    size="sm"
                    hasIconOnly
                    iconDescription={t("digitalEmployee.settings.auditRefresh")}
                    renderIcon={Renew}
                    onClick={() =>
                      refreshAuditLogs({
                        outcome: auditOutcomeFilter || undefined,
                      })
                    }
                  />
                </div>

                <div className="de-audit-filter">
                  <Select
                    id="de-audit-outcome"
                    size="sm"
                    labelText={t("digitalEmployee.settings.auditFilterOutcome")}
                    value={auditOutcomeFilter}
                    onChange={(e) => setAuditOutcomeFilter(e.target.value)}
                  >
                    <SelectItem
                      value=""
                      text={t("digitalEmployee.settings.auditAll")}
                    />
                    <SelectItem value="SUCCESS" text="SUCCESS" />
                    <SelectItem value="DENIED" text="DENIED" />
                    <SelectItem value="FAILED" text="FAILED" />
                  </Select>
                </div>

                {auditLogs.length === 0 ? (
                  <div className="de-muted-text">
                    {t("digitalEmployee.settings.auditEmpty")}
                  </div>
                ) : (
                  <div className="de-audit-list">
                    {auditLogs.slice(0, 50).map((entry) => (
                      <div key={entry.id} className="de-audit-row">
                        <div className="de-audit-row-top">
                          <Tag
                            size="sm"
                            type={
                              entry.outcome === "SUCCESS"
                                ? "green"
                                : entry.outcome === "DENIED"
                                  ? "red"
                                  : "warm-gray"
                            }
                          >
                            {entry.outcome}
                          </Tag>
                          <strong className="de-audit-action">
                            {entry.action_type}
                          </strong>
                          <span className="de-audit-tier">T{entry.tier}</span>
                          <span className="de-item-meta">
                            {formatTs(entry.timestamp)}
                          </span>
                        </div>
                        <div className="de-item-meta">
                          {entry.login_name}
                          {entry.tool_name ? ` · ${entry.tool_name}` : ""}
                          {entry.error_code ? ` · ${entry.error_code}` : ""}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Launcher (FR-001.1 & FR-001.5): avatar thumbnail, only while the panel is closed.
          The panel is closed with the header X (or Esc); there is no floating close button.
          Ring = connection to the Digital MT backend (same state as the header dot),
          badge = unread notifications, outer outline = highest unread severity. */}
      {!isOpen && (
        <button
          type="button"
          ref={launcherRef}
          className={`de-launcher-fab de-launcher-fab--${connectionState} ${launcherAlertClass}`}
          onClick={() => setIsOpen(true)}
          aria-label={launcherLabel}
          title={launcherLabel}
          aria-haspopup="dialog"
          aria-expanded={false}
          data-connection={connectionState}
          data-testid="de-launcher-btn"
        >
          <DigitalEmployeeAvatar testId="de-launcher-avatar" />
          {unreadCount > 0 && (
            <span
              className="de-unread-badge"
              data-testid="de-unread-badge"
              aria-hidden="true"
            >
              {unreadCount > 99 ? "99+" : unreadCount}
            </span>
          )}
        </button>
      )}
    </div>
  );
}
