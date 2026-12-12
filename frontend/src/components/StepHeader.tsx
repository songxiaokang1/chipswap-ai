import { memo, useLayoutEffect, useRef } from "react";
import { ArrowRightIcon, CheckIcon, DownloadIcon } from "./Icons";

export type WorkflowStage = 1 | 2 | 3;

interface StepHeaderProps {
  currentStep: WorkflowStage;
  canEnterStep2: boolean;
  canEnterStep3: boolean;
  onNavigateStep: (step: WorkflowStage) => void;
  canExport: boolean;
  auditId: number | null;
}

const STAGE_TITLES: Record<WorkflowStage, string> = {
  1: "粗筛预填",
  2: "工况与封装确认",
  3: "确定性预审交付",
};

export const StepHeader = memo(function StepHeader({
  currentStep,
  canEnterStep2,
  canEnterStep3,
  onNavigateStep,
  canExport,
  auditId,
}: StepHeaderProps) {
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const previousStep = useRef(currentStep);

  // 阶段切换时在首帧呈现新页面顶部，并整理键盘焦点。
  useLayoutEffect(() => {
    if (previousStep.current === currentStep) return;
    previousStep.current = currentStep;
    window.scrollTo({ top: 0, behavior: "instant" });
    headingRef.current?.focus({ preventScroll: true });
  }, [currentStep]);

  const isStepClickable = (step: WorkflowStage): boolean => {
    if (step === currentStep) return false;
    if (step === 1) return true;
    if (step === 2) return canEnterStep2;
    return canEnterStep3;
  };

  return (
    <div className="step-header">
      <h1 ref={headingRef} tabIndex={-1} className="page-title">
        {STAGE_TITLES[currentStep]}
      </h1>

      <div className="stepper-wrap">
        {canExport && auditId !== null ? (
          <a
            className="btn btn-export"
            href={`/api/bom/export/${auditId}`}
            download={`chipswap_preaudit_${auditId}.xlsx`}
          >
            <DownloadIcon size={13} /> 导出 Excel (.xlsx)
          </a>
        ) : null}
        <nav className="stepper" aria-label="三步式预审流程">
          {([1, 2, 3] as const).map((step, idx) => {
            const active = currentStep === step;
            const done = step < currentStep;
            const clickable = isStepClickable(step);
            const label = STAGE_TITLES[step];
            return (
              <span key={step} className="step-slot">
                {idx > 0 ? <ArrowRightIcon className="step-sep" size={11} /> : null}
                <button
                  type="button"
                  className={`step-item${active ? " active" : ""}${done ? " done" : ""}`}
                  aria-current={active ? "step" : undefined}
                  aria-label={`第 ${step} 步，${label}${done ? "，已完成" : ""}`}
                  disabled={!clickable}
                  onClick={() => onNavigateStep(step)}
                >
                  <span className="step-num" aria-hidden="true">
                    {done ? <CheckIcon size={11} /> : step}
                  </span>
                  <span>{label}</span>
                </button>
              </span>
            );
          })}
        </nav>
      </div>
    </div>
  );
});
