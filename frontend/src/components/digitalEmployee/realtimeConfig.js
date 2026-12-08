/**
 * 數位員工即時通知設定（Digital Employee realtime notification config）
 *
 * 預設：先試 SSE（/notifications/stream），失敗時 30 秒輪詢並退避重連。
 * 有些反向代理 / 通道（例如試用站的 tunnelmole 公開網址）不支援長連線串流，SSE 會一直 504，
 * 這時可以關掉 SSE、只用輪詢（擇一，前面的優先）：
 *   1. 執行期：index.html 注入 `window.__DE_DISABLE_SSE__ = true`（不必重新 build）
 *   2. 建置期：Vite 環境變數 `VITE_DE_DISABLE_SSE=true`
 * 另外，就算沒關，SSE 連續失敗 MAX_SSE_FAILURES 次（從未連上）就停止重試、只輪詢，避免一直重開連線。
 */
export const MAX_SSE_FAILURES = 3;

const truthy = (v) =>
  v === true || (typeof v === "string" && /^(1|true|yes|on)$/i.test(v.trim()));

export function isSseDisabled() {
  if (
    typeof window !== "undefined" &&
    window.__DE_DISABLE_SSE__ !== undefined
  ) {
    return truthy(window.__DE_DISABLE_SSE__);
  }
  const buildTime = import.meta.env && import.meta.env.VITE_DE_DISABLE_SSE;
  return truthy(buildTime);
}
