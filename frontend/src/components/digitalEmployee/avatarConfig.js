/**
 * 數位員工 Widget 頭像設定（Digital Employee avatar configuration）
 *
 * 預設頭像：./assets/digital-employee-avatar.png（兩位醫檢師卡通插圖，256×256 PNG，約 47 KB）
 * 覆寫方式（擇一，前面的優先）：
 *   1. 執行期：在 index.html 或部署設定注入 `window.__DE_AVATAR_URL__ = "https://…/avatar.png"`（不必重新 build）
 *   2. 建置期：Vite 環境變數 `VITE_DE_AVATAR_URL`
 *   3. 都沒設定 → 預設頭像
 */
import defaultAvatar from "./assets/digital-employee-avatar.png";

export const DEFAULT_DE_AVATAR_URL = defaultAvatar;

export function getDigitalEmployeeAvatarUrl() {
  if (typeof window !== "undefined") {
    const runtime = window.__DE_AVATAR_URL__;
    if (typeof runtime === "string" && runtime.trim()) {
      return runtime.trim();
    }
  }
  const buildTime = import.meta.env && import.meta.env.VITE_DE_AVATAR_URL;
  if (typeof buildTime === "string" && buildTime.trim()) {
    return buildTime.trim();
  }
  return DEFAULT_DE_AVATAR_URL;
}
