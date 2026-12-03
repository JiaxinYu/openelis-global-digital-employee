import React, { useState } from "react";
import { Button, Tag } from "@carbon/react";
import { CheckmarkFilled, CloseFilled, Copy, Undo } from "@carbon/icons-react";
import { getMessage } from "../i18n/messages";

function statusTagProps(status, locale) {
  const norm = String(status || "PENDING").toUpperCase();
  switch (norm) {
    case "APPLIED":
    case "PARTIAL":
      return {
        type: "green",
        label: getMessage(locale, "digitalEmployee.hitl.statusApplied"),
      };
    case "EXECUTED":
    case "CONFIRMED":
      return {
        type: "green",
        label: getMessage(locale, "digitalEmployee.hitl.statusConfirmed"),
      };
    case "UNDONE":
      return {
        type: "cool-gray",
        label: getMessage(locale, "digitalEmployee.hitl.statusUndone"),
      };
    case "REJECTED":
      return {
        type: "red",
        label: getMessage(locale, "digitalEmployee.hitl.statusRejected"),
      };
    case "EXPIRED":
      return {
        type: "warm-gray",
        label: getMessage(locale, "digitalEmployee.hitl.statusExpired"),
      };
    case "FAILED":
      return {
        type: "red",
        label: getMessage(locale, "digitalEmployee.hitl.statusFailed"),
      };
    default:
      return {
        type: "blue",
        label: getMessage(locale, "digitalEmployee.hitl.statusPending"),
      };
  }
}

