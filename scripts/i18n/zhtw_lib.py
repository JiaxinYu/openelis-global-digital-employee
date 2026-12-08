"""Shared helpers for the zh-TW locale tooling (stdlib + opencc only)."""
import re

# 簡體字／大陸用語 → 台灣用語（見 docs/i18n/zh-TW-glossary.md 第三節）
# 順序：長詞在前。僅用於「替換」與「禁用詞掃描」。
FORBIDDEN = [
    ("樣本", "檢體"), ("标本", "檢體"), ("標本", "檢體"),
    ("信息", "資訊"), ("資訊", None) if False else ("訊息化", "資訊化"),
    ("默認", "預設"), ("缺省", "預設"),
    ("視頻", "影片"), ("视频", "影片"),
    ("軟件", "軟體"), ("數據", "資料"),
    ("網絡", "網路"), ("用戶", "使用者"), ("創建", "建立"),
    ("設置", "設定"), ("打印", "列印"), ("保存", "儲存"),
    ("登錄", "登入"), ("鏈接", "連結"), ("質控", "品管"),
    ("科室", "科別"), ("檢測", "檢驗"), ("化驗", "檢驗"),
    ("患者", "病人"), ("服務器", "伺服器"), ("界面", "介面"),
    ("激活", "啟用"), ("緩存", "快取"), ("搜索", "搜尋"),
    ("屏幕", "螢幕"), ("內存", "記憶體"), ("字段", "欄位"),
    ("批量", "批次"), ("分析儀", "儀器"),
    ("支持", "支援"), ("導入", "匯入"), ("導出", "匯出"),
    ("優化", "最佳化"), ("密鑰", "金鑰"),
    ("重啟", "重新啟動"),
    # OpenCC s2twp 產生的或台灣不慣用的詞
    ("覆製", "複製"), ("訪問", "存取"), ("型別", "類型"), ("對映", "對應"),
    ("網路橋", "橋接器"), ("賬", "帳"), ("渠道", "管道"), ("響應", "回應"),
    ("當前", "目前"), ("模板", "範本"), ("令牌", "權杖"), ("示例", "範例"),
    ("配置", "設定"), ("協議", "通訊協定"), ("源欄位", "來源欄位"),
    ("訂單", "醫囑"), ("醫囑號", "檢體編號"), ("醫囑編號", "檢體編號"), ("實驗室編號", "檢體編號"), ("參考範圍", "參考值範圍"),
    ("工作列表", "工作清單"), ("實驗室單元", "科別"), ("檢驗科別", "科別"),
    ("病人ID", "病歷號"), ("啟用/禁用", "啟用／停用"), ("禁用", "停用"),
    ("活躍", "啟用中"), ("不匹配", "不符"), ("匹配", "比對"), ("臨床醫生", "臨床醫師"),
    ("醫生", "醫師"), ("生成", "產生"), ("錄入", "輸入"), ("採集", "採檢"),
    ("抗菌藥物敏感性", "抗生素感受性"), ("批准", "核准"), ("優先級", "優先順序"),
    ("級別", "等級"), ("運行", "執行"), ("點擊", "點選"), ("打開", "開啟"),
    ("選中", "選取"), ("文本", "文字"), ("字符串", "字串"), ("字符", "字元"),
    ("腳本", "指令碼"), ("回滾", "還原"), ("刷新", "重新整理"), ("加載", "載入"),
    ("條形碼", "條碼"), ("菜單", "選單"), ("調用", "呼叫"), ("分辨率", "解析度"),
    ("許可權", "權限"), ("程式碼", "代碼"), ("幻燈片", "玻片"), ("轉診", "轉檢"), ("緊急值", "危急值"),
    ("已透過", "已通過"), ("檢驗專案", "檢驗項目"), ("計劃", "計畫"), ("存儲", "儲存"), ("憑據", "憑證"), ("校驗", "驗證"),
    ("任務", "工作"), ("歸檔", "封存"), ("選項卡", "分頁標籤"), ("視圖", "檢視"),
    ("無法撤銷", "無法復原"), ("不可撤銷", "無法復原"), ("撤銷此操作", "復原此操作"),
]
FORBIDDEN = [(a, b) for a, b in FORBIDDEN if b]

