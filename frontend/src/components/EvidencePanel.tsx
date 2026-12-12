import { memo, useEffect, useState } from "react";
import { buildDatasheetRenderUrl } from "../api";
import type { CandidateEvaluation, PdfEvidenceFocus } from "../types";
import { ChevronDownIcon, DocumentIcon, ExternalLinkIcon } from "./Icons";

interface EvidencePanelProps {
  auditId?: number | null;
  itemUid?: string;
  isStale?: boolean;
  candidate: CandidateEvaluation | null;
  focus: PdfEvidenceFocus | null;
  onChangePage: (page: number) => void;
  onSwitchSide: (side: "cand" | "orig") => void;
  checkedBenchIds: Set<string>;
  onToggleBenchItem: (id: string) => void;
  onDeepVerifyLive?: () => void;
  deepVerifyBusy?: boolean;
}

export const EvidencePanel = memo(function EvidencePanel({
  auditId,
  itemUid,
  isStale,
  candidate,
  focus,
  onChangePage,
  onSwitchSide,
  checkedBenchIds,
  onToggleBenchItem,
  onDeepVerifyLive,
  deepVerifyBusy = false,
}: EvidencePanelProps) {
  const [imgLoaded, setImgLoaded] = useState(false);
  const [imgError, setImgError] = useState(false);
  const [retryToken, setRetryToken] = useState(0);
  const [benchExpanded, setBenchExpanded] = useState(false);

  const activeSide = focus?.side ?? "cand";
  const activePdf = focus?.pdf || candidate?.cand_pdf || "";
  const totalPages = Math.max(
    1,
    activeSide === "orig"
      ? (candidate?.orig_pdf_pages ?? 3)
      : (candidate?.cand_pdf_pages ?? 3)
  );
  const isDemoPdf =
    activeSide === "orig"
      ? Boolean(candidate?.orig_is_demo_pdf)
      : Boolean(candidate?.cand_is_demo_pdf);
  const activePage = Math.min(Math.max(1, focus?.page || 2), totalPages);
  const activeKeyword = focus?.keyword || "";
  const renderUrl = activePdf
    ? `${buildDatasheetRenderUrl(activePdf, activePage, activeKeyword)}${retryToken ? `&r=${retryToken}` : ""}`
    : "";

  useEffect(() => {
    setImgLoaded(false);
    setImgError(false);
  }, [renderUrl]);

  const benchScopeKey = `${auditId ?? 0}:${itemUid || "none"}:${candidate?.cand_mpn || ""}`;
  const benchList = candidate?.bench_test_checklist ?? [];
  const scope = candidate?.verification_scope;
  const doneCount = benchList.filter((b) => checkedBenchIds.has(`${benchScopeKey}:${b.id}`)).length;
  const hasFbEco = candidate?.eco_patches.some((p) => p.target.includes("Rtop") || p.type.includes("反馈"));

  if (isStale) {
    return (
      <aside className="glass-panel panel-enter evidence-col" aria-label="规格证据与待实测清单">
        <div className="panel-head">
          <h2 className="panel-title">
            <DocumentIcon size={15} /> 规格证据
          </h2>
        </div>
        <div className="empty-placeholder">
          工况、勾选项或封装策略已变更，重新执行预审后将刷新对应的规格书原文高亮与实测清单。
        </div>
      </aside>
    );
  }

  return (
    <aside className="glass-panel evidence-col" aria-label="规格证据与待实测清单">
      <div className="panel-head">
        <h2 className="panel-title">
          <DocumentIcon size={15} /> 规格证据
        </h2>
        {candidate ? (
          <span className="micro-badge mono">{candidate.cand_mpn}</span>
        ) : null}
      </div>

      {focus ? (
        <div
          key={`${focus.pdf}:${focus.page}:${focus.title}:${focus.side}`}
          className="evidence-summary-box evidence-focus-pulse"
        >
          <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 8 }}>
            <span className="mono" style={{ fontSize: 12, fontWeight: 600, color: "var(--ink-2)" }}>
              {focus.title}
            </span>
            <span className="evidence-summary-val mono" style={{ marginTop: 0 }}>
              {focus.valueText}
            </span>
          </div>
        </div>
      ) : null}

      {activePdf ? (
        <div className="pdf-frame">
          <div className="pdf-frame-bar">
            <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <span className="mono" style={{ fontWeight: 600 }}>
                {activePdf}
              </span>
              {isDemoPdf ? (
                <span
                  className="micro-badge"
                  style={{ fontSize: 10, padding: "0 5px" }}
                  title="系统内置预置演示参考 PDF（生产核验请上传独立原厂 Datasheet）"
                >
                  演示参考
                </span>
              ) : null}
              {candidate ? (
                <button
                  type="button"
                  className="locate-btn"
                  style={{ padding: "1px 6px", fontSize: 11 }}
                  onClick={() => onSwitchSide(focus?.side === "orig" ? "cand" : "orig")}
                >
                  切至{focus?.side === "orig" ? "国产" : "原厂"}
                </button>
              ) : null}
            </div>
            <div style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              {totalPages <= 5 ? (
                Array.from({ length: totalPages }, (_, i) => i + 1).map((p) => (
                  <button
                    key={p}
                    type="button"
                    className={`locate-btn tabular${activePage === p ? " active" : ""}`}
                    style={{ padding: "1px 5px", fontSize: 11 }}
                    onClick={() => onChangePage(p)}
                  >
                    P.{p}
                  </button>
                ))
              ) : (
                <>
                  <button
                    type="button"
                    className="locate-btn"
                    style={{ padding: "1px 5px", fontSize: 11 }}
                    disabled={activePage <= 1}
                    onClick={() => onChangePage(activePage - 1)}
                  >
                    上页
                  </button>
                  <span className="tabular" style={{ fontSize: 11, color: "var(--ink-2)" }}>
                    {activePage}/{totalPages}
                  </span>
                  <button
                    type="button"
                    className="locate-btn"
                    style={{ padding: "1px 5px", fontSize: 11 }}
                    disabled={activePage >= totalPages}
                    onClick={() => onChangePage(activePage + 1)}
                  >
                    下页
                  </button>
                </>
              )}
              <a
                className="locate-btn"
                style={{ padding: "1px 5px", fontSize: 11 }}
                href={renderUrl}
                target="_blank"
                rel="noreferrer"
              >
                展开 <ExternalLinkIcon size={11} />
              </a>
            </div>
          </div>
          <div className="pdf-img-stage">
            {!imgLoaded && !imgError ? <div className="skeleton-pulse" /> : null}
            {imgError ? (
              <div style={{ padding: 16, textAlign: "center", fontSize: 12, color: "var(--ink-2)" }}>
                <div>PDF 页面渲染失败（第 {activePage}/{totalPages} 页）</div>
                <div style={{ marginTop: 8, display: "inline-flex", gap: 8 }}>
                  <button
                    type="button"
                    className="btn"
                    style={{ fontSize: 11.5, padding: "3px 8px" }}
                    onClick={() => setRetryToken((t) => t + 1)}
                  >
                    重试加载
                  </button>
                  <a className="locate-btn" href={renderUrl} target="_blank" rel="noreferrer">
                    直接打开
                  </a>
                </div>
              </div>
            ) : (
              <img
                src={renderUrl}
                alt={`${activePdf} 第 ${activePage} 页原文高亮`}
                style={{ opacity: imgLoaded ? 1 : 0, position: imgLoaded ? "static" : "absolute" }}
                onLoad={() => setImgLoaded(true)}
                onError={() => {
                  setImgLoaded(true);
                  setImgError(true);
                }}
              />
            )}
          </div>
        </div>
      ) : candidate && (candidate.cand_pdf_url || candidate.orig_pdf_url || candidate.cand_lcsc_url) ? (
        <div className="topology-card" style={{ marginBottom: 10 }}>
          <div className="section-subhead" style={{ marginTop: 0, marginBottom: 6 }}>
            <span>立创实时库官方 Datasheet</span>
            {candidate.cand_lcsc_code ? (
              <small className="mono">{candidate.cand_lcsc_code}</small>
            ) : null}
          </div>
          <div style={{ fontSize: 12, color: "var(--ink-2)", marginBottom: 8, lineHeight: 1.5 }}>
            实时库存：
            <strong className="tabular">
              {typeof candidate.cand_stock === "number" ? candidate.cand_stock.toLocaleString() : "-"}
            </strong>
            {" · "}参考价：
            <strong className="tabular">¥{candidate.cand_price_cny.toFixed(3)}</strong>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {candidate.cand_verification_status === "PROVISIONAL_LIVE" && onDeepVerifyLive ? (
              <button
                type="button"
                className="btn primary"
                style={{ fontSize: 11.5, padding: "4px 10px" }}
                disabled={deepVerifyBusy}
                onClick={onDeepVerifyLive}
              >
                {deepVerifyBusy ? "正在解析官方 PDF..." : "一键拉取 PDF 深度核验并重算"}
              </button>
            ) : null}
            {candidate.cand_pdf_url ? (
              <a
                className="btn"
                style={{ fontSize: 11.5, padding: "4px 9px" }}
                href={candidate.cand_pdf_url}
                target="_blank"
                rel="noreferrer"
              >
                国产候选 PDF <ExternalLinkIcon size={11} />
              </a>
            ) : null}
            {candidate.orig_pdf_url ? (
              <a
                className="btn"
                style={{ fontSize: 11.5, padding: "4px 9px" }}
                href={candidate.orig_pdf_url}
                target="_blank"
                rel="noreferrer"
              >
                原厂官方 PDF <ExternalLinkIcon size={11} />
              </a>
            ) : null}
            {candidate.cand_lcsc_url ? (
              <a
                className="locate-btn"
                style={{ fontSize: 11.5, padding: "4px 8px" }}
                href={candidate.cand_lcsc_url}
                target="_blank"
                rel="noreferrer"
              >
                立创详情页 <ExternalLinkIcon size={11} />
              </a>
            ) : null}
          </div>
        </div>
      ) : null}

      {/* ECO 分压示意 / 静态边界标签 */}
      {hasFbEco && candidate ? (
        <div className="topology-card">
          <div
            className="mono"
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 6,
              fontSize: 11.5,
              padding: "4px 6px",
            }}
          >
            <span>VOUT</span>
            <span style={{ color: "#94a3b8" }}>──</span>
            <span className="micro-badge amber" style={{ borderRadius: 6 }}>
              Rtop ECO
            </span>
            <span style={{ color: "var(--cobalt)", fontWeight: 600 }}>FB</span>
            <span className="micro-badge" style={{ borderRadius: 6 }}>
              Rbot 保持
            </span>
            <span style={{ color: "#94a3b8" }}>──</span>
            <span>GND</span>
          </div>
        </div>
      ) : scope ? (
        <div className="topology-card">
          <div className="section-subhead" style={{ marginTop: 0, marginBottom: 6 }}>
            <span>已覆盖静态物理边界</span>
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
            {scope.covered.map((item) => (
              <span key={item} className="micro-badge" style={{ fontSize: 11 }}>
                {item}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {/* 动态特性与仿真待实测清单（默认折叠，按需展开） */}
      {benchList.length > 0 && candidate ? (
        <div className={`bench-fold-card${benchExpanded ? " is-open" : ""}`}>
          <button
            type="button"
            className="bench-fold-trigger"
            aria-expanded={benchExpanded}
            aria-controls={`bench-fold-body-${benchScopeKey}`}
            onClick={() => setBenchExpanded((v) => !v)}
          >
            <span className="bench-fold-title">动态特性与仿真待实测清单</span>
            <span className="bench-fold-meta tabular">
              <span className="micro-badge">
                {doneCount} / {benchList.length}
              </span>
              <ChevronDownIcon size={13} className="bench-fold-chevron" />
            </span>
          </button>

          <div
            id={`bench-fold-body-${benchScopeKey}`}
            className="bench-fold-collapse"
            aria-hidden={!benchExpanded}
          >
            <div className="bench-fold-inner">
              <div className="bench-list">
                {benchList.map((item) => {
                  const key = `${benchScopeKey}:${item.id}`;
                  const checked = checkedBenchIds.has(key);
                  return (
                    <label
                      key={item.id}
                      className={`bench-item${checked ? " checked" : ""}`}
                      title={item.reason}
                    >
                      <input
                        type="checkbox"
                        className="item-check"
                        tabIndex={benchExpanded ? 0 : -1}
                        checked={checked}
                        onChange={() => onToggleBenchItem(key)}
                      />
                      <span className="bench-title">{item.title}</span>
                    </label>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </aside>
  );
});
