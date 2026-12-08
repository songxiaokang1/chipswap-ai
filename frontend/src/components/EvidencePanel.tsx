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

      {/* Datasheet 原文高亮溯源 */}
      <div className="section-subhead" style={{ marginTop: 2 }}>
        <span>Datasheet 原文高亮溯源</span>
        <small className="tabular">Page {activePage} / 3</small>
      </div>

      {focus ? (
        <div className="evidence-summary-box">
          <div className="evidence-summary-kicker">正在查看 · {focus.title}</div>
          <div className="evidence-summary-val tabular">{focus.valueText}</div>
          {focus.snippet ? <div className="evidence-summary-snippet">{focus.snippet}</div> : null}
        </div>
      ) : (
        <div className="evidence-summary-box">
          <div className="evidence-summary-kicker">原文溯源就绪</div>
          <div className="evidence-summary-snippet">
            点击中栏任意物理验算行或引脚行，可实时高亮对应 Datasheet 页码。
          </div>
        </div>
      )}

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
      ) : null}

      {/* ECO 分压示意 / 静态边界说明 */}
      {hasFbEco && candidate ? (
        <div className="topology-card">
          <div className="section-subhead" style={{ marginTop: 0, marginBottom: 6 }}>
            <span>反馈分压 · ECO 部位</span>
            <small>E96 1% 最坏容差复验</small>
          </div>
          <div
            className="mono"
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 6,
              fontSize: 11.5,
              padding: "6px 8px",
              borderRadius: 8,
              background: "rgba(255,255,255,0.85)",
              border: "1px solid var(--hairline)",
            }}
          >
            <span>VOUT</span>
            <span style={{ color: "#94a3b8" }}>──</span>
            <span className="micro-badge amber" style={{ borderRadius: 6 }}>
              Rtop ECO
            </span>
            <span style={{ color: "var(--accent)", fontWeight: 600 }}>FB</span>
            <span className="micro-badge" style={{ borderRadius: 6 }}>
              Rbot 保持
            </span>
            <span style={{ color: "#94a3b8" }}>──</span>
            <span>GND</span>
          </div>
        </div>
      ) : scope ? (
        <div className="topology-card">
          <div className="section-subhead" style={{ marginTop: 0, marginBottom: 5 }}>
            <span>已覆盖静态物理边界</span>
            <small>{scope.covered.length} 维校验</small>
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

      {/* 动态特性与仿真待实测清单 */}
      <div className="section-subhead">
        <span>动态特性与仿真待实测清单</span>
        <small className="tabular">
          {doneCount} / {benchList.length} 完成
        </small>
      </div>

      {benchList.length > 0 && candidate ? (
        <div className="bench-list">
          {benchList.map((item) => {
            const key = `${candidate.cand_mpn}:${item.id}`;
            const checked = checkedBenchIds.has(key);
            return (
              <label key={item.id} className={`bench-item${checked ? " checked" : ""}`}>
                <input
                  type="checkbox"
                  className="item-check"
                  style={{ marginTop: 2 }}
                  checked={checked}
                  onChange={() => onToggleBenchItem(key)}
                />
                <div style={{ flex: 1 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                    <span className="bench-title">{item.title}</span>
                    <span className={`micro-badge ${item.priority === "HIGH" ? "amber" : ""}`} style={{ fontSize: 10, padding: "1px 6px" }}>
                      {item.priority}
                    </span>
                  </div>
                  <div className="bench-reason">{item.reason}</div>
                </div>
              </label>
            );
          })}
        </div>
      ) : (
        <div className="evidence-summary-snippet">完成预审后将按器件品类与热裕度自动生成针对性台架必测项。</div>
      )}

      <div className="scope-footnote">
        {scope?.label || "静态物理边界预审（不替代 SPICE 动态仿真与实板测试）"}
      </div>
    </aside>
  );
});
