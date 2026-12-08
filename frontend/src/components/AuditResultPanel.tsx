import { memo } from "react";
import type {
  AuditEntry,
  CandidateEvaluation,
  ModTolerance,
  PdfEvidenceFocus,
  SubcircuitCheck,
} from "../types";
import { AlertIcon, ArrowRightIcon, CheckIcon, ShieldCheckIcon, XIcon } from "./Icons";

interface AuditResultPanelProps {
  entry: AuditEntry | null;
  selectedCandidate: CandidateEvaluation | null;
  onSelectCandidate: (candMpn: string) => void;
  modTolerance: ModTolerance;
  activeRuleId: string | null;
  onLocateEvidence: (ruleId: string | null, focus: PdfEvidenceFocus) => void;
  loading: boolean;
}

function mapRuleToParamKeys(ruleId: string): string[] {
  switch (ruleId) {
    case "R_SOA_VIN":
    case "R_TOPO_DROPOUT":
      return ["vin_max", "vin_abs_max", "vin_min", "dropout_v"];
    case "R_FB_DIVIDER_WC":
      return ["vref", "vref_tol_pct", "vout"];
    case "R_EN_SOA":
    case "R_EN_LOGIC":
      return ["en_vmax", "en_active_high"];
    case "R_THERMAL_SOA":
      return ["r_theta_ja", "tj_max", "temp_max"];
    case "R_LDO_ESR":
      return ["cout_mlcc_ok", "vout"];
    case "R_INDUCTOR_RIPPLE":
      return ["fsw", "iout_max"];
    case "R_LOGIC_MARGIN":
      return ["vih_min", "voh_min", "vin_max"];
    default:
      return ["vin_max", "vref", "vout"];
  }
}

function statusDotClass(status: string): string {
  if (status === "GREEN") return "dot-green";
  if (status === "RED") return "dot-red";
  return "dot-amber";
}

function statusLabel(status: string, modCode: string): string {
  if (status === "GREEN") return "L0 · 零改直替";
  if (status === "RED") return "RED · 硬阻断";
  if (status === "REVIEW_REQUIRED") return "待人工复核";
  if (modCode.startsWith("L1")) return "L1 · 需改阻容";
  if (modCode.startsWith("L2")) return "L2 · 需改封装";
  return `${modCode} · 需复核`;
}

