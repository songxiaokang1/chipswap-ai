import { memo, useEffect, useState } from "react";
import type {
  AuditEntry,
  CandidateEvaluation,
  ConfirmedAuditResponse,
  ModTolerance,
  PdfEvidenceFocus,
  SubcircuitCheck,
} from "../types";
import { AlertIcon, ArrowRightIcon, CheckIcon, ExternalLinkIcon, ShieldCheckIcon, XIcon } from "./Icons";

interface AuditResultPanelProps {
  auditSummary?: ConfirmedAuditResponse | null;
  hideGlobalSummary?: boolean;
  isStale?: boolean;
  isDemoSnapshot?: boolean;
  entry: AuditEntry | null;
  selectedCandidate: CandidateEvaluation | null;
  onSelectCandidate: (candMpn: string) => void;
  modTolerance: ModTolerance;
  activeRuleId: string | null;
  onLocateEvidence: (ruleId: string | null, focus: PdfEvidenceFocus) => void;
  onDeepVerifyLive?: (entry: AuditEntry, cand: CandidateEvaluation) => void;
  deepVerifyBusy?: boolean;
  loading: boolean;
}

function mapRuleToParamKeys(ruleId: string): string[] {
  switch (ruleId) {
    case "R_SOA_VIN":
      return ["vin_max", "vin_abs_max", "vin_min"];
    case "R_SOA_VIN_MIN":
    case "R_SOA_VIN_RANGE":
      return ["vin_min", "vin_max"];
    case "R_FIXED_VOUT_MATCH":
      return ["vout", "vref"];
    case "R_TOPO_DROPOUT":
      return ["dropout_v", "vin_min", "vout"];
    case "R_SOA_ILOAD":
      return ["iout_max"];
    case "R_FB_DIVIDER_WC":
      return ["vref", "vref_tol_pct", "vout"];
    case "R_EN_SOA":
    case "R_EN_LOGIC":
      return ["en_vmax", "en_active_high"];
    case "R_THERMAL_SOA":
      return ["r_theta_ja", "tj_max", "temp_max"];
    case "R_LDO_ESR":
      return ["cout_mlcc_ok", "vout"];
    case "R_BUCK_RIPPLE":
    case "R_INDUCTOR_RIPPLE":
      return ["fsw", "iout_max"];
    case "R_LOGIC_MARGIN":
      return ["vih_min", "voh_min", "vin_max"];
    case "R_PINOUT_COVERAGE":
    case "R_INPUT_VALID":
      return [];
    default:
      return [];
  }
}

function statusDotClass(status: string): string {
  if (status === "GREEN") return "dot-green";
  if (status === "RED") return "dot-red";
  return "dot-amber";
}

function statusLabel(status: string, modCode: string, samePkg = false): string {
  if (status === "GREEN") return "L0 · 零改直替";
  if (status === "RED") return "RED · 硬阻断";
  if (status === "REVIEW_REQUIRED") return "待人工复核";
  if (modCode.startsWith("L1")) return "L1 · 需改阻容";
  if (modCode.startsWith("L2")) return samePkg ? "L2 · 需工程复核" : "L2 · 需改封装";
  return `${modCode} · 需复核`;
}

