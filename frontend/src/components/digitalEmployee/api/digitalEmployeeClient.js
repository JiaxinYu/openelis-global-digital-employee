import config from "../../../config.json";
import { isSseDisabled, MAX_SSE_FAILURES } from "../realtimeConfig";

const BRIDGE_SUBPATH = "/rest/digital-employee";

export function getBridgeBaseUrl() {
  if (typeof window !== "undefined" && window.__OE_DE_API_BASE__) {
    return String(window.__OE_DE_API_BASE__).replace(/\/+$/, "");
  }
  const serverBase = (
    config && config.serverBaseUrl ? config.serverBaseUrl : ""
  ).replace(/\/+$/, "");
  return `${serverBase}${BRIDGE_SUBPATH}`;
}

// GET /health answers 200 also when the model server behind the service is unreachable: assistant_ready === false then means "offline".
// A missing field (older service) counts as ready.
export function isAssistantReady(health) {
  return !(health && health.assistant_ready === false);
}

export class DigitalEmployeeApiError extends Error {
  constructor({
    status = 0,
    code = "UNKNOWN_ERROR",
    message = "Request failed",
    localizedMessage = "",
    requestId = "",
    isOffline = false,
    details = null,
  }) {
    super(message);
    this.name = "DigitalEmployeeApiError";
    this.status = status;
    this.code = code;
    this.localizedMessage = localizedMessage || message;
    this.requestId = requestId;
    this.isOffline = isOffline;
    this.details = details;
    // AI guardrails: account suspended for prompt abuse (DE api / bridge: error.details, access gateway: top-level suspended_until)
    this.suspendedUntil = (details && details.suspended_until) || "";
  }
}

function getCsrfToken() {
  try {
    return localStorage.getItem("CSRF") || "";
  } catch {
    return "";
  }
}

async function requestJson(
  path,
  { method = "GET", body, locale = "en", signal } = {},
) {
  const url = `${getBridgeBaseUrl()}${path}`;
  const headers = {
    Accept: "application/json",
    "Accept-Language": locale,
    "X-OE-Locale": locale,
  };

  const upperMethod = method.toUpperCase();
  if (upperMethod !== "GET" && upperMethod !== "HEAD") {
    headers["Content-Type"] = "application/json";
    const csrf = getCsrfToken();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }

  let response;
  try {
    response = await fetch(url, {
      method: upperMethod,
      credentials: "include",
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw err;
    }
    throw new DigitalEmployeeApiError({
      status: 0,
      code: "AGENT_UNAVAILABLE",
      message: "Digital MT service is currently unreachable.",
      localizedMessage: "數位醫檢師服務目前無法連線。",
      isOffline: true,
    });
  }

  const contentType = response.headers.get("content-type") || "";

  // Handle unexpected login redirect HTML
  if (response.ok && contentType.includes("text/html")) {
    throw new DigitalEmployeeApiError({
      status: 401,
      code: "UNAUTHORIZED",
      message: "Session expired. Please sign in to OpenELIS again.",
      localizedMessage: "登入工作階段已過期，請重新登入 OpenELIS。",
      isOffline: false,
    });
  }

  let parsed = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    // the access gateway answers a suspended account with {"error":"forbidden","reason":"guard_suspended","suspended_until":...,"detail":...}
    if (parsed && parsed.reason === "guard_suspended") {
      throw new DigitalEmployeeApiError({
        status: response.status,
        code: "GUARD_SUSPENDED",
        message: parsed.detail || parsed.message || "Account suspended",
        localizedMessage: "",
        details: { suspended_until: parsed.suspended_until || "" },
      });
    }
    const errObj = parsed && parsed.error ? parsed.error : {};
    const code =
      errObj.code ||
      (response.status === 401
        ? "UNAUTHORIZED"
        : response.status === 403
          ? "RBAC_FORBIDDEN"
          : response.status >= 502
            ? "AGENT_UNAVAILABLE"
            : "HTTP_ERROR");
    // LLM_BUSY (503): the assistant is answering someone else - shown as a chat message, the service itself is not offline
    const isOffline =
      code !== "LLM_BUSY" &&
      (response.status === 502 ||
        response.status === 503 ||
        response.status === 504 ||
        code === "AGENT_UNAVAILABLE");
    throw new DigitalEmployeeApiError({
      status: response.status,
      code,
      message: errObj.message || parsed?.message || `HTTP ${response.status}`,
      localizedMessage: errObj.localized_message || errObj.message || "",
      requestId:
        errObj.request_id || response.headers.get("X-Request-Id") || "",
      isOffline,
      details: errObj.details || null,
    });
  }

  return parsed;
}