export const AuditResultPanel = memo(function AuditResultPanel({
  entry,
  selectedCandidate,
  onSelectCandidate,
  modTolerance,
  activeRuleId,
  onLocateEvidence,
  loading,
}: AuditResultPanelProps) {
  if (loading && !entry) {
    return (
      <section className="glass-panel panel-enter" aria-label="候选与预审结论">
        <div className="panel-head">
          <h2 className="panel-title">候选与预审结论</h2>
        </div>
        <div className="skeleton-pulse" style={{ height: 420, borderRadius: 12 }} />
      </section>
    );
  }

  if (!entry) {
    return (
      <section className="glass-panel panel-enter" aria-label="候选与预审结论">
        <div className="panel-head">
          <h2 className="panel-title">候选与预审结论</h2>
        </div>
        <div className="empty-placeholder">
          在左侧确认待替芯片工况与封装偏好后，点击「执行确定性物理预审」查看 CA-ZDSA 验算结论。
        </div>
      </section>
    );
  }

  const candidates = entry.all_candidates || [];
  const cand = selectedCandidate ?? entry.best_candidate ?? candidates[0] ?? null;

  const triggerCheckEvidence = (chk: SubcircuitCheck) => {
    if (!cand) return;
    const keys = mapRuleToParamKeys(chk.rule_id);
    const matchedParam =
      cand.param_comparisons.find((p) => keys.includes(p.param_key)) ??
      cand.param_comparisons[0];
    if (matchedParam) {
      onLocateEvidence(chk.rule_id, {
        pdf: matchedParam.cand.pdf || cand.cand_pdf,
        page: matchedParam.cand.page || 2,
        keyword: matchedParam.cand.keyword || matchedParam.cand.value,
        title: `${chk.dimension} · ${matchedParam.param_label}`,
        valueText: matchedParam.cand.value,
        snippet: matchedParam.cand.snippet || chk.detail,
        side: "cand",
      });
    } else {
      onLocateEvidence(chk.rule_id, {
        pdf: cand.cand_pdf,
        page: 2,
        keyword: "",
        title: chk.dimension,
        valueText: chk.result,
        snippet: chk.detail,
        side: "cand",
      });
    }
  };

  const ecoCount = cand ? cand.eco_patches.length : 0;
  const passCount = cand
    ? cand.subcircuit_checks.filter((c) => c.status === "GREEN").length
    : 0;
  const matchedPinCount = cand
    ? cand.pin_comparisons.filter((p) => p.status === "GREEN").length
    : 0;

  return (
    <section className="glass-panel panel-enter" aria-label="候选与预审结论">
      <div className="panel-head">
        <h2 className="panel-title">候选与预审结论</h2>
        <div style={{ display: "flex", alignItems: "center", gap: 7 }}>
          {cand ? (
            <span className="micro-badge mono">
              {cand.cand_package}
              {cand.pin_to_pin ? " 同构" : ""}
            </span>
          ) : null}
          {cand ? (
            <span
              className={`micro-badge ${
                cand.cand_verification_status === "VERIFIED" ? "green" : "amber"
              }`}
            >
              <ShieldCheckIcon size={11} /> {cand.cand_verification_status}
            </span>
          ) : null}
        </div>
      </div>

      {!cand ? (
        <div className="notice-strip warn">
          <span>{entry.note || "当前条件下暂无匹配候选料，请调整封装偏好或放宽过滤条件。"}</span>
        </div>
      ) : (
        <>
          {/* 候选芯片磨砂玻璃对比卡片 */}
          <div className="cand-grid" role="tablist" aria-label="国产候选方案切换">
            {candidates.map((c) => {
              const isSelected = c.cand_mpn === cand.cand_mpn;
              const score = modTolerance === "L0" ? c.scores.zero_mod : c.scores.max_saving;
              const badgeTone =
                c.status === "GREEN" ? "green" : c.status === "RED" ? "red" : "amber";
              return (
                <button
                  key={c.cand_mpn}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  className={`cand-card${isSelected ? " active" : ""}`}
                  onClick={() => onSelectCandidate(c.cand_mpn)}
                >
                  <div className="cand-card-top">
                    <div>
                      <span className="cand-name">{c.cand_mpn}</span>
                      <span className="cand-pkg mono">{c.cand_package}</span>
                    </div>
                    <span
                      style={{
                        fontSize: 11,
                        fontWeight: isSelected ? 650 : 500,
                        color: isSelected ? "var(--cobalt)" : "var(--ink-3)",
                      }}
                    >
                      {isSelected ? "● 当前查看" : "○ 备选"}
                    </span>
                  </div>

                  <div className="cand-card-bottom tabular">
                    <span className={`micro-badge ${badgeTone}`}>
                      <span className={`dot ${statusDotClass(c.status)}`} />
                      {statusLabel(c.status, c.mod_code)}
                    </span>
                    <span className="cand-metrics">
                      <span>
                        降本
                        <strong>
                          {c.price_saving_pct > 0
                            ? `-${c.price_saving_pct}%`
                            : `${c.price_saving_pct}%`}
                        </strong>
                      </span>
                      <span>
                        评分<strong>{Math.round(score)}</strong>
                      </span>
                    </span>
                  </div>
                </button>
              );
            })}
          </div>

          {/* 精密 ECO / 预审指令条 */}
          {cand.eco_patches.length > 0 ? (
            <div className={`eco-banner${cand.status === "RED" ? " red" : ""}`}>
              <div>
                <div className="eco-banner-title">
                  <span className={`dot ${statusDotClass(cand.status)}`} />
                  {cand.eco_patches[0].type} · {cand.eco_patches[0].target}
                </div>
                <div className="eco-banner-main tabular">{cand.eco_patches[0].action}</div>
              </div>
              <span className={`micro-badge ${cand.eco_patches[0].verified ? "green" : "amber"}`}>
                {cand.eco_patches[0].verified ? "最坏容差已闭环" : "需人工复核"}
              </span>
            </div>
          ) : (
            <div
              className={`eco-banner ${
                cand.status === "GREEN" ? "green" : cand.status === "RED" ? "red" : ""
              }`}
            >
              <div>
                <div className="eco-banner-title">
                  <span className={`dot ${statusDotClass(cand.status)}`} /> 工程预审结论
                </div>
                <div className="eco-banner-main" style={{ fontSize: 12.5, fontWeight: 550 }}>
                  {cand.engineering_advice}
                </div>
              </div>
              {cand.status === "RED" ? (
                <span className="micro-badge red">
                  <AlertIcon size={11} /> 严禁替换
                </span>
              ) : null}
            </div>
          )}

          {/* 无外框 Hairline CA-ZDSA 静态物理边界验算表 */}
          <div className="data-section-head">
            <h3>CA-ZDSA 静态物理边界验算</h3>
            <span className="tabular">
              {ecoCount > 0 ? `${ecoCount} 项 ECO · ` : ""}
              {passCount} / {cand.subcircuit_checks.length} 项直通
            </span>
          </div>

          <div className="clean-table-wrap">
            <table className="clean-table">
              <thead>
                <tr>
                  <th>验算维度</th>
                  <th>物理计算依据</th>
                  <th>判定</th>
                  <th style={{ textAlign: "right" }}>原文证据</th>
                </tr>
              </thead>
              <tbody>
                {cand.subcircuit_checks.map((chk) => {
                  const isFocused = activeRuleId === chk.rule_id;
                  return (
                    <tr
                      key={chk.rule_id}
                      className={isFocused ? "row-highlight" : undefined}
                      onClick={() => triggerCheckEvidence(chk)}
                      style={{ cursor: "pointer" }}
                    >
                      <td style={{ fontWeight: 600, whiteSpace: "nowrap" }}>{chk.dimension}</td>
                      <td>
                        <div className="tabular" style={{ color: "var(--ink-2)" }}>
                          {chk.result}
                        </div>
                        <div style={{ fontSize: 11, color: "var(--ink-3)", marginTop: 1 }}>
                          {chk.detail}
                        </div>
                      </td>
                      <td>
                        <span className={`status-pill ${chk.status}`}>
                          <span className={`dot ${statusDotClass(chk.status)}`} />
                          {chk.status === "GREEN"
                            ? "通过"
                            : chk.status === "RED"
                              ? "硬阻断"
                              : chk.status === "REVIEW_REQUIRED"
                                ? "待复核"
                                : "需关注"}
                        </span>
                      </td>
                      <td style={{ textAlign: "right" }}>
                        <button
                          type="button"
                          className={`locate-btn${isFocused ? " active" : ""}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            triggerCheckEvidence(chk);
                          }}
                        >
                          P.2 定位 <ArrowRightIcon size={11} />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* 无外框 Hairline Pin-to-Pin 引脚核查表 */}
          <div className="pin-section-divider">
            <div className="data-section-head" style={{ marginTop: 0 }}>
              <h3>Pin-to-Pin 引脚核查</h3>
              <span className="tabular">
                {matchedPinCount} / {cand.pin_comparisons.length} 全引脚对应
              </span>
            </div>

            <div className="clean-table-wrap">
              <table className="clean-table">
                <thead>
                  <tr>
                    <th>脚位</th>
                    <th>{cand.orig_mpn}</th>
                    <th>{cand.cand_mpn}</th>
                    <th>角色</th>
                    <th style={{ textAlign: "right" }}>结论</th>
                  </tr>
                </thead>
                <tbody>
                  {cand.pin_comparisons.map((pin) => (
                    <tr
                      key={pin.pin_number}
                      onClick={() =>
                        onLocateEvidence(`PIN_${pin.pin_number}`, {
                          pdf: cand.cand_pdf,
                          page: pin.cand_page || 3,
                          keyword: pin.cand_name,
                          title: `Pin ${pin.pin_number} 引脚定义对比`,
                          valueText: `${pin.orig_name} (${pin.orig_role}) → ${pin.cand_name} (${pin.cand_role})`,
                          snippet:
                            pin.status === "GREEN"
                              ? "引脚功能角色完全一致，满足同构核验。"
                              : "存在引脚角色差异，请结合原厂封装图逐脚复核。",
                          side: "cand",
                        })
                      }
                      style={{ cursor: "pointer" }}
                    >
                      <td className="tabular" style={{ fontWeight: 600 }}>
                        Pin {pin.pin_number}
                      </td>
                      <td className="mono">{pin.orig_name}</td>
                      <td className="mono">{pin.cand_name}</td>
                      <td style={{ color: "var(--ink-2)" }}>
                        {pin.orig_role === pin.cand_role
                          ? pin.orig_role
                          : `${pin.orig_role} → ${pin.cand_role}`}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        {pin.status === "GREEN" ? (
                          <span style={{ color: "var(--green)", fontWeight: 650, display: "inline-flex", alignItems: "center", gap: 4 }}>
                            <CheckIcon size={12} /> 匹配
                          </span>
                        ) : pin.status === "RED" ? (
                          <span style={{ color: "var(--red)", fontWeight: 650, display: "inline-flex", alignItems: "center", gap: 4 }}>
                            <XIcon size={12} /> 冲突
                          </span>
                        ) : (
                          <span style={{ color: "var(--amber)", fontWeight: 600 }}>需复核</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </section>
  );
});
