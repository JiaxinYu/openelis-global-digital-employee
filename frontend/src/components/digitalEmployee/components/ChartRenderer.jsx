import React, { useState } from "react";
import { Button, Tag } from "@carbon/react";
import { Download } from "@carbon/icons-react";
import { getMessage } from "../i18n/messages";

const CHART_COLORS = [
  "#0f62fe",
  "#1192e8",
  "#009d9a",
  "#8a3ffc",
  "#fa4d56",
  "#f1c21b",
  "#198038",
  "#d12771",
];

function formatNumber(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return String(val ?? "");
  if (Math.abs(num) >= 1000) return num.toLocaleString();
  return Number.isInteger(num) ? String(num) : num.toFixed(1);
}

function truncateLabel(label, maxLen = 14) {
  const s = String(label ?? "");
  return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s;
}

function BarSvgChart({ data, yLabel }) {
  const rotateLabels =
    data.length >= 4 || data.some((d) => String(d.label ?? "").length > 6);
  const width = 440;
  const height = rotateLabels ? 225 : 195;
  const padLeft = 46;
  const padRight = 22;
  const padTop = 20;
  const padBottom = rotateLabels ? 72 : 46;
  const chartW = width - padLeft - padRight;
  const chartH = height - padTop - padBottom;
  const maxVal = Math.max(...data.map((d) => Number(d.value) || 0), 1);
  const gap = 12;
  const barW = Math.max(
    12,
    (chartW - gap * (data.length + 1)) / Math.max(data.length, 1),
  );

  return (
    <svg
      className="de-chart-svg"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={yLabel || "Bar chart"}
    >
      {[0, 0.5, 1].map((ratio, idx) => {
        const y = padTop + chartH * (1 - ratio);
        return (
          <g key={`grid-${idx}`}>
            <line
              x1={padLeft}
              y1={y}
              x2={width - padRight}
              y2={y}
              stroke="#e0e0e0"
              strokeDasharray="2 2"
            />
            <text
              x={padLeft - 6}
              y={y + 3}
              textAnchor="end"
              className="de-svg-axis-text"
            >
              {formatNumber(maxVal * ratio)}
            </text>
          </g>
        );
      })}
      <line
        x1={padLeft}
        y1={padTop + chartH}
        x2={width - padRight}
        y2={padTop + chartH}
        stroke="#8d8d8d"
      />
      {data.map((d, idx) => {
        const val = Math.max(0, Number(d.value) || 0);
        const h = (val / maxVal) * chartH;
        const x = padLeft + gap + idx * (barW + gap);
        const y = padTop + chartH - h;
        const color = CHART_COLORS[idx % CHART_COLORS.length];
        return (
          <g key={`bar-${idx}`}>
            <rect
              x={x}
              y={y}
              width={barW}
              height={Math.max(h, 1)}
              fill={color}
              rx="2"
            >
              <title>{`${d.label}: ${formatNumber(val)}`}</title>
            </rect>
            <text
              x={x + barW / 2}
              y={Math.max(padTop + 10, y - 4)}
              textAnchor="middle"
              className="de-svg-val-text"
            >
              {formatNumber(val)}
            </text>
            {rotateLabels ? (
              <text
                x={x + barW / 2}
                y={padTop + chartH + 12}
                textAnchor="end"
                transform={`rotate(-24 ${x + barW / 2} ${padTop + chartH + 12})`}
                className="de-svg-axis-text"
              >
                {truncateLabel(d.label, data.length > 6 ? 9 : 14)}
              </text>
            ) : (
              <text
                x={x + barW / 2}
                y={padTop + chartH + 14}
                textAnchor="middle"
                className="de-svg-axis-text"
              >
                {truncateLabel(d.label, 11)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

function LineOrAreaSvgChart({ data, isArea, yLabel }) {
  const width = 360;
  const height = 190;
  const padLeft = 42;
  const padRight = 18;
  const padTop = 18;
  const padBottom = 42;
  const chartW = width - padLeft - padRight;
  const chartH = height - padTop - padBottom;
  const maxVal = Math.max(...data.map((d) => Number(d.value) || 0), 1);
  const stepX = data.length > 1 ? chartW / (data.length - 1) : 0;

  const points = data.map((d, idx) => {
    const val = Math.max(0, Number(d.value) || 0);
    const x = data.length > 1 ? padLeft + idx * stepX : padLeft + chartW / 2;
    const y = padTop + chartH - (val / maxVal) * chartH;
    return { x, y, val, label: d.label };
  });

  const linePath = points
    .map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
    .join(" ");

  const areaPath =
    points.length > 0
      ? `${linePath} L ${points[points.length - 1].x.toFixed(1)} ${(padTop + chartH).toFixed(1)} L ${points[0].x.toFixed(1)} ${(padTop + chartH).toFixed(1)} Z`
      : "";

  return (
    <svg
      className="de-chart-svg"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={yLabel || (isArea ? "Area chart" : "Line chart")}
    >
      {[0, 0.5, 1].map((ratio, idx) => {
        const y = padTop + chartH * (1 - ratio);
        return (
          <g key={`lgrid-${idx}`}>
            <line
              x1={padLeft}
              y1={y}
              x2={width - padRight}
              y2={y}
              stroke="#e0e0e0"
              strokeDasharray="2 2"
            />
            <text
              x={padLeft - 6}
              y={y + 3}
              textAnchor="end"
              className="de-svg-axis-text"
            >
              {formatNumber(maxVal * ratio)}
            </text>
          </g>
        );
      })}
      <line
        x1={padLeft}
        y1={padTop + chartH}
        x2={width - padRight}
        y2={padTop + chartH}
        stroke="#8d8d8d"
      />
      {isArea && areaPath && (
        <path d={areaPath} fill="rgba(15, 98, 254, 0.16)" />
      )}
      {linePath && (
        <path d={linePath} fill="none" stroke="#0f62fe" strokeWidth="2.2" />
      )}
      {points.map((p, idx) => (
        <g key={`pt-${idx}`}>
          <circle cx={p.x} cy={p.y} r="3.5" fill="#0f62fe">
            <title>{`${p.label}: ${formatNumber(p.val)}`}</title>
          </circle>
          {(data.length <= 7 ||
            idx === 0 ||
            idx === data.length - 1 ||
            idx % 2 === 0) && (
            <text
              x={p.x}
              y={padTop + chartH + 16}
              textAnchor="middle"
              className="de-svg-axis-text"
            >
              {truncateLabel(p.label, 9)}
            </text>
          )}
        </g>
      ))}
    </svg>
  );
}

function PieSvgChart({ data }) {
  const total = data.reduce(
    (sum, d) => sum + Math.max(0, Number(d.value) || 0),
    0,
  );
  if (total <= 0) {
    return null;
  }

  const cx = 82;
  const cy = 82;
  const r = 64;
  const { slices } = data.reduce(
    (acc, d, idx) => {
      const val = Math.max(0, Number(d.value) || 0);
      const frac = val / total;
      const angle = frac * Math.PI * 2;
      const startAngle = acc.angle;
      const endAngle = startAngle + angle;

      const x1 = cx + r * Math.cos(startAngle);
      const y1 = cy + r * Math.sin(startAngle);
      const x2 = cx + r * Math.cos(endAngle);
      const y2 = cy + r * Math.sin(endAngle);
      const largeArc = angle > Math.PI ? 1 : 0;
      const color = CHART_COLORS[idx % CHART_COLORS.length];

      const path =
        frac >= 0.999
          ? null
          : `M ${cx} ${cy} L ${x1.toFixed(2)} ${y1.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${x2.toFixed(2)} ${y2.toFixed(2)} Z`;

      acc.slices.push({
        label: d.label,
        val,
        pct: (frac * 100).toFixed(1),
        color,
        path,
      });
      return { angle: endAngle, slices: acc.slices };
    },
    { angle: -Math.PI / 2, slices: [] },
  );

  return (
    <div className="de-pie-wrapper">
      <svg
        className="de-pie-svg"
        viewBox="0 0 164 164"
        role="img"
        aria-label="Pie chart"
      >
        {slices.map((s, idx) =>
          s.path ? (
            <path
              key={`slice-${idx}`}
              d={s.path}
              fill={s.color}
              stroke="#ffffff"
              strokeWidth="1.2"
            >
              <title>{`${s.label}: ${formatNumber(s.val)} (${s.pct}%)`}</title>
            </path>
          ) : (
            <circle key={`slice-${idx}`} cx={cx} cy={cy} r={r} fill={s.color}>
              <title>{`${s.label}: ${formatNumber(s.val)} (100%)`}</title>
            </circle>
          ),
        )}
      </svg>
      <ul className="de-pie-legend">
        {slices.slice(0, 8).map((s, idx) => (
          <li key={`leg-${idx}`} className="de-pie-legend-item">
            <span
              className="de-pie-swatch"
              style={{ backgroundColor: s.color }}
            />
            <span className="de-pie-label" title={s.label}>
              {truncateLabel(s.label, 18)}
            </span>
            <span className="de-pie-val">{s.pct}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function ChartRenderer({
  analytics,
  locale = "en",
  onDownloadExport,
}) {
  const [downloadingFmt, setDownloadingFmt] = useState(null);
  const [exportErr, setExportErr] = useState("");

  if (!analytics) return null;

  const kpiCards = Array.isArray(analytics.kpi_cards)
    ? analytics.kpi_cards
    : [];
  const chartSpec = analytics.chart_spec || null;
  const chartData = Array.isArray(chartSpec?.data) ? chartSpec.data : [];
  const columns = Array.isArray(analytics.table_columns)
    ? analytics.table_columns
    : [];
  const rows = Array.isArray(analytics.table_rows) ? analytics.table_rows : [];
  const exportToken = analytics.export_token || "";

  const handleExport = async (fmt) => {
    if (!exportToken || !onDownloadExport) return;
    setDownloadingFmt(fmt);
    setExportErr("");
    try {
      await onDownloadExport(exportToken, fmt);
    } catch (err) {
      setExportErr(err?.localizedMessage || err?.message || "Export failed");
    } finally {
      setDownloadingFmt(null);
    }
  };

  const chartType = String(chartSpec?.type || "bar").toLowerCase();

  return (
    <div className="de-analytics-block" data-testid="de-analytics-block">
      {kpiCards.length > 0 && (
        <div className="de-kpi-grid">
          {kpiCards.map((card, idx) => (
            <div key={`kpi-${idx}`} className="de-kpi-card">
              <div className="de-kpi-label">{card.label}</div>
              <div className="de-kpi-value">
                {formatNumber(card.value)}
                {card.unit ? (
                  <span className="de-kpi-unit">{card.unit}</span>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      )}

      {chartSpec && (
        <div className="de-chart-box" data-testid="de-chart-box">
          {chartSpec.title && (
            <div className="de-chart-title">{chartSpec.title}</div>
          )}
          {chartData.length === 0 ? (
            <div className="de-chart-empty">
              {getMessage(locale, "digitalEmployee.chart.noData")}
            </div>
          ) : chartType === "pie" ? (
            <PieSvgChart data={chartData} />
          ) : chartType === "line" ? (
            <LineOrAreaSvgChart
              data={chartData}
              isArea={false}
              yLabel={chartSpec.y_label}
            />
          ) : chartType === "area" ? (
            <LineOrAreaSvgChart
              data={chartData}
              isArea
              yLabel={chartSpec.y_label}
            />
          ) : (
            <BarSvgChart data={chartData} yLabel={chartSpec.y_label} />
          )}
        </div>
      )}

      {columns.length > 0 && (
        <div className="de-table-wrapper">
          <div className="de-table-meta">
            <Tag size="sm" type="cool-gray">
              {getMessage(locale, "digitalEmployee.chart.rowsCount", {
                count: rows.length,
              })}
            </Tag>
          </div>
          <div className="de-table-scroll">
            <table className="de-data-table">
              <thead>
                <tr>
                  {columns.map((col, idx) => (
                    <th key={`th-${idx}`}>{col}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, 50).map((row, rIdx) => (
                  <tr key={`tr-${rIdx}`}>
                    {(Array.isArray(row) ? row : Object.values(row || {})).map(
                      (cell, cIdx) => (
                        <td key={`td-${rIdx}-${cIdx}`}>{String(cell ?? "")}</td>
                      ),
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {exportToken && (
        <div className="de-export-actions">
          <Button
            kind="tertiary"
            size="sm"
            renderIcon={Download}
            disabled={Boolean(downloadingFmt)}
            onClick={() => handleExport("csv")}
            data-testid="de-export-csv-btn"
          >
            {getMessage(locale, "digitalEmployee.chart.exportCsv")}
          </Button>
          <Button
            kind="tertiary"
            size="sm"
            renderIcon={Download}
            disabled={Boolean(downloadingFmt)}
            onClick={() => handleExport("pdf")}
            data-testid="de-export-pdf-btn"
          >
            {getMessage(locale, "digitalEmployee.chart.exportPdf")}
          </Button>
          {exportErr && <span className="de-inline-error">{exportErr}</span>}
        </div>
      )}
    </div>
  );
}
