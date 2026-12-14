import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { IntlContext } from "react-intl";
import { useLocation } from "react-router-dom";
import UserSessionDetailsContext from "../../../UserSessionDetailsContext";
import digitalEmployeeClient, {
  isAssistantReady,
} from "../api/digitalEmployeeClient";
import {
  applyFormFillPlan,
  registerFormAdapter,
  scanCurrentPageContext,
  undoLastFill,
} from "../bridge/FormActionBridge";
import {
  OE_LOCALE_STORAGE_KEY,
  fontScaleFor,
  getMessage,
  getStoredFontSize,
  isChineseLocale,
  normalizeLocale,
  readOpenElisLocale,
  setStoredFontSize,
} from "../i18n/messages";

// How often the connection to the Digital MT backend is re-checked (GET /health):
// every 30 s while it answers, every 10 s while it is unreachable (quick return to "connected").
export const CONNECTION_PROBE_MS = 30000;
export const CONNECTION_PROBE_OFFLINE_MS = 10000;

const DigitalEmployeeContext = createContext(null);

export function DigitalEmployeeProvider({ children }) {
  const sessionCtx = useContext(UserSessionDetailsContext) || {};
  const isAuthenticated = Boolean(
    sessionCtx?.userSessionDetails?.authenticated,
  );
  const location = useLocation();
  const currentRoute = location?.pathname || "/";

  // The widget has no language setting of its own: it follows the OpenELIS "Select Locale".
  // Source of truth is the react-intl locale (App.jsx keeps it in sync with localStorage "locale"
  // and re-renders on every switch, so no reload is needed). Outside an IntlProvider we fall back
  // to localStorage "locale" and the cross-tab "storage" event.
  const intlCtx = useContext(IntlContext);
  const intlLocale = intlCtx?.locale;
  const [storageTick, setStorageTick] = useState(0);
  useEffect(() => {
    if (intlLocale) return undefined;
    const onStorage = (e) => {
      if (!e || e.key === null || e.key === OE_LOCALE_STORAGE_KEY) {
        setStorageTick((n) => n + 1);
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [intlLocale]);
  // oeLocale: canonical OpenELIS code (e.g. "fr", "fr-MG", "zh-CN"), sent to the backend as reply language.
  // locale: widget dictionary key ("en" | "fr" | "es" | "zh-TW" | "zh-CN"), English when untranslated.
  const oeLocale = useMemo(
    () => readOpenElisLocale(intlLocale),
    [intlLocale, storageTick],
  );
  const locale = normalizeLocale(oeLocale);

  const [fontSize, setFontSizeState] = useState(() => getStoredFontSize());
  const setFontSize = useCallback((next) => {
    setFontSizeState(setStoredFontSize(next));
  }, []);
  const fontScale = fontScaleFor(fontSize);
  const [isOpen, setIsOpen] = useState(false);
  const [isWide, setIsWide] = useState(false);
  const [activeTab, setActiveTab] = useState("chat");

  // transport-level offline (502/503/504 / network error)
  const [transportOffline, setIsOffline] = useState(false);
  // GET /health answered but assistant_ready === false (the model server behind the service is unreachable)
  const [assistantUnready, setAssistantUnready] = useState(false);
  const isOffline = transportOffline || assistantUnready;
  // false until the first API call of this session has either succeeded or failed as "unreachable":
  // before that the launcher shows a neutral ring instead of claiming "connected".
  const [connectionKnown, setConnectionKnown] = useState(false);
  // AI guardrails: ISO time until which this account is suspended for prompt abuse ("" = not locked)
  const [guardLockedUntil, setGuardLockedUntil] = useState("");
  const [health, setHealth] = useState(null);
  const [agentContext, setAgentContext] = useState(null);
  // Weekly rating: true while the SERVER says this user has not answered / skipped this ISO week (Asia/Taipei)
  const [ratingDue, setRatingDue] = useState(false);

  const [conversationId, setConversationId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [isSending, setIsSending] = useState(false);

  const [notifications, setNotifications] = useState([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [highestUnreadSeverity, setHighestUnreadSeverity] = useState("INFO");
  const [streamMode, setStreamMode] = useState("polling");

  const [schedules, setSchedules] = useState([]);
  const [webhooks, setWebhooks] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [auditScope, setAuditScope] = useState("SELF");

  const [standalonePendingAction, setStandalonePendingAction] = useState(null);
  const [processingActionId, setProcessingActionId] = useState(null);
  const [activeFillActionId, setActiveFillActionId] = useState(null);

  const [pageContext, setPageContext] = useState(() =>
    scanCurrentPageContext(currentRoute),
  );

  // API calls carry the full OpenELIS locale (reply language), not the dictionary key.
  const localeRef = useRef(oeLocale);
  useEffect(() => {
    localeRef.current = oeLocale;
  }, [oeLocale]);

  const t = useCallback(
    (key, values) => getMessage(locale, key, values),
    [locale],
  );

  const toggleOpen = useCallback(() => {
    setIsOpen((prev) => !prev);
  }, []);

  const toggleWide = useCallback(() => {
    setIsWide((prev) => !prev);
  }, []);

  const refreshPageContext = useCallback(
    (routeOverride) => {
      const next = scanCurrentPageContext(routeOverride || currentRoute);
      setPageContext(next);
      return next;
    },
    [currentRoute],
  );

  // Re-scan fillable form metadata when React Router route changes (FR-001.4)
  useEffect(() => {
    const timer = setTimeout(() => {
      refreshPageContext(currentRoute);
    }, 120);
    return () => clearTimeout(timer);
  }, [currentRoute, refreshPageContext]);

  const markOnline = useCallback(() => {
    setIsOffline(false);
    setConnectionKnown(true);
  }, []);

  // a /health answer: online only when the assistant behind the service is ready (model server reachable)
  const markHealth = useCallback((healthData) => {
    setIsOffline(false);
    setAssistantUnready(!isAssistantReady(healthData));
    setConnectionKnown(true);
  }, []);

  const handleApiError = useCallback((err) => {
    if (err && err.isOffline) {
      setIsOffline(true);
      setConnectionKnown(true);
    }
    if (err && err.code === "GUARD_SUSPENDED" && err.suspendedUntil) {
      setGuardLockedUntil(err.suspendedUntil);
    }
    return err;
  }, []);

  // unlock automatically when the suspension time has passed (the server decides by time comparison; no polling needed)
  useEffect(() => {
    if (!guardLockedUntil) return undefined;
    const ms = new Date(guardLockedUntil).getTime() - Date.now();
    if (!(ms > 0)) {
      setGuardLockedUntil("");
      return undefined;
    }
    const timer = setTimeout(
      () => setGuardLockedUntil(""),
      Math.min(ms + 500, 2147483000),
    );
    return () => clearTimeout(timer);
  }, [guardLockedUntil]);

  // Each time the widget is opened the server records "opened this week" and decides whether to ask (never decided from localStorage)
  useEffect(() => {
    if (!isOpen || !isAuthenticated || guardLockedUntil) return undefined;
    let active = true;
    digitalEmployeeClient
      .getRatingStatus(localeRef.current)
      .then((st) => {
        if (active) setRatingDue(Boolean(st && st.should_ask));
      })
      .catch((err) => {
        if (active) setRatingDue(false);
        if (err && err.code === "GUARD_SUSPENDED") handleApiError(err);
      });
    return () => {
      active = false;
    };
  }, [isOpen, isAuthenticated, guardLockedUntil, handleApiError]);

  const answerRating = useCallback(async (call) => {
    try {
      await call();
      setRatingDue(false);
      return { ok: true };
    } catch (err) {
      if (err && err.status === 409) {
        setRatingDue(false); // already answered this week (e.g. another tab)
        return { ok: true };
      }
      return {
        ok: false,
        message:
          err && err.status === 400 ? err.localizedMessage || err.message : "",
      };
    }
  }, []);

  const submitRating = useCallback(
    (payload) =>
      answerRating(() =>
        digitalEmployeeClient.submitRating(payload, localeRef.current),
      ),
    [answerRating],
  );

  const skipRating = useCallback(
    () =>
      answerRating(() => digitalEmployeeClient.skipRating(localeRef.current)),
    [answerRating],
  );

  const refreshNotifications = useCallback(
    async ({ unreadOnly = false } = {}) => {
      if (!isAuthenticated) return null;
      try {
        const data = await digitalEmployeeClient.listNotifications(
          { unreadOnly, limit: 50 },
          localeRef.current,
        );
        setNotifications(
          Array.isArray(data?.notifications) ? data.notifications : [],
        );
        setUnreadCount(Number(data?.unread_count || 0));
        setHighestUnreadSeverity(data?.highest_unread_severity || "INFO");
        markOnline();
        return data;
      } catch (err) {
        handleApiError(err);
        return null;
      }
    },
    [isAuthenticated, handleApiError],
  );

  const refreshSchedules = useCallback(async () => {
    if (!isAuthenticated) return [];
    try {
      const data = await digitalEmployeeClient.listSchedules(localeRef.current);
      const list = Array.isArray(data?.schedules) ? data.schedules : [];
      setSchedules(list);
      markOnline();
      return list;
    } catch (err) {
      handleApiError(err);
      return [];
    }
  }, [isAuthenticated, handleApiError]);

  const refreshWebhooks = useCallback(async () => {
    if (!isAuthenticated) return [];
    try {
      const data = await digitalEmployeeClient.listWebhooks(localeRef.current);
      const list = Array.isArray(data?.webhooks) ? data.webhooks : [];
      setWebhooks(list);
      markOnline();
      return list;
    } catch (err) {
      if (err?.code === "RBAC_FORBIDDEN") {
        setWebhooks([]);
        return [];
      }
      handleApiError(err);
      return [];
    }
  }, [isAuthenticated, handleApiError]);

  const refreshAuditLogs = useCallback(
    async (filters = {}) => {
      if (!isAuthenticated) return [];
      try {
        const data = await digitalEmployeeClient.listAuditLogs(
          filters,
          localeRef.current,
        );
        const list = Array.isArray(data?.audit_logs) ? data.audit_logs : [];
        setAuditLogs(list);
        setAuditScope(data?.scope || "SELF");
        markOnline();
        return list;
      } catch (err) {
        handleApiError(err);
        return [];
      }
    },
    [isAuthenticated, handleApiError],
  );

  const checkHealthAndContext = useCallback(async () => {
    if (!isAuthenticated) return false;
    try {
      const [healthData, ctxData] = await Promise.all([
        digitalEmployeeClient.checkHealth(localeRef.current),
        digitalEmployeeClient.getContext(localeRef.current),
      ]);
      setHealth(healthData);
      setAgentContext(ctxData);
      markHealth(healthData);
      return true;
    } catch (err) {
      handleApiError(err);
      return false;
    }
  }, [isAuthenticated, handleApiError, markHealth]);

  // Initial connection bootstrap & SSE + 30s polling subscription (FR-003.1)
  useEffect(() => {
    if (!isAuthenticated) {
      return undefined;
    }
    let active = true;

    (async () => {
      const ok = await checkHealthAndContext();
      if (!active || !ok) return;
      await refreshNotifications();
      // Previous conversations are intentionally NOT loaded here: the widget always opens on a new chat.
    })();

    const unsubscribe = digitalEmployeeClient.subscribeNotificationStream({
      locale: localeRef.current,
      pollIntervalMs: 30000,
      onConnectionModeChange: (mode) => {
        if (active) setStreamMode(mode);
      },
      onNotification: (notif) => {
        if (!active || !notif) return;
        setNotifications((prev) => {
          if (prev.some((n) => n.id === notif.id)) return prev;
          return [notif, ...prev].slice(0, 100);
        });
        if (!notif.is_read) {
          setUnreadCount((c) => c + 1);
          setHighestUnreadSeverity((prevSev) => {
            if (prevSev === "CRITICAL" || notif.severity === "CRITICAL") {
              return "CRITICAL";
            }
            if (prevSev === "WARNING" || notif.severity === "WARNING") {
              return "WARNING";
            }
            return "INFO";
          });
        }
      },
      onPollData: (data) => {
        if (!active || !data) return;
        setNotifications(
          Array.isArray(data.notifications) ? data.notifications : [],
        );
        setUnreadCount(Number(data.unread_count || 0));
        setHighestUnreadSeverity(data.highest_unread_severity || "INFO");
        markOnline();
      },
      // a failed poll (502/503/504 or network error) flips the status to offline right away
      onPollError: (err) => {
        if (active) handleApiError(err);
      },
    });

    return () => {
      active = false;
      unsubscribe();
    };
  }, [
    isAuthenticated,
    checkHealthAndContext,
    refreshNotifications,
    handleApiError,
    markOnline,
  ]);

  // Connection heartbeat. isOffline used to change only as a side effect of other API calls, so a
  // collapsed, idle widget (SSE connected = no polling at all) could show a stale status for a long
  // time. A cheap GET /health every CONNECTION_PROBE_MS (CONNECTION_PROBE_OFFLINE_MS while offline)
  // keeps the header dot and the launcher ring honest; it is skipped while the tab is hidden and
  // re-run as soon as the tab is visible again or the browser reports a network change.
  const isOfflineRef = useRef(isOffline);
  useEffect(() => {
    isOfflineRef.current = isOffline;
  }, [isOffline]);
  useEffect(() => {
    if (!isAuthenticated) return undefined;
    let active = true;
    let inFlight = false;
    let timer = null;
    const schedule = () => {
      if (!active) return;
      clearTimeout(timer);
      timer = setTimeout(
        tick,
        isOfflineRef.current
          ? CONNECTION_PROBE_OFFLINE_MS
          : CONNECTION_PROBE_MS,
      );
    };
    const probe = async () => {
      if (!active || inFlight) return;
      if (typeof document !== "undefined" && document.hidden) return;
      inFlight = true;
      try {
        const healthData = await digitalEmployeeClient.checkHealth(
          localeRef.current,
        );
        if (!active) return;
        const wasOffline = isOfflineRef.current;
        setHealth(healthData);
        markHealth(healthData);
        if (!isAssistantReady(healthData)) isOfflineRef.current = true;
        else if (wasOffline) {
          // back online: the badge may be stale
          refreshNotifications().catch(() => {});
        }
      } catch (err) {
        if (active) handleApiError(err);
        // the ref follows the state one render later; the next delay must already be the short one
        if (err && err.isOffline) isOfflineRef.current = true;
      } finally {
        inFlight = false;
        schedule(); // also after a probe triggered by a visibility / network event
      }
    };
    const tick = async () => {
      await probe();
      schedule();
    };
    schedule();
    const onVisible = () => {
      if (!document.hidden) probe();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", probe);
    window.addEventListener("offline", probe);
    return () => {
      active = false;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", probe);
      window.removeEventListener("offline", probe);
    };
  }, [isAuthenticated, markHealth, handleApiError, refreshNotifications]);

  // "online" | "offline" | "unknown" (not signed in, or nothing has answered yet)
  const connectionState = !isAuthenticated
    ? "unknown"
    : isOffline
      ? "offline"
      : connectionKnown
        ? "online"
        : "unknown";

  const retryConnection = useCallback(async () => {
    const ok = await checkHealthAndContext();
    if (ok) {
      await refreshNotifications();
    }
    return ok;
  }, [checkHealthAndContext, refreshNotifications]);

  // chatEpoch bumps on every new chat so a reply still in flight for the old chat cannot land in the new one.
  const chatEpochRef = useRef(0);
  const startNewChat = useCallback(() => {
    chatEpochRef.current += 1;
    setConversationId(null);
    setMessages([]);
    setIsSending(false);
  }, []);

  // Opening the widget always shows the welcome screen (new chat), never the previous conversation.
  const wasOpenRef = useRef(false);
  useEffect(() => {
    if (isOpen && !wasOpenRef.current) {
      startNewChat();
    }
    wasOpenRef.current = isOpen;
  }, [isOpen, startNewChat]);

  const updateActionInState = useCallback((actionId, updater) => {
    setMessages((prev) =>
      prev.map((msg) => {
        const pa = msg.pendingAction;
        if (pa && (pa.action_id === actionId || pa.id === actionId)) {
          return {
            ...msg,
            pendingAction: updater(pa),
          };
        }
        return msg;
      }),
    );
    setStandalonePendingAction((prev) => {
      if (prev && (prev.action_id === actionId || prev.id === actionId)) {
        return updater(prev);
      }
      return prev;
    });
  }, []);

  const sendMessage = useCallback(
    async (text) => {
      const trimmed = String(text || "").trim();
      if (!trimmed || isSending) return;

      const freshPageContext = refreshPageContext(currentRoute);
      const userEntry = {
        id: `local-user-${Date.now()}`,
        role: "user",
        content: trimmed,
        createdAt: new Date().toISOString(),
      };
      setMessages((prev) => [...prev, userEntry]);
      setIsSending(true);
      const epoch = chatEpochRef.current;

      try {
        const resp = await digitalEmployeeClient.sendChat({
          message: trimmed,
          conversationId,
          locale: localeRef.current,
          pageContext: freshPageContext,
          stream: false,
        });
        markOnline();
        setAssistantUnready(false); // the assistant just answered
        if (resp?.guard?.suspended && resp.guard.suspended_until) {
          setGuardLockedUntil(resp.guard.suspended_until);
        }
        if (epoch !== chatEpochRef.current) return; // chat was reset while waiting
        if (resp?.conversation_id) {
          setConversationId(resp.conversation_id);
        }
        const assistantEntry = {
          id: resp?.message_id || `local-assistant-${Date.now()}`,
          role: "assistant",
          content: resp?.content || "",
          analytics: resp?.analytics || null,
          pendingAction: resp?.pending_action || null,
          formFillPlan: resp?.form_fill_plan || null,
          links: Array.isArray(resp?.links) ? resp.links : [],
          refusedAutoSubmit: Boolean(resp?.refused_auto_submit),
          createdAt: resp?.created_at || new Date().toISOString(),
        };
        setMessages((prev) => [...prev, assistantEntry]);
      } catch (err) {
        handleApiError(err);
        if (epoch !== chatEpochRef.current) return;
        const errMsg =
          (isChineseLocale(localeRef.current)
            ? err?.localizedMessage || err?.message
            : err?.message || err?.localizedMessage) ||
          getMessage(localeRef.current, "digitalEmployee.chat.errorGeneric");
        setMessages((prev) => [
          ...prev,
          {
            id: `local-err-${Date.now()}`,
            role: "assistant",
            content: errMsg,
            isError: true,
            createdAt: new Date().toISOString(),
          },
        ]);
      } finally {
        if (epoch === chatEpochRef.current) setIsSending(false);
      }
    },
    [
      conversationId,
      currentRoute,
      handleApiError,
      isSending,
      refreshPageContext,
    ],
  );

  const confirmPendingAction = useCallback(
    async (actionId, pendingAction, formFillPlanOverride) => {
      if (!actionId || processingActionId) return null;
      setProcessingActionId(actionId);
      try {
        const resp = await digitalEmployeeClient.confirmAction(
          actionId,
          localeRef.current,
        );
        markOnline();
        const confirmedAction = resp?.action || pendingAction;
        const execResult = resp?.result || {};
        const actionType = String(confirmedAction?.action_type || "");

        if (actionType === "FORM_FILL") {
          const planToApply =
            execResult.form_fill_plan ||
            formFillPlanOverride ||
            confirmedAction?.payload;
          const applyResult = applyFormFillPlan(planToApply, actionId);
          const reportStatus =
            applyResult.status === "APPLIED" || applyResult.status === "PARTIAL"
              ? applyResult.status
              : "PARTIAL";

          if (applyResult.appliedFields.length > 0) {
            setActiveFillActionId(actionId);
          }

          // Report Tier 1 form fill outcome back to Append-Only Audit Log
          try {
            await digitalEmployeeClient.reportFormAction(
              actionId,
              {
                status: reportStatus,
                route: applyResult.route || currentRoute,
                fields: applyResult.appliedFields,
              },
              localeRef.current,
            );
          } catch {
            // Non-fatal: fields are already safely filled without auto-submit
          }

          updateActionInState(actionId, (prev) => ({
            ...prev,
            ...confirmedAction,
            status: reportStatus,
            errorMessage: "",
          }));
          refreshPageContext(currentRoute);
          return { action: confirmedAction, applyResult };
        }

        const secretOnce = execResult.secret_once || "";
        updateActionInState(actionId, (prev) => ({
          ...prev,
          ...confirmedAction,
          status: confirmedAction?.status || "EXECUTED",
          secretOnce,
          errorMessage: "",
        }));

        if (actionType.startsWith("SCHEDULE_")) {
          refreshSchedules();
        } else if (actionType.startsWith("WEBHOOK_")) {
          refreshWebhooks();
        }
        return resp;
      } catch (err) {
        handleApiError(err);
        const errMsg = isChineseLocale(localeRef.current)
          ? err?.localizedMessage || err?.message
          : err?.message || err?.localizedMessage;
        const nextStatus =
          err?.code === "ACTION_EXPIRED" ? "EXPIRED" : undefined;
        updateActionInState(actionId, (prev) => ({
          ...prev,
          status: nextStatus || prev.status,
          errorMessage: errMsg || "Action confirmation failed",
        }));
        return null;
      } finally {
        setProcessingActionId(null);
      }
    },
    [
      currentRoute,
      handleApiError,
      processingActionId,
      refreshPageContext,
      refreshSchedules,
      refreshWebhooks,
      updateActionInState,
    ],
  );

  const rejectPendingAction = useCallback(
    async (actionId, reason = "") => {
      if (!actionId || processingActionId) return null;
      setProcessingActionId(actionId);
      try {
        const resp = await digitalEmployeeClient.rejectAction(
          actionId,
          reason,
          localeRef.current,
        );
        markOnline();
        updateActionInState(actionId, (prev) => ({
          ...prev,
          ...(resp?.action || {}),
          status: "REJECTED",
          errorMessage: "",
        }));
        return resp;
      } catch (err) {
        handleApiError(err);
        const errMsg = isChineseLocale(localeRef.current)
          ? err?.localizedMessage || err?.message
          : err?.message || err?.localizedMessage;
        updateActionInState(actionId, (prev) => ({
          ...prev,
          errorMessage: errMsg || "Action rejection failed",
        }));
        return null;
      } finally {
        setProcessingActionId(null);
      }
    },
    [handleApiError, processingActionId, updateActionInState],
  );

  const undoFormFill = useCallback(
    async (actionId) => {
      const undoRes = undoLastFill(actionId);
      if (!undoRes.undone) return undoRes;

      setActiveFillActionId(null);
      updateActionInState(actionId, (prev) => ({
        ...prev,
        status: "UNDONE",
      }));
      refreshPageContext(currentRoute);

      try {
        await digitalEmployeeClient.reportFormAction(
          actionId,
          {
            status: "UNDONE",
            route: undoRes.route || currentRoute,
            fields: undoRes.fields,
          },
          localeRef.current,
        );
      } catch {
        // Non-fatal: DOM/React values are already reverted
      }
      return undoRes;
    },
    [currentRoute, refreshPageContext, updateActionInState],
  );

  const markNotificationRead = useCallback(
    async (notificationId) => {
      try {
        await digitalEmployeeClient.markNotificationRead(
          notificationId,
          localeRef.current,
        );
        setNotifications((prev) =>
          prev.map((n) =>
            n.id === notificationId ? { ...n, is_read: true } : n,
          ),
        );
        setUnreadCount((c) => Math.max(0, c - 1));
      } catch (err) {
        handleApiError(err);
      }
    },
    [handleApiError],
  );

  const downloadExport = useCallback(async (exportToken, format = "csv") => {
    return digitalEmployeeClient.downloadExport(
      exportToken,
      format,
      localeRef.current,
    );
  }, []);

  const value = useMemo(
    () => ({
      isAuthenticated,
      locale,
      oeLocale,
      fontSize,
      setFontSize,
      fontScale,
      t,
      isOpen,
      setIsOpen,
      toggleOpen,
      isWide,
      toggleWide,
      activeTab,
      setActiveTab,
      isOffline,
      connectionState,
      guardLockedUntil,
      ratingDue,
      submitRating,
      skipRating,
      health,
      agentContext,
      retryConnection,
      conversationId,
      messages,
      isSending,
      sendMessage,
      startNewChat,
      pageContext,
      refreshPageContext,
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
    }),
    [
      isAuthenticated,
      locale,
      oeLocale,
      fontSize,
      setFontSize,
      fontScale,
      t,
      isOpen,
      toggleOpen,
      isWide,
      toggleWide,
      activeTab,
      isOffline,
      connectionState,
      guardLockedUntil,
      ratingDue,
      submitRating,
      skipRating,
      health,
      agentContext,
      retryConnection,
      conversationId,
      messages,
      isSending,
      sendMessage,
      startNewChat,
      pageContext,
      refreshPageContext,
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
      processingActionId,
      activeFillActionId,
      confirmPendingAction,
      rejectPendingAction,
      undoFormFill,
      downloadExport,
    ],
  );

  return (
    <DigitalEmployeeContext.Provider value={value}>
      {children}
    </DigitalEmployeeContext.Provider>
  );
}

export function useDigitalEmployee() {
  const ctx = useContext(DigitalEmployeeContext);
  if (!ctx) {
    throw new Error(
      "useDigitalEmployee must be used inside a DigitalEmployeeProvider",
    );
  }
  return ctx;
}

/**
 * Allows any OpenELIS React form page to register explicit getFields / setFieldValue
 * handlers with FormActionBridge (Option B) while preserving No Auto-Submit guarantees.
 */
export function useDigitalEmployeeFormBridge(key, adapter) {
  const adapterRef = useRef(adapter);
  useEffect(() => {
    adapterRef.current = adapter;
  }, [adapter]);

  useEffect(() => {
    if (!key) return undefined;
    const unregister = registerFormAdapter(key, {
      get route() {
        return adapterRef.current?.route;
      },
      getFields: () =>
        typeof adapterRef.current?.getFields === "function"
          ? adapterRef.current.getFields()
          : [],
      setFieldValue: (fieldId, value) =>
        typeof adapterRef.current?.setFieldValue === "function"
          ? adapterRef.current.setFieldValue(fieldId, value)
          : false,
    });
    return unregister;
  }, [key]);
}

export default DigitalEmployeeContext;
