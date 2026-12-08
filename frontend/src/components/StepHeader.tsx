import { memo } from "react";
import { CheckIcon, DownloadIcon } from "./Icons";

interface StepHeaderProps {
  currentStep: 1 | 2 | 3;
  auditId: number | null;
}

export const StepHeader = memo(function StepHeader({
  currentStep,
  auditId,
}: StepHeaderProps) {
  return (
    <div className="step-header">
      <h1 className="page-title">芯片替代预审</h1>

      <div className="stepper-wrap">
        <div className="stepper" aria-label="三步式预审流程">
          <span className={`step-item ${currentStep > 1 ? "done" : "active"}`}>
            {currentStep > 1 ? <CheckIcon size={12} /> : <span className="step-num">1</span>}
            粗筛预填
          </span>
          <span className="step-sep" aria-hidden="true">
            →
          </span>
          <span
            className={`step-item ${
              currentStep > 2 ? "done" : currentStep === 2 ? "active" : ""
            }`}
          >
            {currentStep > 2 ? <CheckIcon size={12} /> : <span className="step-num">2</span>}
            工况与封装确认
          </span>
          <span className="step-sep" aria-hidden="true">
            →
          </span>
          <span className={`step-item ${currentStep === 3 ? "active" : ""}`}>
            <span className="step-num">3</span> 确定性预审交付
          </span>
        </div>

        {auditId !== null && currentStep === 3 ? (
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