export const digitalEmployeeClient = {
  checkHealth(locale = "en", signal) {
    return requestJson("/health", { method: "GET", locale, signal });
  },

  // Weekly rating: the SERVER decides (ISO week, Asia/Taipei); the widget only renders what it is told
  getRatingStatus(locale = "en", signal) {
    return requestJson("/rating/status", { method: "GET", locale, signal });
  },

  submitRating({ stars, comment }, locale = "en") {
    return requestJson("/rating/submit", {
      method: "POST",
      locale,
      body: { stars, comment: comment || null },
    });
  },

  skipRating(locale = "en") {
    return requestJson("/rating/skip", { method: "POST", locale, body: {} });
  },

  getContext(locale = "en", signal) {
    return requestJson("/context", { method: "GET", locale, signal });
  },

  // Administrators only (the server answers 403 for everyone else): which
  // model / vendor / privacy mode the assistant runs with.
  getAssistantRuntime(locale = "en", signal) {
    return requestJson("/admin/assistant/runtime", {
      method: "GET",
      locale,
      signal,
    });
  },

  sendChat(
    { message, conversationId, locale = "en", pageContext, stream = false },
    signal,
  ) {
    return requestJson("/chat", {
      method: "POST",
      locale,
      signal,
      body: {
        message,
        conversation_id: conversationId || null,
        locale,
        page_context: pageContext || null,
        stream,
      },
    });
  },

  getConversations(conversationId = null, locale = "en") {
    const qs = conversationId
      ? `?conversation_id=${encodeURIComponent(conversationId)}`
      : "";
    return requestJson(`/conversations${qs}`, { method: "GET", locale });
  },

  confirmAction(actionId, locale = "en") {
    return requestJson(`/actions/${encodeURIComponent(actionId)}/confirm`, {
      method: "POST",
      locale,
      body: {},
    });
  },

  rejectAction(actionId, reason = "", locale = "en") {
    return requestJson(`/actions/${encodeURIComponent(actionId)}/reject`, {
      method: "POST",
      locale,
      body: { reason },
    });
  },

  reportFormAction(
    actionId,
    { status, route = "/", fields = [] },
    locale = "en",
  ) {
    return requestJson(`/form-actions/${encodeURIComponent(actionId)}/report`, {
      method: "POST",
      locale,
      body: { status, route, fields },
    });
  },

  listSchedules(locale = "en") {
    return requestJson("/schedules", { method: "GET", locale });
  },

  proposeSchedule(payload, locale = "en") {
    return requestJson("/schedules/propose", {
      method: "POST",
      locale,
      body: payload,
    });
  },

  runScheduleNow(scheduleId, locale = "en") {
    return requestJson(`/schedules/${encodeURIComponent(scheduleId)}/run`, {
      method: "POST",
      locale,
      body: {},
    });
  },

  getScheduleRuns(scheduleId, locale = "en", limit = 50) {
    return requestJson(
      `/schedules/${encodeURIComponent(scheduleId)}/runs?limit=${encodeURIComponent(limit)}`,
      { method: "GET", locale },
    );
  },

  listWebhooks(locale = "en") {
    return requestJson("/webhooks", { method: "GET", locale });
  },

  proposeWebhook(payload, locale = "en") {
    return requestJson("/webhooks/propose", {
      method: "POST",
      locale,
      body: payload,
    });
  },

  testWebhook(webhookId, locale = "en") {
    return requestJson(`/webhooks/${encodeURIComponent(webhookId)}/test`, {
      method: "POST",
      locale,
      body: {},
    });
  },

  listNotifications({ unreadOnly = false, limit = 50 } = {}, locale = "en") {
    const params = new URLSearchParams();
    if (unreadOnly) params.set("unread_only", "true");
    params.set("limit", String(limit));
    return requestJson(`/notifications?${params.toString()}`, {
      method: "GET",
      locale,
    });
  },

  markNotificationRead(notificationId, locale = "en") {
    return requestJson(
      `/notifications/${encodeURIComponent(notificationId)}/read`,
      {
        method: "POST",
        locale,
        body: {},
      },
    );
  },

  getExportUrl(exportToken, format = "csv") {
    const safeFormat = format === "pdf" ? "pdf" : "csv";
    return `${getBridgeBaseUrl()}/exports/${encodeURIComponent(exportToken)}?format=${safeFormat}`;
  },

  async downloadExport(exportToken, format = "csv", locale = "en") {
    const safeFormat = format === "pdf" ? "pdf" : "csv";
    const url = this.getExportUrl(exportToken, safeFormat);
    const response = await fetch(url, {
      method: "GET",
      credentials: "include",
      headers: {
        "Accept-Language": locale,
        "X-OE-Locale": locale,
      },
    });
    if (!response.ok) {
      throw new DigitalEmployeeApiError({
        status: response.status,
        code: response.status >= 502 ? "AGENT_UNAVAILABLE" : "EXPORT_FAILED",
        message: `Export download failed (HTTP ${response.status})`,
        isOffline: response.status >= 502,
      });
    }
    const blob = await response.blob();
    const blobUrl = window.URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = blobUrl;
    link.download = `${exportToken}.${safeFormat}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1000);
  },

  listAuditLogs(
    { actionType, outcome, userId, limit = 100, offset = 0 } = {},
    locale = "en",
  ) {
    const params = new URLSearchParams();
    if (actionType) params.set("action_type", actionType);
    if (outcome) params.set("outcome", outcome);
    if (userId) params.set("user_id", userId);
    params.set("limit", String(limit));
    params.set("offset", String(offset));
    return requestJson(`/audit-logs?${params.toString()}`, {
      method: "GET",
      locale,
    });
  },

  /**
   * Opens an SSE stream to /rest/digital-employee/notifications/stream with
   * automatic 30-second polling fallback and reconnect on disconnect (FR-003.1).
   */
  subscribeNotificationStream({
    onNotification,
    onPollData,
    onPollError,
    onConnectionModeChange,
    pollIntervalMs = 30000,
    locale = "en",
  }) {
    let closed = false;
    let eventSource = null;
    let pollTimer = null;
    let reconnectTimer = null;
    let reconnectAttempts = 0;
    let everConnected = false;
    let sseFailures = 0;

    const startPolling = () => {
      if (pollTimer || closed) return;
      onConnectionModeChange?.("polling");
      pollTimer = setInterval(async () => {
        if (closed) return;
        try {
          const data = await digitalEmployeeClient.listNotifications(
            { limit: 50 },
            locale,
          );
          onPollData?.(data);
        } catch (err) {
          // Keep polling (fault isolation); the caller only learns that this poll failed
          onPollError?.(err);
        }
      }, pollIntervalMs);
    };

    const stopPolling = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const scheduleReconnect = () => {
      if (closed || reconnectTimer) return;
      const delayMs = Math.min(30000, 3000 * Math.pow(2, reconnectAttempts));
      reconnectAttempts = Math.min(reconnectAttempts + 1, 5);
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connectSse();
      }, delayMs);
    };

    const connectSse = () => {
      if (closed) return;
      if (typeof EventSource === "undefined") {
        startPolling();
        return;
      }
      try {
        const streamUrl = `${getBridgeBaseUrl()}/notifications/stream`;
        eventSource = new EventSource(streamUrl, { withCredentials: true });

        eventSource.addEventListener("connected", () => {
          reconnectAttempts = 0;
          everConnected = true;
          sseFailures = 0;
          stopPolling();
          onConnectionModeChange?.("sse");
        });

        eventSource.addEventListener("notification", (evt) => {
          try {
            const payload = JSON.parse(evt.data);
            onNotification?.(payload);
          } catch {
            // Ignore malformed notification payload
          }
        });

        eventSource.onerror = () => {
          if (eventSource) {
            eventSource.close();
            eventSource = null;
          }
          startPolling();
          sseFailures += 1;
          // 通道不支援串流（例如公開網址回 204/504）時，不要無止盡重連：連續失敗且從未連上就只用輪詢
          if (!everConnected && sseFailures >= MAX_SSE_FAILURES) return;
          scheduleReconnect();
        };
      } catch {
        startPolling();
        scheduleReconnect();
      }
    };

    if (isSseDisabled()) {
      startPolling();
    } else {
      connectSse();
    }

    return () => {
      closed = true;
      stopPolling();
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
    };
  },
};

export default digitalEmployeeClient;