export default function HitlActionCard({
  pendingAction,
  formFillPlan,
  locale = "en",
  onConfirm,
  onReject,
  onUndoFill,
  canUndo = false,
  isProcessing = false,
}) {
  const [copiedSecret, setCopiedSecret] = useState(false);

  if (!pendingAction) return null;

  const actionId = pendingAction.action_id || pendingAction.id;
  const tier = Number(pendingAction.tier || 2);
  const actionType = String(pendingAction.action_type || "");
  const status = String(pendingAction.status || "PENDING").toUpperCase();
  const isFormFill = actionType === "FORM_FILL" || tier === 1;
  const plan = formFillPlan || (isFormFill ? pendingAction.payload : null);
  const items = Array.isArray(plan?.items) ? plan.items : [];
  const payload = pendingAction.payload || {};
  const secretOnce =
    pendingAction.secretOnce || pendingAction.secret_once || "";
  const errorText = pendingAction.errorMessage || "";

  const tierLabel =
    tier === 1
      ? getMessage(locale, "digitalEmployee.hitl.tier1Badge")
      : tier === 3
        ? getMessage(locale, "digitalEmployee.hitl.tier3Badge")
        : getMessage(locale, "digitalEmployee.hitl.tier2Badge");

  const statusMeta = statusTagProps(status, locale);
  const emptyVal = getMessage(locale, "digitalEmployee.hitl.emptyVal");

  const handleCopySecret = async () => {
    if (!secretOnce) return;
    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(secretOnce);
      }
      setCopiedSecret(true);
      setTimeout(() => setCopiedSecret(false), 2500);
    } catch {
      // Ignore clipboard failures
    }
  };

  const detailEntries = !isFormFill
    ? Object.entries(payload).filter(
        ([k, v]) =>
          v !== null &&
          v !== undefined &&
          v !== "" &&
          !(Array.isArray(v) && v.length === 0) &&
          !(
            typeof v === "object" &&
            !Array.isArray(v) &&
            Object.keys(v).length === 0
          ) &&
          k !== "items",
      )
    : [];

  return (
    <div
      className={`de-hitl-card de-hitl-card--${status.toLowerCase()}`}
      data-testid="de-hitl-card"
      data-action-id={actionId}
    >
      <div className="de-hitl-header">
        <div className="de-hitl-badges">
          <Tag size="sm" type={tier === 1 ? "teal" : "purple"}>
            {tierLabel}
          </Tag>
          {isFormFill && (
            <Tag size="sm" type="high-contrast">
              {getMessage(locale, "digitalEmployee.hitl.noAutoSubmitTag")}
            </Tag>
          )}
        </div>
        <Tag size="sm" type={statusMeta.type}>
          {statusMeta.label}
        </Tag>
      </div>

      {pendingAction.summary && (
        <div className="de-hitl-summary">{pendingAction.summary}</div>
      )}

      {isFormFill && items.length > 0 && (
        <div className="de-hitl-table-wrap">
          <table className="de-hitl-table">
            <thead>
              <tr>
                <th>{getMessage(locale, "digitalEmployee.hitl.colField")}</th>
                <th>{getMessage(locale, "digitalEmployee.hitl.colChange")}</th>
                <th>{getMessage(locale, "digitalEmployee.hitl.colStatus")}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item, idx) => {
                const isReady = item.status === "READY";
                const currText = item.currentValue
                  ? String(item.currentValue)
                  : emptyVal;
                const propText =
                  item.proposedValue != null && item.proposedValue !== ""
                    ? String(item.proposedValue)
                    : emptyVal;
                return (
                  <tr
                    key={`${item.fieldId || idx}`}
                    className={isReady ? "" : "de-hitl-row-skipped"}
                  >
                    <td className="de-hitl-field-name" title={item.fieldId}>
                      {item.label || item.fieldId}
                    </td>
                    <td className="de-hitl-diff-cell">
                      {isReady ? (
                        <>
                          <span className="de-hitl-old">{currText}</span>
                          <span className="de-hitl-arrow"> → </span>
                          <strong className="de-hitl-new">{propText}</strong>
                        </>
                      ) : (
                        <span className="de-hitl-skip-reason">
                          {item.skipReason ||
                            getMessage(locale, "digitalEmployee.hitl.skipped")}
                        </span>
                      )}
                    </td>
                    <td>
                      <Tag size="sm" type={isReady ? "green" : "gray"}>
                        {isReady
                          ? getMessage(locale, "digitalEmployee.hitl.ready")
                          : getMessage(locale, "digitalEmployee.hitl.skipped")}
                      </Tag>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div className="de-hitl-safety-note">
            {getMessage(locale, "digitalEmployee.chat.noAutoSubmitNotice")}
          </div>
        </div>
      )}

      {!isFormFill && detailEntries.length > 0 && (
        <dl className="de-hitl-kv">
          {detailEntries.map(([key, val]) => (
            <div key={key} className="de-hitl-kv-row">
              <dt>{key}</dt>
              <dd>
                {typeof val === "object" ? JSON.stringify(val) : String(val)}
              </dd>
            </div>
          ))}
        </dl>
      )}

      {secretOnce && (
        <div
          className="de-secret-once-box"
          data-testid="de-webhook-secret-once"
        >
          <div className="de-secret-once-title">
            {getMessage(locale, "digitalEmployee.hitl.secretOnceTitle")}
          </div>
          <div className="de-secret-once-hint">
            {getMessage(locale, "digitalEmployee.hitl.secretOnceHint")}
          </div>
          <div className="de-secret-once-value-row">
            <code className="de-secret-code">{secretOnce}</code>
            <Button
              kind="ghost"
              size="sm"
              renderIcon={Copy}
              onClick={handleCopySecret}
            >
              {copiedSecret
                ? getMessage(locale, "digitalEmployee.hitl.copied")
                : getMessage(locale, "digitalEmployee.hitl.copySecret")}
            </Button>
          </div>
        </div>
      )}

      {errorText && <div className="de-inline-error">{errorText}</div>}

      <div className="de-hitl-actions">
        {status === "PENDING" && (
          <>
            <Button
              kind="primary"
              size="sm"
              renderIcon={CheckmarkFilled}
              disabled={isProcessing}
              onClick={() => onConfirm?.(actionId, pendingAction, plan)}
              data-testid="de-hitl-confirm-btn"
            >
              {isFormFill
                ? getMessage(locale, "digitalEmployee.hitl.confirmFormFill")
                : getMessage(locale, "digitalEmployee.hitl.confirmAction")}
            </Button>
            <Button
              kind="danger--tertiary"
              size="sm"
              renderIcon={CloseFilled}
              disabled={isProcessing}
              onClick={() => onReject?.(actionId)}
              data-testid="de-hitl-reject-btn"
            >
              {getMessage(locale, "digitalEmployee.hitl.rejectAction")}
            </Button>
          </>
        )}

        {isFormFill &&
          (status === "APPLIED" || status === "PARTIAL") &&
          canUndo && (
            <Button
              kind="secondary"
              size="sm"
              renderIcon={Undo}
              disabled={isProcessing}
              onClick={() => onUndoFill?.(actionId)}
              data-testid="de-form-undo-btn"
            >
              {getMessage(locale, "digitalEmployee.hitl.undoFill")}
            </Button>
          )}
      </div>
    </div>
  );
}
