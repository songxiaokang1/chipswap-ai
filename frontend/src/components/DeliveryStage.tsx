import { memo } from "react";
import type {
  AuditEntry,
  CandidateEvaluation,
  ConfirmedAuditResponse,
  ModTolerance,
  PdfEvidenceFocus,
} from "../types";
import { AuditResultPanel } from "./AuditResultPanel";
import { EvidencePanel } from "./EvidencePanel";
import { ArrowLeftIcon } from "./Icons";

interface DeliveryStageProps {
  auditSummary: ConfirmedAuditResponse;
  sourceLabel: string;
  activeUid: string;
  onSelectEntryUid: (uid: string) => void;
  activeEntry: AuditEntry | null;
  selectedCandidate: CandidateEvaluation | null;
  onSelectCandidate: (candMpn: string) => void;
  modTolerance: ModTolerance;
  activeRuleId: string | null;
  onLocateEvidence: (ruleId: string | null, focus: PdfEvidenceFocus) => void;
  evidenceFocus: PdfEvidenceFocus | null;
  onChangeEvidencePage: (page: number) => void;
  onSwitchEvidenceSide: (side: "cand" | "orig") => void;
  checkedBenchIds: Set<string>;
  onToggleBenchItem: (id: string) => void;
  onDeepVerifyLive?: (entry: AuditEntry, cand: CandidateEvaluation) => void;
  deepVerifyBusy?: boolean;
  onBackToConfirm: () => void;
}

function statusDotClass(status: string): string {
  if (status === "GREEN") return "dot-green";
  if (status === "RED") return "dot-red";
  return "dot-amber";
}

function policyLabel(policy: string): string {
  const map: Record<string, string> = {
    strict_same: "严格同封装",
    compact_smd: "紧凑贴片",
    easy_solder: "易焊接",
    custom: "自由多选",
    any: "封装不限",
  };
  return map[policy] ?? policy;
}

export const DeliveryStage = memo(function DeliveryStage({
  auditSummary,
  sourceLabel,
  activeUid,
  onSelectEntryUid,
  activeEntry,
  selectedCandidate,
  onSelectCandidate,
  modTolerance,
  activeRuleId,
  onLocateEvidence,
  evidenceFocus,
  onChangeEvidencePage,
  onSwitchEvidenceSide,
  checkedBenchIds,
  onToggleBenchItem,
  onDeepVerifyLive,
  deepVerifyBusy = false,
  onBackToConfirm,
}: DeliveryStageProps) {
  return (
    <section className="stage-surface" aria-label="第三阶段：确定性预审交付">
      {/* 顶部已确认范围与审查摘要条 */}
      <div className="surface-card delivery-summary-card">
        <div className="delivery-summary-top">
          <div className="delivery-summary-badges">
            <span className="micro-badge blue">{sourceLabel}</span>
            <span className="micro-badge mono">{auditSummary.rule_version}</span>
            <span className="micro-badge">
              {policyLabel(auditSummary.package_preference.policy)} · {auditSummary.mod_tolerance}
            </span>
            <span className="micro-badge tabular">耗时 {Math.round(auditSummary.elapsed_ms)} ms</span>
          </div>

          <button type="button" className="btn" onClick={onBackToConfirm}>
            <ArrowLeftIcon size={13} /> 返回修改工况
          </button>
        </div>

        {/* 多器件切换胶囊栏 */}
        {auditSummary.items.length > 1 ? (
          <div className="delivery-item-tabs" role="tablist" aria-label="本轮已审器件切换">
            {auditSummary.items.map((entry) => {
              const uid = entry.item_uid || entry.bom_item.item_uid || `${entry.bom_item.designator}-${entry.bom_item.mpn}`;
              const isAct = uid === activeUid;
              return (
                <button
                  key={uid}
                  type="button"
                  role="tab"
                  aria-selected={isAct}
                  className={`delivery-item-pill${isAct ? " active" : ""}`}
                  onClick={() => onSelectEntryUid(uid)}
                >
                  <span className={`dot ${statusDotClass(entry.best_status)}`} />
                  <span className="tabular" style={{ fontWeight: 680 }}>
                    {entry.bom_item.designator}
                  </span>
                  <span className="mono">{entry.bom_item.mpn}</span>
                </button>
              );
            })}
          </div>
        ) : null}
      </div>

      {/* 主体双栏：左/主结论区 + 右侧轻磨砂规格证据栏 */}
      <div className="delivery-grid">
        <AuditResultPanel
          auditSummary={auditSummary}
          hideGlobalSummary
          entry={activeEntry}
          selectedCandidate={selectedCandidate}
          onSelectCandidate={onSelectCandidate}
          modTolerance={modTolerance}
          activeRuleId={activeRuleId}
          onLocateEvidence={onLocateEvidence}
          onDeepVerifyLive={onDeepVerifyLive}
          deepVerifyBusy={deepVerifyBusy}
          loading={false}
        />

        <EvidencePanel
          auditId={auditSummary.audit_id}
          itemUid={activeUid}
          candidate={selectedCandidate}
          focus={evidenceFocus}
          onChangePage={onChangeEvidencePage}
          onSwitchSide={onSwitchEvidenceSide}
          checkedBenchIds={checkedBenchIds}
          onToggleBenchItem={onToggleBenchItem}
          onDeepVerifyLive={
            activeEntry && selectedCandidate && onDeepVerifyLive
              ? () => onDeepVerifyLive(activeEntry, selectedCandidate)
              : undefined
          }
          deepVerifyBusy={deepVerifyBusy}
        />
      </div>
    </section>
  );
});
