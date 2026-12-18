from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from reportlab.lib import colors
from reportlab.lib.fonts import addMapping
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.auth import AgentUserContext
from app.core.config import Settings
from app.core.errors import AgentError

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize CSV Formula Injection (FR-004.2 / NFR-003)."""
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    stripped = text.lstrip(" ")
    if text[0] in FORMULA_PREFIXES or (stripped and stripped[0] in FORMULA_PREFIXES):
        return "'" + text
    return text


def render_csv_bytes(columns: List[str], rows: List[List[Any]]) -> bytes:
    """Render UTF-8 with BOM CSV with formula injection neutralization."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([sanitize_csv_cell(col) for col in columns])
    for row in rows:
        writer.writerow([sanitize_csv_cell(cell) for cell in row])
    # UTF-8 with BOM (\ufeff) for Excel compatibility with Traditional Chinese
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


_PDF_TTF_FONT = "WenQuanYiZenHei"
_PDF_TTF_CANDIDATES = (
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
)
_PDF_CJK_FONT = "MSung-Light"


def _ensure_pdf_font() -> str:
    """Register an embedded CJK TrueType font so every PDF viewer renders Traditional Chinese glyphs."""
    registered = pdfmetrics.getRegisteredFontNames()
    if _PDF_TTF_FONT in registered:
        return _PDF_TTF_FONT
    for font_path in _PDF_TTF_CANDIDATES:
        if Path(font_path).is_file():
            try:
                pdfmetrics.registerFont(TTFont(_PDF_TTF_FONT, font_path, subfontIndex=0))
                addMapping(_PDF_TTF_FONT, 0, 0, _PDF_TTF_FONT)
                addMapping(_PDF_TTF_FONT, 1, 0, _PDF_TTF_FONT)
                addMapping(_PDF_TTF_FONT, 0, 1, _PDF_TTF_FONT)
                addMapping(_PDF_TTF_FONT, 1, 1, _PDF_TTF_FONT)
                return _PDF_TTF_FONT
            except Exception:  # noqa: BLE001
                continue
    try:
        if _PDF_CJK_FONT not in registered:
            pdfmetrics.registerFont(UnicodeCIDFont(_PDF_CJK_FONT))
            addMapping(_PDF_CJK_FONT, 0, 0, _PDF_CJK_FONT)
            addMapping(_PDF_CJK_FONT, 1, 0, _PDF_CJK_FONT)
            addMapping(_PDF_CJK_FONT, 0, 1, _PDF_CJK_FONT)
            addMapping(_PDF_CJK_FONT, 1, 1, _PDF_CJK_FONT)
        return _PDF_CJK_FONT
    except Exception:  # noqa: BLE001
        return "Helvetica"


_EMOJI_PDF_MAP = (
    ("🔴", "[!]"),
    ("🟡", "[*]"),
    ("🟢", "[OK]"),
    ("⚪", "[-]"),
)