# 視語境才需修正的詞：只在 pass2 以「警告」列出，不算失敗
REVIEW = ["文件", "程序"]

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def mask_icu(text):
    """Blank out ICU placeholders/tags so we only look at prose."""
    return re.sub(r"<[^>]*>", " ", text)


def find_forbidden(text):
    # 放寬（有理由）：「登錄號」是 accession number 的台灣標準譯名（NCBI／GenBank 登錄號），不是 login 的「登錄」
    text = text.replace("登錄號", "")
    hits = [a for a, _ in FORBIDDEN if a in text]
    if re.search(r"(?<!電子)郵件", text):
        hits.append("郵件")
    return hits


def apply_forbidden(text, en=None):
    # 「文件」「郵件」等語境詞：只在不屬於「文件夾」類時替換；此處保守處理，交由人工複核
    for a, b in FORBIDDEN:
        if a == "文件" and ("文件夾" in text):
            continue
        text = text.replace(a, b)
    text = re.sub(r"(?<!電子)郵件", "電子郵件", text)
    text = re.sub(r"檢驗科(?!別)", "科別", text)
    if en and re.search(r"\bcritical\b", en, re.I):
        text = text.replace("緊急", "危急")
    if en and re.search(r"\bvalidat", en, re.I):
        text = text.replace("稽核", "審核")
    if en and re.search(r"\bfiles?\b", en, re.I):
        text = text.replace("文件", "檔案")
    # 「面板」：en 原文是 panel（檢驗組合）時才改成組合套餐；其餘（控制面板、側欄等）保留
    if en and re.search(r"\bpanels?\b", en, re.I) and not re.search(r"(control|side|info|detail|mapping|source|summary|right|left) panel", en, re.I):
        text = text.replace("檢驗面板", "組合套餐").replace("面板", "組合套餐")
    text = re.sub(r"(?<!來)源儀器", "來源儀器", text)
    text = re.sub(r"(?<![皇王太])后", "後", text)
    text = text.replace("占比", "佔比")
    # pass2 人工抽樣／術語複核發現的大陸用語：質量→品質（LOINC 的 [質量/體積] 為「mass」，保留）、只讀→唯讀、丟失→遺失、登入號／登記號→登錄號（accession）
    text = re.sub(r"(?<!\[)質量(?!/)", "品質", text)
    for a, b in (("只讀", "唯讀"), ("丟失", "遺失"), ("登入號", "登錄號"), ("登記號", "登錄號")):
        text = text.replace(a, b)
    # pass 的語意：OpenCC 把「通過」轉成「透過」（pass2 人工抽樣 #35 發現「透過率」）。「透過」僅在 via 語意正確。
    for a, b in (("未透過", "未通過"), ("品管透過", "品管通過"), ("檢查透過", "檢查通過"), ("透過率", "通過率"), ("透過驗收", "通過驗收"), ("透過審核", "通過審核")):
        text = text.replace(a, b)
    # 台灣引號用「」，不用 “ ”
    text = re.sub(r"“([^“”]*)”", r"「\1」", text)
    # assign → 指派（「分配」偏大陸用語）；release → 發出（「釋出」用於軟體發行）
    if en and re.search(r"\bassign", en, re.I):
        text = text.replace("重新分配", "重新指派").replace("分配", "指派")
    if en and re.search(r"\breleas", en, re.I):
        text = text.replace("釋出", "發出")
    return text


# s2t 逐字會改動、但在台灣繁體正確的字
S2T_FALSE_POSITIVES = set("床台群准里游干峰污裡麼著於為")
_cc_s2t = None


def simplified_chars(text):
    """Characters that OpenCC s2tw would change, i.e. leftover Simplified chars."""
    global _cc_s2t
    if _cc_s2t is None:
        from opencc import OpenCC
        _cc_s2t = OpenCC("s2tw")
    # 只比對 CJK 字元，避免詞組轉換干擾（逐字）
    out = []
    for ch in text:
        if ch in S2T_FALSE_POSITIVES:
            continue
        if "\u4e00" <= ch <= "\u9fff":
            if _cc_s2t.convert(ch) != ch:
                out.append(ch)
    return out
