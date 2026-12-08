import { memo, useEffect, useState } from "react";
import { buildDatasheetRenderUrl } from "../api";
import type { CandidateEvaluation, PdfEvidenceFocus } from "../types";
import { DocumentIcon, ExternalLinkIcon } from "./Icons";

interface EvidencePanelProps {
  candidate: CandidateEvaluation | null;
  focus: PdfEvidenceFocus | null;
  onChangePage: (page: number) => void;
  onSwitchSide: (side: "cand" | "orig") => void;
  checkedBenchIds: Set<string>;
  onToggleBenchItem: (id: string) => void;
}

export const EvidencePanel = memo(function EvidencePanel({
  candidate,
  focus,
  onChangePage,
  onSwitchSide,
  checkedBenchIds,
  onToggleBenchItem,
}: EvidencePanelProps) {
  const [imgLoaded, setImgLoaded] = useState(false);

  const activePdf = focus?.pdf || candidate?.cand_pdf || "";
  const activePage = focus?.page || 2;
  const activeKeyword = focus?.keyword || "";
  const renderUrl = activePdf ? buildDatasheetRenderUrl(activePdf, activePage, activeKeyword) : "";

  useEffect(() => {
    setImgLoaded(false);
  }, [renderUrl]);

  const benchList = candidate?.bench_test_checklist ?? [];
  const scope = candidate?.verification_scope;
  const doneCount = benchList.filter((b) => checkedBenchIds.has(`${candidate?.cand_mpn}:${b.id}`)).length;
  const hasFbEco = candidate?.eco_patches.some((p) => p.target.includes("Rtop") || p.type.includes("反馈"));

  return (
    <aside className="glass-panel panel-enter evidence-col" aria-label="规格证据与待实测清单">
      <div className="panel-head">
        <h2 className="panel-title">
          <DocumentIcon size={15} /> 规格证据
        </h2>
        {candidate ? (
          <span className="micro-badge mono">{candidate.cand_mpn}</span>
        ) : null}
      </div>

      {focus ? (
        <div className="evidence-summary-box">
          <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 8 }}>
            <span className="mono" style={{ fontSize: 12, fontWeight: 600, color: "var(--ink-2)" }}>
              {focus.title}
            </span>
            <span className="evidence-summary-val mono" style={{ marginTop: 0 }}>
              {focus.valueText}
            </span>
          </div>
          {focus.snippet ? <div className="evidence-summary-snippet">{focus.snippet}</div> : null}
        </div>
      ) : null}

      {activePdf ? (
        <div className="pdf-frame">
          <div className="pdf-frame-bar">
            <div style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <span className="mono" style={{ fontWeight: 600 }}>
                {activePdf}
              </span>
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
              {[1, 2, 3].map((p) => (
                <button
                  key={p}
                  type="button"
                  className={`locate-btn tabular${activePage === p ? " active" : ""}`}
                  style={{ padding: "1px 5px", fontSize: 11 }}
                  onClick={() => onChangePage(p)}
                >
                  P.{p}
                </button>
              ))}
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
            {!imgLoaded ? <div className="skeleton-pulse" /> : null}
            <img
              src={renderUrl}
              alt={`${activePdf} 第 ${activePage} 页原文高亮`}
              style={{ opacity: imgLoaded ? 1 : 0, position: imgLoaded ? "static" : "absolute" }}
              onLoad={() => setImgLoaded(true)}
            />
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

      {/* 动态特性与仿真待实测清单（极简无小字，原因悬停展示） */}
      <div className="section-subhead">
        <span>动态特性与仿真待实测清单</span>
        <small className="tabular">
          {doneCount} / {benchList.length}
        </small>
      </div>

      {benchList.length > 0 && candidate ? (
        <div className="bench-list">
          {benchList.map((item) => {
            const key = `${candidate.cand_mpn}:${item.id}`;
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
                  checked={checked}
                  onChange={() => onToggleBenchItem(key)}
                />
                <span className="bench-title">{item.title}</span>
              </label>
            );
          })}
        </div>
      ) : null}
    </aside>
  );
});
