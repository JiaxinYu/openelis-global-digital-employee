// node tests/i18n/detect.test.mjs — 偵測器純函式自測（不連網）
import { findUntranslated, findKeyLeaks, findMojibake, findSimplified } from "./lib/common.mjs";
let bad = 0;
const t = (n, c) => { if (!c) { bad++; console.log("FAIL", n); } else console.log("PASS", n); };
t("未翻譯：整句英文", findUntranslated("Add new patient").length === 1);
t("允許：縮寫與代碼", findUntranslated("WBC ALT HIV-1 ID").length === 0);
t("允許：品牌", findUntranslated("OpenELIS Global").length === 0);
t("中文夾縮寫不誤報", findUntranslated("檢體編號 ABC123（QC）").length === 0);
t("單位不誤報", findUntranslated("5.2 mmol/L").length === 0);
t("單一小寫英文單字視為未翻譯", findUntranslated("儲存 cancel").length === 1);
t("key 外露", findKeyLeaks("label.mgmt.quality.qcPass").length === 1);
t("網域不是 key", findKeyLeaks("see trial.astai.me or a.b.com").length === 0);
t("亂碼 FFFD", findMojibake("abc�def").length === 1);
t("亂碼 Ã©", findMojibake("cafÃ©").length === 1);
t("簡體字", findSimplified("检测结果").chars.length > 0);
t("台灣用語無誤報", findSimplified("檢驗結果、病人、檢體編號、臨床").chars.length === 0 && findSimplified("檢驗結果").terms.length === 0);
t("大陸用語", findSimplified("請登錄用戶").terms.length === 2);
process.exit(bad ? 1 : 0);
