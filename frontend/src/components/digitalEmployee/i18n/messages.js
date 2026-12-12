import fr from "./messages.fr";
import es from "./messages.es";
import zhCN from "./messages.zh-CN";

/** OpenELIS keeps the user's chosen locale here (App.jsx: localStorage "locale"). */
export const OE_LOCALE_STORAGE_KEY = "locale";

export const DIGITAL_EMPLOYEE_MESSAGES = {
  en: {
    "digitalEmployee.title": "Digital MT",
    "digitalEmployee.launcher.ariaLabel": "Open Digital MT",
    "digitalEmployee.launcher.closeAriaLabel": "Close Digital MT",
    "digitalEmployee.launcher.connected": "connected",
    "digitalEmployee.launcher.offline": "offline",
    "digitalEmployee.launcher.unread": "{count} unread notifications",
    "digitalEmployee.header.expandWide": "Expand wide view (760px)",
    "digitalEmployee.header.collapseNarrow": "Compact view (420px)",
    "digitalEmployee.header.close": "Close",
    "digitalEmployee.header.fontSize": "Text size",
    "digitalEmployee.header.fontSizeAria": "Choose text size",
    "digitalEmployee.fontSize.small": "Small",
    "digitalEmployee.fontSize.standard": "Standard",
    "digitalEmployee.fontSize.large": "Large",
    "digitalEmployee.fontSize.xlarge": "Extra large",
    "digitalEmployee.header.newChat": "New Chat",

    "digitalEmployee.status.online": "Online",
    "digitalEmployee.status.offline": "Offline",
    "digitalEmployee.status.privacyLocal": "Local Only",
    "digitalEmployee.status.privacyHybrid": "Dev Hybrid (PHI Redacted)",
    "digitalEmployee.offline.title": "Digital MT service is offline",
    "digitalEmployee.offline.description":
      "OpenELIS core laboratory workflows remain 100% operational. Retry when the assistant service is available.",
    "digitalEmployee.offline.retry": "Retry Connection",

    "digitalEmployee.tabs.chat": "Chat",
    "digitalEmployee.tabs.schedules": "Schedules",
    "digitalEmployee.tabs.alerts": "Alerts & Reports",
    "digitalEmployee.tabs.settings": "Settings & Audit",

    "digitalEmployee.chat.placeholder":
      "Ask for analytics, schedules, alerts, or form assistance...",
    "digitalEmployee.chat.send": "Send",
    "digitalEmployee.guard.locked":
      "Your account is suspended for prompt abuse. Input is locked until {time}.",
    "digitalEmployee.guard.lockedPlaceholder": "Suspended - input locked",
    "digitalEmployee.rating.question":
      "How would you rate Digital MT's overall performance this week?",
    "digitalEmployee.rating.starLabel": "{n} of 3 stars",
    "digitalEmployee.rating.commentLabel": "Optional comment",
    "digitalEmployee.rating.commentPlaceholder":
      "Optional comment (max 500 characters). Please do not enter patient information.",
    "digitalEmployee.rating.submit": "Submit",
    "digitalEmployee.rating.skip": "Skip",
    "digitalEmployee.rating.thanks":
      "Thank you for your feedback! We will ask again next week.",
    "digitalEmployee.rating.skipped": "Skipped. We will ask again next week.",
    "digitalEmployee.rating.pickStars": "Please choose 1 to 3 stars.",
    "digitalEmployee.rating.error":
      "Could not save your rating. Please try again later.",
    "digitalEmployee.chat.thinking": "Analyzing request...",
    "digitalEmployee.chat.welcomeTitle": "How can I assist your lab today?",
    "digitalEmployee.chat.welcomeSubtitle":
      "Run read-only analytics, schedule reports & monitors, or preview safe form fills (never auto-submits).",
    "digitalEmployee.chat.quickPromptsLabel": "Quick actions",
    "digitalEmployee.chat.prompt.volume": "Show weekly lab volume",
    "digitalEmployee.chat.prompt.tat": "Analyze TAT summary",
    "digitalEmployee.chat.prompt.overdue": "Check overdue tests",
    "digitalEmployee.chat.prompt.schedule":
      "Schedule a weekly TAT report every Monday at 08:00",
    "digitalEmployee.chat.prompt.formFill": "Fill current form fields",
    "digitalEmployee.chat.prompt.todo": "Show my daily to-do summary",
    "digitalEmployee.chat.legacyNotice":
      "This is a legacy JSP page. Direct form filling is unavailable here, but analytics and queries remain fully supported.",
    "digitalEmployee.chat.pageContextBadge":
      "Page: {route} ({count} fillable fields)",
    "digitalEmployee.chat.noAutoSubmitNotice":
      "Safety Policy: Auto-submit is strictly disabled. Review filled fields and click Save/Submit manually.",
    "digitalEmployee.chat.navigateTo": "Go to {label}",
    "digitalEmployee.chat.errorGeneric": "Unable to process request.",

    "digitalEmployee.hitl.tier1Badge": "Tier 1 · Direct Form Fill",
    "digitalEmployee.hitl.tier2Badge": "Tier 2 · Confirmation Required",
    "digitalEmployee.hitl.tier3Badge": "Tier 3 · Secondary Confirmation",
    "digitalEmployee.hitl.noAutoSubmitTag": "No Auto-Submit",
    "digitalEmployee.hitl.confirmFormFill": "Apply to Form",
    "digitalEmployee.hitl.confirmAction": "Confirm Action",
    "digitalEmployee.hitl.rejectAction": "Reject",
    "digitalEmployee.hitl.undoFill": "Undo Fill",
    "digitalEmployee.hitl.statusPending": "Awaiting your confirmation",
    "digitalEmployee.hitl.statusConfirmed": "Confirmed & Executed",
    "digitalEmployee.hitl.statusApplied":
      "Applied to Form (Manual Submit Required)",
    "digitalEmployee.hitl.statusUndone": "Form Fill Reverted",
    "digitalEmployee.hitl.statusRejected": "Rejected",
    "digitalEmployee.hitl.statusExpired": "Expired",
    "digitalEmployee.hitl.statusFailed": "Execution Failed",
    "digitalEmployee.hitl.colField": "Field",
    "digitalEmployee.hitl.colChange": "Current → Proposed",
    "digitalEmployee.hitl.colStatus": "Status",
    "digitalEmployee.hitl.ready": "Ready",
    "digitalEmployee.hitl.skipped": "Skipped",
    "digitalEmployee.hitl.emptyVal": "(empty)",
    "digitalEmployee.hitl.secretOnceTitle":
      "Webhook Signing Secret (Shown Once)",
    "digitalEmployee.hitl.secretOnceHint":
      "Copy and store this HMAC-SHA256 secret now. It cannot be retrieved again.",
    "digitalEmployee.hitl.copySecret": "Copy Secret",
    "digitalEmployee.hitl.copied": "Copied",

    "digitalEmployee.chart.exportCsv": "Export CSV",
    "digitalEmployee.chart.exportPdf": "Export PDF",
    "digitalEmployee.chart.noData": "No data points available.",
    "digitalEmployee.chart.rowsCount": "{count} row(s)",

    "digitalEmployee.schedules.searchPlaceholder": "Search schedules...",
    "digitalEmployee.schedules.newSchedule": "New Schedule",
    "digitalEmployee.schedules.cancelNew": "Cancel",
    "digitalEmployee.schedules.refresh": "Refresh",
    "digitalEmployee.schedules.empty": "No scheduled tasks configured yet.",
    "digitalEmployee.schedules.nameLabel": "Schedule Name",
    "digitalEmployee.schedules.namePlaceholder": "e.g., Weekly TAT Report",
    "digitalEmployee.schedules.templateLabel": "Template",
    "digitalEmployee.schedules.cronLabel":
      "Cron Expression (5 fields, min 5m interval)",
    "digitalEmployee.schedules.timezoneLabel": "Timezone",
    "digitalEmployee.schedules.proposeBtn": "Propose Schedule (HITL)",
    "digitalEmployee.schedules.runNow": "Run Now",
    "digitalEmployee.schedules.history": "History",
    "digitalEmployee.schedules.hideHistory": "Hide History",
    "digitalEmployee.schedules.pause": "Pause",
    "digitalEmployee.schedules.resume": "Resume",
    "digitalEmployee.schedules.delete": "Delete",
    "digitalEmployee.schedules.nextRun": "Next run",
    "digitalEmployee.schedules.noRuns": "No execution history yet.",
    "digitalEmployee.schedules.runTriggered":
      "Manual run completed ({status}).",
    "digitalEmployee.schedules.statusActive": "ACTIVE",
    "digitalEmployee.schedules.statusPaused": "PAUSED",
    "digitalEmployee.schedules.statusRevoked": "PAUSED (AUTH REVOKED)",

    "digitalEmployee.alerts.refresh": "Refresh",
    "digitalEmployee.alerts.unreadOnly": "Unread only",
    "digitalEmployee.alerts.markRead": "Mark Read",
    "digitalEmployee.alerts.read": "Read",
    "digitalEmployee.alerts.empty": "No alerts or report notifications.",
    "digitalEmployee.alerts.downloadCsv": "CSV",
    "digitalEmployee.alerts.downloadPdf": "PDF",
    "digitalEmployee.alerts.sseConnected": "Live stream active",
    "digitalEmployee.alerts.ssePolling": "Polling mode (30s)",

    "digitalEmployee.settings.systemInfo": "Assistant Environment",
    "digitalEmployee.settings.provider": "LLM Provider",
    "digitalEmployee.settings.privacyMode": "Privacy Mode",
    "digitalEmployee.settings.roles": "Active OpenELIS Roles",
    "digitalEmployee.settings.assistant": "AI Assistant",
    "digitalEmployee.settings.assistantConnected": "Connected",
    "digitalEmployee.settings.assistantOffline": "Offline",
    "digitalEmployee.settings.adminRuntimeTitle":
      "Administrator-only information",
    "digitalEmployee.settings.webhooksTitle": "External Webhooks",
    "digitalEmployee.settings.webhooksNoPermission":
      "Webhook management requires Global Administrator permissions.",
    "digitalEmployee.settings.webhookName": "Webhook Name",
    "digitalEmployee.settings.webhookUrl": "Target HTTPS URL",
    "digitalEmployee.settings.webhookPropose": "Propose Webhook (HITL)",
    "digitalEmployee.settings.webhookTest": "Send Test",
    "digitalEmployee.settings.webhookDelete": "Delete",
    "digitalEmployee.settings.webhookEmpty": "No webhooks configured.",
    "digitalEmployee.settings.webhookTestOk":
      "Delivered (HTTP {status}, {latency}ms)",
    "digitalEmployee.settings.webhookTestFail": "Failed ({error})",
    "digitalEmployee.settings.auditTitle": "Audit Log",
    "digitalEmployee.settings.auditScopeSelf": "Scope: Personal Records",
    "digitalEmployee.settings.auditScopeGlobal": "Scope: Global (Admin)",
    "digitalEmployee.settings.auditRefresh": "Refresh",
    "digitalEmployee.settings.auditEmpty": "No audit entries recorded yet.",
    "digitalEmployee.settings.auditFilterOutcome": "Filter outcome",
    "digitalEmployee.settings.auditAll": "All",
    "digitalEmployee.settings.auditAppendOnly":
      "Append-only immutable audit trail",
  },
  "zh-TW": {
    "digitalEmployee.title": "數位醫檢師",
    "digitalEmployee.launcher.ariaLabel": "開啟數位醫檢師助理",
    "digitalEmployee.launcher.closeAriaLabel": "收合數位醫檢師助理",
    "digitalEmployee.launcher.connected": "已連線",
    "digitalEmployee.launcher.offline": "離線",
    "digitalEmployee.launcher.unread": "{count} 則未讀通知",
    "digitalEmployee.header.expandWide": "展開寬版檢視 (760px)",
    "digitalEmployee.header.collapseNarrow": "切換精簡檢視 (420px)",
    "digitalEmployee.header.close": "收合",
    "digitalEmployee.header.fontSize": "字體大小",
    "digitalEmployee.header.fontSizeAria": "選擇字體大小",
    "digitalEmployee.fontSize.small": "小",
    "digitalEmployee.fontSize.standard": "標準",
    "digitalEmployee.fontSize.large": "大",
    "digitalEmployee.fontSize.xlarge": "特大",
    "digitalEmployee.header.newChat": "新對話",

    "digitalEmployee.status.online": "連線正常",
    "digitalEmployee.status.offline": "服務離線",
    "digitalEmployee.status.privacyLocal": "純地端模式",
    "digitalEmployee.status.privacyHybrid": "混合模式（PHI 去識別化）",
    "digitalEmployee.offline.title": "數位醫檢師服務目前離線",
    "digitalEmployee.offline.description":
      "OpenELIS 主檢驗系統流程 100% 正常運作不受影響。請於服務恢復後點擊重試。",
    "digitalEmployee.offline.retry": "重新連線",

    "digitalEmployee.tabs.chat": "對話與分析",
    "digitalEmployee.tabs.schedules": "排程任務",
    "digitalEmployee.tabs.alerts": "警示與報表",
    "digitalEmployee.tabs.settings": "設定與稽核",

    "digitalEmployee.chat.placeholder":
      "輸入分析查詢、建立排程、異常巡檢或表單協助指令...",
    "digitalEmployee.chat.send": "傳送",
    "digitalEmployee.guard.locked":
      "您的帳號因濫用提示詞停權中，輸入已鎖定，預計 {time} 恢復。",
    "digitalEmployee.guard.lockedPlaceholder": "停權中，無法輸入",
    "digitalEmployee.rating.question": "你對數位醫檢師本週整體表現的評價？",
    "digitalEmployee.rating.starLabel": "{n} 顆星（滿分 3 顆）",
    "digitalEmployee.rating.commentLabel": "選填意見",
    "digitalEmployee.rating.commentPlaceholder":
      "選填意見（上限 500 字），請勿輸入病人資料。",
    "digitalEmployee.rating.submit": "送出",
    "digitalEmployee.rating.skip": "略過",
    "digitalEmployee.rating.thanks": "感謝您的回饋！下週會再詢問。",
    "digitalEmployee.rating.skipped": "已略過，下週會再詢問。",
    "digitalEmployee.rating.pickStars": "請選擇 1 到 3 顆星。",
    "digitalEmployee.rating.error": "無法儲存評分，請稍後再試。",
    "digitalEmployee.chat.thinking": "正在分析處理中...",
    "digitalEmployee.chat.welcomeTitle": "今天需要數位醫檢師協助什麼？",
    "digitalEmployee.chat.welcomeSubtitle":
      "支援唯讀資料分析、定期報表與異常巡檢排程，以及人工確認（HITL）表單預填（絕不自動送出）。",
    "digitalEmployee.chat.quickPromptsLabel": "快速指令",
    "digitalEmployee.chat.prompt.volume": "統計近 7 天檢體量",
    "digitalEmployee.chat.prompt.tat": "分析 TAT 週轉時間",
    "digitalEmployee.chat.prompt.overdue": "檢查逾期檢驗",
    "digitalEmployee.chat.prompt.schedule": "排程每週一 08:00 產生 TAT 報表",
    "digitalEmployee.chat.prompt.formFill": "幫我填寫目前頁面表單欄位",
    "digitalEmployee.chat.prompt.todo": "顯示我的今日待辦摘要",
    "digitalEmployee.chat.legacyNotice":
      "目前頁面為舊版 JSP 介面，不支援自動填表功能，但您仍可正常執行資料查詢與統計分析。",
    "digitalEmployee.chat.pageContextBadge":
      "目前頁面：{route}（可填寫欄位：{count}）",
    "digitalEmployee.chat.noAutoSubmitNotice":
      "資安規範：嚴格禁止自動送出表單。請檢視預填內容後，由人工親自點擊儲存／送出。",
    "digitalEmployee.chat.navigateTo": "前往 {label}",
    "digitalEmployee.chat.errorGeneric": "處理請求時發生錯誤。",

    "digitalEmployee.hitl.tier1Badge": "Tier 1 · 表單直接填寫",
    "digitalEmployee.hitl.tier2Badge": "Tier 2 · 需人工確認",
    "digitalEmployee.hitl.tier3Badge": "Tier 3 · 二次人工確認",
    "digitalEmployee.hitl.noAutoSubmitTag": "禁止自動送出",
    "digitalEmployee.hitl.confirmFormFill": "確認填入表單",
    "digitalEmployee.hitl.confirmAction": "確認執行",
    "digitalEmployee.hitl.rejectAction": "拒絕",
    "digitalEmployee.hitl.undoFill": "還原此次填寫",
    "digitalEmployee.hitl.statusPending": "等待人工確認",
    "digitalEmployee.hitl.statusConfirmed": "已確認並執行",
    "digitalEmployee.hitl.statusApplied": "已填入表單（請人工核對並手動送出）",
    "digitalEmployee.hitl.statusUndone": "已還原填寫前數值",
    "digitalEmployee.hitl.statusRejected": "已拒絕",
    "digitalEmployee.hitl.statusExpired": "已逾時失效",
    "digitalEmployee.hitl.statusFailed": "執行失敗",
    "digitalEmployee.hitl.colField": "欄位名稱",
    "digitalEmployee.hitl.colChange": "原值 → 建議新值",
    "digitalEmployee.hitl.colStatus": "狀態",
    "digitalEmployee.hitl.ready": "可填入",
    "digitalEmployee.hitl.skipped": "已略過",
    "digitalEmployee.hitl.emptyVal": "（空白）",
    "digitalEmployee.hitl.secretOnceTitle": "Webhook 簽章密鑰（僅顯示一次）",
    "digitalEmployee.hitl.secretOnceHint":
      "請立即複製並妥善保存此 HMAC-SHA256 密鑰，關閉後將無法再次檢視。",
    "digitalEmployee.hitl.copySecret": "複製密鑰",
    "digitalEmployee.hitl.copied": "已複製",

    "digitalEmployee.chart.exportCsv": "匯出 CSV",
    "digitalEmployee.chart.exportPdf": "匯出 PDF",
    "digitalEmployee.chart.noData": "目前無視覺化資料點。",
    "digitalEmployee.chart.rowsCount": "共 {count} 筆資料",

    "digitalEmployee.schedules.searchPlaceholder": "搜尋排程任務...",
    "digitalEmployee.schedules.newSchedule": "新增排程",
    "digitalEmployee.schedules.cancelNew": "取消",
    "digitalEmployee.schedules.refresh": "重新整理",
    "digitalEmployee.schedules.empty": "目前尚未建立任何排程任務。",
    "digitalEmployee.schedules.nameLabel": "排程名稱",
    "digitalEmployee.schedules.namePlaceholder": "例如：每週 TAT 週轉時間報表",
    "digitalEmployee.schedules.templateLabel": "任務模板",
    "digitalEmployee.schedules.cronLabel":
      "Cron 表達式（5 欄位，最小間隔 5 分鐘）",
    "digitalEmployee.schedules.timezoneLabel": "時區",
    "digitalEmployee.schedules.proposeBtn": "提案建立排程（HITL 確認）",
    "digitalEmployee.schedules.runNow": "立即試跑",
    "digitalEmployee.schedules.history": "執行紀錄",
    "digitalEmployee.schedules.hideHistory": "收合紀錄",
    "digitalEmployee.schedules.pause": "停用",
    "digitalEmployee.schedules.resume": "啟用",
    "digitalEmployee.schedules.delete": "刪除",
    "digitalEmployee.schedules.nextRun": "下次執行",
    "digitalEmployee.schedules.noRuns": "尚無執行歷史紀錄。",
    "digitalEmployee.schedules.runTriggered":
      "立即試跑已完成（狀態：{status}）。",
    "digitalEmployee.schedules.statusActive": "啟用中",
    "digitalEmployee.schedules.statusPaused": "已暫停",
    "digitalEmployee.schedules.statusRevoked": "權限失效已暫停",

    "digitalEmployee.alerts.refresh": "重新整理",
    "digitalEmployee.alerts.unreadOnly": "僅顯示未讀",
    "digitalEmployee.alerts.markRead": "標記已讀",
    "digitalEmployee.alerts.read": "已讀",
    "digitalEmployee.alerts.empty": "目前沒有主動警示或報表通知。",
    "digitalEmployee.alerts.downloadCsv": "CSV",
    "digitalEmployee.alerts.downloadPdf": "PDF",
    "digitalEmployee.alerts.sseConnected": "SSE 即時推播已連線",
    "digitalEmployee.alerts.ssePolling": "輪詢備援模式（每 30 秒）",

    "digitalEmployee.settings.systemInfo": "助理運行環境",
    "digitalEmployee.settings.provider": "LLM 模型供應商",
    "digitalEmployee.settings.privacyMode": "隱私安全模式",
    "digitalEmployee.settings.roles": "目前登入 OpenELIS 角色",
    "digitalEmployee.settings.assistant": "AI 助理",
    "digitalEmployee.settings.assistantConnected": "已連線",
    "digitalEmployee.settings.assistantOffline": "離線",
    "digitalEmployee.settings.adminRuntimeTitle":
      "系統管理員資訊（僅管理員可見）",
    "digitalEmployee.settings.webhooksTitle": "外部 Webhook 通知管理",
    "digitalEmployee.settings.webhooksNoPermission":
      "管理 Webhook 需要 Global Administrator 系統管理員權限。",
    "digitalEmployee.settings.webhookName": "Webhook 名稱",
    "digitalEmployee.settings.webhookUrl": "目標 HTTPS 網址",
    "digitalEmployee.settings.webhookPropose": "提案新增 Webhook（HITL）",
    "digitalEmployee.settings.webhookTest": "發送測試事件",
    "digitalEmployee.settings.webhookDelete": "刪除",
    "digitalEmployee.settings.webhookEmpty": "尚未設定任何 Webhook 目標。",
    "digitalEmployee.settings.webhookTestOk":
      "派送成功（HTTP {status}，{latency}ms）",
    "digitalEmployee.settings.webhookTestFail": "派送失敗（{error}）",
    "digitalEmployee.settings.auditTitle": "不可篡改稽核日誌",
    "digitalEmployee.settings.auditScopeSelf": "檢視範圍：個人操作紀錄",
    "digitalEmployee.settings.auditScopeGlobal":
      "檢視範圍：全域稽核紀錄（管理員）",
    "digitalEmployee.settings.auditRefresh": "重新整理",
    "digitalEmployee.settings.auditEmpty": "目前尚無稽核紀錄。",
    "digitalEmployee.settings.auditFilterOutcome": "篩選結果",
    "digitalEmployee.settings.auditAll": "全部",
    "digitalEmployee.settings.auditAppendOnly":
      "唯增不可篡改稽核軌跡（Append-Only）",
  },
  fr,
  es,
  "zh-CN": zhCN,
};

