import { memo } from "react";
import { CheckIcon, DownloadIcon } from "./Icons";

interface StepHeaderProps {
  activeDesignator: string;
  activeMpn: string;
  sourceLabel: string;
  hasAuditResult: boolean;
  auditId: number | null;
  elapsedMs: number | null;
  costSavingPct: number | null;
}

export const StepHeader = memo(function StepHeader({
  activeDesignator,
  activeMpn,
  sourceLabel,
  hasAuditResult,
  auditId,
  elapsedMs,
  costSavingPct,
}: StepHeaderProps) {
  return (
    <div className="step-header">
      <div className="title-row">
        <h1 className="page-title">芯片替代预审</h1>
        <div className="page-subtitle tabular">
          {activeMpn ? (
            <>
              <strong>
                {activeDesignator} · {activeMpn}
              </strong>
              {" · "}
              {sourceLabel}
            </>
          ) : (
            sourceLabel
          )}
          {hasAuditResult && elapsedMs !== null ? ` · ${elapsedMs} ms` : ""}
          {hasAuditResult && costSavingPct !== null && costSavingPct > 0
            ? ` · 预估降本 ${costSavingPct}%`
            : ""}
        </div>
      </div>

      <div className="stepper-wrap">
        <div className="stepper" aria-label="三步式预审流程">
          <span className="step-item done">
            <CheckIcon size={12} /> 粗筛预填
          </span>
          <span className="step-sep" aria-hidden="true">
            →
          </span>
          <span className={`step-item ${hasAuditResult ? "done" : "active"}`}>
            {hasAuditResult ? <CheckIcon size={12} /> : <span className="step-num">2</span>}
            工况与封装确认
          </span>
          <span className="step-sep" aria-hidden="true">
            →
          </span>
          <span className={`step-item ${hasAuditResult ? "active" : ""}`}>
            <span className="step-num">3</span> 确定性预审交付
          </span>
        </div>

        {auditId !== null ? (
          <a
            className="btn"
            href={`/api/bom/export/${auditId}`}
            download={`chipswap_preaudit_${auditId}.xlsx`}
          >
            <DownloadIcon size={13} /> 导出报告 (.xlsx)
          </a>
        ) : null}
      </div>
    </div>
  );
});