export const AuditResultPanel = memo(function AuditResultPanel({
  auditSummary,
  hideGlobalSummary = false,
  isStale,
  isDemoSnapshot,
  entry,
  selectedCandidate,
  onSelectCandidate,
  modTolerance,
  activeRuleId,
  onLocateEvidence,
  onDeepVerifyLive,
  deepVerifyBusy = false,
  loading,
}: AuditResultPanelProps) {
  const entryKey = entry
    ? entry.item_uid || entry.bom_item.item_uid || `${entry.bom_item.designator}-${entry.bom_item.mpn}`
    : "";
  const [showBlocked, setShowBlocked] = useState(false);

  useEffect(() => {
    setShowBlocked(false);
  }, [entryKey]);

  if (loading && !entry) {
    return (
      <section className="glass-panel panel-enter" aria-label="候选与预审结论">
        <div className="panel-head">
          <h2 className="panel-title">
          候选与预审结论
          {isDemoSnapshot ? (
            <span className="micro-badge" style={{ marginLeft: 8, fontSize: 10.5, fontWeight: 500 }}>
              演示快照
            </span>
          ) : null}
        </h2>
        </div>
        <div className="skeleton-pulse" style={{ height: 420, borderRadius: 12 }} />
      </section>
    );
  }

  if (isStale) {
    return (
      <section className="glass-panel panel-enter" aria-label="候选与预审结论">
        <div className="panel-head">
          <h2 className="panel-title">
          候选与预审结论
          {isDemoSnapshot ? (
            <span className="micro-badge" style={{ marginLeft: 8, fontSize: 10.5, fontWeight: 500 }}>
              演示快照
            </span>
          ) : null}
        </h2>
          <span className="micro-badge amber">待重新预审</span>
        </div>
        <div className="empty-placeholder">
          当前工况、勾选器件或封装/改板策略已发生变更，上一轮结论已自动失效。请点击左下角「执行确定性物理预审」生成与当前输入一致的新结论。
        </div>
      </section>
    );
  }

  if (!entry) {
    return (
      <section className="glass-panel panel-enter" aria-label="候选与预审结论">
        <div className="panel-head">
          <h2 className="panel-title">
          候选与预审结论
          {isDemoSnapshot ? (
            <span className="micro-badge" style={{ marginLeft: 8, fontSize: 10.5, fontWeight: 500 }}>
              演示快照
            </span>
          ) : null}
        </h2>
        </div>
        <div className="empty-placeholder">
          {auditSummary
            ? "当前选中的位号未纳入本轮预审快照（未勾选或尚未提交），请勾选该位号后点击「执行确定性物理预审」。"
            : "在左侧确认待替芯片工况与封装偏好后，点击「执行确定性物理预审」查看 CA-ZDSA 验算结论。"}
        </div>
      </section>
    );
  }

  const candidates = entry.all_candidates || [];
  const usableCandidates = candidates.filter((c) => c.status !== "RED");
  const blockedCandidates = candidates.filter((c) => c.status === "RED");
  const visiblePrimaryCandidates = usableCandidates.length > 0 ? usableCandidates : blockedCandidates;
  const cand = selectedCandidate ?? entry.best_candidate ?? candidates[0] ?? null;

  const triggerCheckEvidence = (chk: SubcircuitCheck) => {
    if (!cand) return;
    const keys = mapRuleToParamKeys(chk.rule_id);
    let matchedParam = undefined;
    for (const k of keys) {
      const found = cand.param_comparisons.find((p) => p.param_key === k);
      if (found) {
        matchedParam = found;
        break;
      }
    }
    if (matchedParam) {
      onLocateEvidence(chk.rule_id, {
        pdf: matchedParam.cand.pdf || cand.cand_pdf,
        page: matchedParam.cand.page || 2,
        keyword: matchedParam.cand.keyword || matchedParam.cand.value,
        title: matchedParam.param_key,
        valueText: matchedParam.cand.value,
        snippet: matchedParam.cand.snippet || chk.detail,
        side: "cand",
        paramKey: matchedParam.param_key,
      });
    } else {
      onLocateEvidence(chk.rule_id, {
        pdf: cand.cand_pdf,
        page: 2,
        keyword: "",
        title: `${chk.dimension}（无直接对应参数高亮）`,
        valueText: chk.result,
        snippet: chk.detail,
        side: "cand",
      });
    }
  };

  return (
    <section className="surface-card delivery-main-card" aria-label="候选与预审结论">
      <div className="panel-head">
        <h2 className="panel-title">
          {entry.bom_item.designator} · {entry.bom_item.mpn} 候选与预审结论
          {isDemoSnapshot ? (
            <span className="micro-badge" style={{ marginLeft: 8, fontSize: 10.5, fontWeight: 500 }}>
              演示快照
            </span>
          ) : null}
        </h2>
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
              <ShieldCheckIcon size={11} />{" "}
              {cand.cand_verification_status === "PROVISIONAL_LIVE"
                ? "在线初筛 · 待核验"
                : cand.cand_verification_status}
            </span>
          ) : null}
        </div>
      </div>

      {!hideGlobalSummary && auditSummary && auditSummary.total_items > 1 ? (
        <div
          className="tabular"
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 8,
            padding: "6px 10px",
            marginBottom: 10,
            borderRadius: 10,
            background: "rgba(255,255,255,0.55)",
            border: "1px solid var(--line)",
            fontSize: 12,
            color: "var(--ink-2)",
          }}
        >
          <span>
            整板核心 IC <strong>{auditSummary.total_items}</strong> 颗 · 已匹配国产替代{" "}
            <strong style={{ color: "var(--cobalt)" }}>
              {auditSummary.items.filter((x) => Boolean(x.best_candidate)).length}
            </strong>{" "}
            颗 · 直替/已国产{" "}
            <strong style={{ color: "var(--green)" }}>{auditSummary.green_count}</strong> 颗
          </span>
          {auditSummary.cost_saving_pct > 0 ? (
            <span style={{ color: "var(--green)", fontWeight: 600 }}>
              已核价降本 {auditSummary.cost_saving_pct}%
            </span>
          ) : null}
        </div>
      ) : null}

      {!cand ? (
        <div className={`notice-strip ${entry.best_status === "GREEN" ? "" : "warn"}`}>
          <span>{entry.note || "当前条件下暂无匹配候选料，请调整封装偏好或放宽过滤条件。"}</span>
        </div>
      ) : (
        <>
          {usableCandidates.length === 0 && blockedCandidates.length > 0 ? (
            <div className="notice-strip warn" style={{ marginBottom: 10 }}>
              <span>
                当前工况下暂无可用国产替代（已核验并拦截 {blockedCandidates.length} 颗不兼容候选）。
                请重点检查本位号输入的供电电压等工况是否填写正确；下方仅展示被拦截记录供排错参考。
              </span>
            </div>
          ) : null}

          {/* 候选芯片磨砂玻璃对比卡片：有可用候选时仅默认展示可用方案，RED 硬阻断折叠收纳 */}
          <div className="cand-grid" role="tablist" aria-label="国产候选方案切换">
            {visiblePrimaryCandidates.map((c) => {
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
                    <span className="cand-name">{c.cand_mpn}</span>
                    <span className={`micro-badge ${badgeTone}`}>
                      <span className={`dot ${statusDotClass(c.status)}`} />
                      {statusLabel(
                        c.status,
                        c.mod_code,
                        (c.orig_package || "").trim().toUpperCase() === (c.cand_package || "").trim().toUpperCase(),
                      )}
                    </span>
                  </div>

                  <div className="cand-card-bottom tabular">
                    <span className="cand-metrics">
                      <span>
                        {c.price_saving_pct > 0 ? (
                          <>
                            降本 <strong style={{ color: "var(--green)" }}>{c.price_saving_pct}%</strong>
                          </>
                        ) : c.price_saving_pct < 0 ? (
                          <>
                            溢价 <strong style={{ color: "var(--amber)" }}>+{Math.abs(c.price_saving_pct)}%</strong>
                          </>
                        ) : (
                          <>
                            价格 <strong>持平</strong>
                          </>
                        )}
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

          {usableCandidates.length > 0 && blockedCandidates.length > 0 ? (
            <div style={{ marginTop: 8, marginBottom: 4 }}>
              <button
                type="button"
                className="locate-btn"
                onClick={() => setShowBlocked((v) => !v)}
                style={{ fontSize: 11.5 }}
              >
                {showBlocked
                  ? `收起已拦截的不兼容候选 (${blockedCandidates.length})`
                  : `已由 CA-ZDSA 自动过滤 ${blockedCandidates.length} 颗不可用/硬阻断候选（点击查看拦截依据）`}
              </button>
              {showBlocked ? (
                <div
                  className="cand-grid"
                  role="tablist"
                  aria-label="已拦截的不兼容候选审计记录"
                  style={{ marginTop: 8, opacity: 0.85 }}
                >
                  {blockedCandidates.map((c) => {
                    const isSelected = c.cand_mpn === cand.cand_mpn;
                    const score = modTolerance === "L0" ? c.scores.zero_mod : c.scores.max_saving;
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
                          <span className="cand-name">{c.cand_mpn}</span>
                          <span className="micro-badge red">
                            <span className="dot dot-red" />
                            RED · 硬阻断
                          </span>
                        </div>
                        <div className="cand-card-bottom tabular">
                          <span className="cand-metrics">
                            <span>
                              {c.price_saving_pct > 0 ? (
                                <>
                                  降本 <strong style={{ color: "var(--green)" }}>{c.price_saving_pct}%</strong>
                                </>
                              ) : c.price_saving_pct < 0 ? (
                                <>
                                  溢价 <strong style={{ color: "var(--amber)" }}>+{Math.abs(c.price_saving_pct)}%</strong>
                                </>
                              ) : (
                                <>
                                  价格 <strong>持平</strong>
                                </>
                              )}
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
              ) : null}
            </div>
          ) : null}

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
              ) : cand.cand_verification_status === "PROVISIONAL_LIVE" && onDeepVerifyLive ? (
                <button
                  type="button"
                  className="btn primary"
                  style={{ fontSize: 11.5, padding: "5px 10px", whiteSpace: "nowrap" }}
                  disabled={deepVerifyBusy}
                  onClick={() => onDeepVerifyLive(entry, cand)}
                >
                  {deepVerifyBusy ? "正在拉取并解析官方 PDF..." : "拉取官方 PDF 深度核验"}
                </button>
              ) : null}
            </div>
          )}

          {/* 无外框 Hairline CA-ZDSA 静态物理边界验算表 */}
          <div className="data-section-head">
            <h3>CA-ZDSA 静态物理边界验算</h3>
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
                      title={chk.detail}
                      style={{ cursor: "pointer" }}
                    >
                      <td style={{ fontWeight: 600, whiteSpace: "nowrap" }}>{chk.dimension}</td>
                      <td className="tabular" style={{ color: "var(--ink-2)" }}>
                        {chk.result}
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
                        {cand.cand_pdf ? (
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
                        ) : cand.cand_pdf_url ? (
                          <a
                            className="locate-btn"
                            href={cand.cand_pdf_url}
                            target="_blank"
                            rel="noreferrer"
                            onClick={(e) => e.stopPropagation()}
                          >
                            官方 PDF <ExternalLinkIcon size={11} />
                          </a>
                        ) : (
                          <span style={{ fontSize: 11, color: "var(--ink-3)" }}>在线初筛</span>
                        )}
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
                  {cand.pin_comparisons.length === 0 ? (
                    <tr>
                      <td colSpan={5} style={{ color: "var(--ink-3)", fontSize: 12, padding: "10px 4px" }}>
                        在线实时库候选尚未完成逐引脚 PDF 入库核对，请点击右侧「国产候选 PDF / 原厂官方 PDF」复核引脚顺序。
                      </td>
                    </tr>
                  ) : null}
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
                          pinNumber: pin.pin_number,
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