/** Locales that have their own widget dictionary; everything else falls back to English. */
export const SUPPORTED_WIDGET_LOCALES = Object.keys(DIGITAL_EMPLOYEE_MESSAGES);

/**
 * Canonical OpenELIS locale code (BCP 47, hyphenated): "fr_MG" -> "fr-MG", "ZH_cn" -> "zh-CN".
 * Falls back to "en". This is what is sent to the backend as the reply language.
 */
export function canonicalOeLocale(raw) {
  if (!raw || typeof raw !== "string" || !raw.trim()) {
    return "en";
  }
  const [lang, ...rest] = raw.trim().replace(/_/g, "-").split("-");
  if (!/^[A-Za-z]{2,3}$/.test(lang)) {
    return "en";
  }
  return [
    lang.toLowerCase(),
    ...rest
      .filter((p) => /^[A-Za-z0-9]{2,8}$/.test(p))
      .map((p) =>
        p.length === 2
          ? p.toUpperCase()
          : p.length === 4
            ? p[0].toUpperCase() + p.slice(1).toLowerCase()
            : p.toLowerCase(),
      ),
  ].join("-");
}

/**
 * Maps an OpenELIS locale to the widget dictionary key.
 *   zh-TW / zh-HK / zh-MO / zh-Hant*  -> "zh-TW" (Traditional)
 *   zh / zh-CN / zh-SG / zh-Hans*     -> "zh-CN" (OpenELIS "zh" is Simplified)
 *   fr*, es*                          -> "fr", "es"
 *   anything else                     -> "en" (fallback)
 */