def render_pdf_bytes(
    *,
    title: str,
    generated_by: str,
    generated_at: str,
    criteria: Dict[str, Any],
    kpi_cards: List[Dict[str, Any]],
    columns: List[str],
    rows: List[List[Any]],
) -> bytes:
    """Render a structured clinical analytics PDF report using ReportLab (FR-004.2)."""
    buf = io.BytesIO()
    font_name = _ensure_pdf_font()
    page_size = landscape(A4) if len(columns) >= 4 else A4
    doc = SimpleDocTemplate(
        buf,
        pagesize=page_size,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=36,
        title=title,
        author=f"OpenELIS Digital MT ({generated_by})",
    )
    base_styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DeTitle", parent=base_styles["Title"], fontName=font_name, fontSize=16, leading=22, wordWrap="CJK"
    )
    h2_style = ParagraphStyle(
        "DeH2", parent=base_styles["Heading2"], fontName=font_name, fontSize=13, leading=18, wordWrap="CJK"
    )
    h3_style = ParagraphStyle(
        "DeH3", parent=base_styles["Heading3"], fontName=font_name, fontSize=11, leading=15, wordWrap="CJK"
    )
    normal_style = ParagraphStyle(
        "DeNormal", parent=base_styles["Normal"], fontName=font_name, fontSize=9.5, leading=14, wordWrap="CJK"
    )
    cell_style = ParagraphStyle(
        "DeCell", parent=base_styles["Normal"], fontName=font_name, fontSize=8.5, leading=12, wordWrap="CJK"
    )
    header_cell_style = ParagraphStyle(
        "DeHeaderCell",
        parent=cell_style,
        textColor=colors.white,
        fontSize=8.5,
        leading=12,
    )
    story: List[Any] = []

    def _safe_xml(val: Any) -> str:
        s = str(val if val is not None else "")
        for em, rep in _EMOJI_PDF_MAP:
            s = s.replace(em, rep)
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    story.append(Paragraph("OpenELIS Global Digital MT Report", title_style))
    story.append(Paragraph(_safe_xml(title), h2_style))
    story.append(Spacer(1, 8))

    meta_lines = [
        f"Generated At: {_safe_xml(generated_at)}",
        f"Generated By: {_safe_xml(generated_by)}",
        f"Query Criteria: {_safe_xml(json.dumps(criteria or {}, ensure_ascii=False))}",
    ]
    for line in meta_lines:
        story.append(Paragraph(line, normal_style))
    story.append(Spacer(1, 12))

    if kpi_cards:
        story.append(Paragraph("KPI Summary", h3_style))
        kpi_data = [[Paragraph("Metric", header_cell_style), Paragraph("Value", header_cell_style)]]
        for card in kpi_cards:
            kpi_data.append([
                Paragraph(_safe_xml(card.get("label", "")), cell_style),
                Paragraph(_safe_xml(f"{card.get('value', '')} {card.get('unit', '')}".strip()), cell_style),
            ])
        kpi_table = Table(kpi_data, colWidths=[min(240, doc.width * 0.45), min(120, doc.width * 0.2)], hAlign="LEFT")
        kpi_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f62fe")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, -1), font_name),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c6c6c6")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f4f4")]),
                    ("PADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(kpi_table)
        story.append(Spacer(1, 14))

    story.append(Paragraph("Data Table", h3_style))
    if columns:
        ncols = len(columns)
        col_widths = [doc.width / ncols] * ncols
        if ncols == 5:
            # Give extra width to prelim result & draft action columns
            col_widths = [doc.width * 0.14, doc.width * 0.13, doc.width * 0.16, doc.width * 0.27, doc.width * 0.30]
        table_data = [[Paragraph(_safe_xml(c), header_cell_style) for c in columns]]
        for r in rows[:200]:
            table_data.append([Paragraph(_safe_xml(str(cell if cell is not None else "")[:240]), cell_style) for cell in r])
        data_table = Table(table_data, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
        data_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#161616")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, -1), font_name),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d0d0d0")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f4f4")]),
                    ("PADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(data_table)
    else:
        story.append(Paragraph("No tabular data available.", normal_style))

    doc.build(story)
    return buf.getvalue()


class ExportArtifactStore:
    """Stores analytics/schedule report payloads on disk for authenticated CSV/PDF export."""

    def __init__(self, settings: Settings) -> None:
        self.base_dir = Path(settings.export_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _artifact_path(self, export_token: str) -> Path:
        # Strict token sanitization preventing path traversal
        safe_token = "".join(ch for ch in export_token if ch.isalnum() or ch in ("_", "-"))
        if not safe_token or safe_token != export_token:
            raise AgentError(
                code="VALIDATION_ERROR",
                status_code=400,
                message="Invalid export_token format.",
                localized_message="匯出代碼格式無效。",
            )
        return self.base_dir / f"{safe_token}.json"

    def save_artifact(
        self,
        *,
        owner_user_id: str,
        generated_by: str,
        title: str,
        criteria: Dict[str, Any],
        kpi_cards: List[Dict[str, Any]],
        columns: List[str],
        rows: List[List[Any]],
        export_token: Optional[str] = None,
    ) -> str:
        token = export_token or f"exp_{uuid.uuid4().hex[:16]}"
        path = self._artifact_path(token)
        payload = {
            "export_token": token,
            "owner_user_id": owner_user_id,
            "generated_by": generated_by,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "title": title,
            "criteria": criteria,
            "kpi_cards": kpi_cards,
            "columns": columns,
            "rows": rows,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
        return token

    def load_artifact(self, export_token: str, user_ctx: AgentUserContext) -> Dict[str, Any]:
        path = self._artifact_path(export_token)
        if not path.exists():
            raise AgentError(
                code="NOT_FOUND",
                status_code=404,
                message=f"Export artifact '{export_token}' not found.",
                localized_message="找不到指定的匯出報表檔案。",
            )
        data = json.loads(path.read_text(encoding="utf-8"))
        owner_id = str(data.get("owner_user_id", ""))
        if owner_id != user_ctx.user_id and not user_ctx.is_global_admin:
            raise AgentError(
                code="RBAC_FORBIDDEN",
                status_code=403,
                message="You do not have permission to download this export artifact.",
                localized_message="您沒有權限下載此報表檔案。",
            )
        return data