export function normalizeLocale(raw) {
  const canon = canonicalOeLocale(raw);
  const [lang, ...rest] = canon.split("-");
  if (lang === "zh") {
    return rest.some((p) => ["TW", "HK", "MO", "Hant"].includes(p))
      ? "zh-TW"
      : "zh-CN";
  }
  return SUPPORTED_WIDGET_LOCALES.includes(lang) ? lang : "en";
}

export function isChineseLocale(raw) {
  return canonicalOeLocale(raw).startsWith("zh");
}

/**
 * The OpenELIS locale as the application currently has it. Order: the react-intl locale handed
 * in by the caller (live, updates on "Select Locale"), then localStorage "locale" (what App.jsx
 * persists), then the browser language.
 */
export function readOpenElisLocale(intlLocale) {
  if (intlLocale) {
    return canonicalOeLocale(intlLocale);
  }
  try {
    const saved = localStorage.getItem(OE_LOCALE_STORAGE_KEY);
    if (saved) {
      return canonicalOeLocale(saved);
    }
  } catch {
    // Ignore storage access errors in restricted contexts
  }
  return canonicalOeLocale(
    typeof navigator !== "undefined" ? navigator.language : "en",
  );
}

export function getMessage(locale, key, values = {}) {
  const norm = normalizeLocale(locale);
  const dict = DIGITAL_EMPLOYEE_MESSAGES[norm] || DIGITAL_EMPLOYEE_MESSAGES.en;
  let text = dict[key] ?? DIGITAL_EMPLOYEE_MESSAGES.en[key] ?? key;
  if (values && typeof values === "object") {
    Object.entries(values).forEach(([k, v]) => {
      text = text.replace(new RegExp(`\\{${k}\\}`, "g"), String(v ?? ""));
    });
  }
  return text;
}

/** Font-size levels. `scale` multiplies every widget font size via --de-fs. Default = "large". */
export const FONT_SIZE_LEVELS = [
  { id: "small", scale: 0.9 },
  { id: "standard", scale: 1 },
  { id: "large", scale: 1.125 },
  { id: "xlarge", scale: 1.25 },
];
export const DEFAULT_FONT_SIZE = "large";
export const FONT_SIZE_STORAGE_KEY = "de_font_size";

export function normalizeFontSize(raw) {
  return FONT_SIZE_LEVELS.some((l) => l.id === raw) ? raw : DEFAULT_FONT_SIZE;
}

export function fontScaleFor(id) {
  return FONT_SIZE_LEVELS.find((l) => l.id === normalizeFontSize(id)).scale;
}

export function getStoredFontSize() {
  try {
    return normalizeFontSize(localStorage.getItem(FONT_SIZE_STORAGE_KEY));
  } catch {
    return DEFAULT_FONT_SIZE;
  }
}

export function setStoredFontSize(id) {
  const norm = normalizeFontSize(id);
  try {
    localStorage.setItem(FONT_SIZE_STORAGE_KEY, norm);
  } catch {
    // Ignore storage access errors
  }
  return norm;
}
