import { memo, useMemo, useState, useTransition } from "react";
import { buildDatasheetRenderUrl, verifyComponent } from "../api";
import type { ComponentRecord } from "../types";
import { ExternalLinkIcon, ShieldCheckIcon } from "./Icons";

interface ComponentLibraryTabProps {
  components: ComponentRecord[];
  onRefresh: () => void;
  onJumpToSingle: (mpn: string) => void;
}

export const ComponentLibraryTab = memo(function ComponentLibraryTab({
  components,
  onRefresh,
  onJumpToSingle,
}: ComponentLibraryTabProps) {
  const [categoryFilter, setCategoryFilter] = useState("ALL");
  const [originFilter, setOriginFilter] = useState("ALL");
  const [keyword, setKeyword] = useState("");
  const [engineerKey, setEngineerKey] = useState(() =>
    typeof window !== "undefined" ? window.localStorage.getItem("chipswap_engineer_key") || "" : ""
  );
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [, startTransition] = useTransition();

  const categories = useMemo(() => {
    const map = new Map<string, string>();
    for (const c of components) {
      if (!map.has(c.category)) {
        map.set(c.category, c.category_label || c.category);
      }
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [components]);

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    return components.filter((c) => {
      if (categoryFilter !== "ALL" && c.category !== categoryFilter) return false;
      if (originFilter !== "ALL" && c.origin_type !== originFilter) return false;
      if (q && !c.mpn.toLowerCase().includes(q) && !c.manufacturer.toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [components, categoryFilter, originFilter, keyword]);

  const handleVerify = async (comp: ComponentRecord) => {
    setStatusMsg(null);
    try {
      await verifyComponent(comp.id, engineerKey);
      setStatusMsg(`器件 ${comp.mpn} 已通过 VERIFIED 原文反查激活。`);
      onRefresh();
    } catch (err) {
      setStatusMsg(err instanceof Error ? err.message : "核验失败");
    }
  };

  return (
    <div className="panel-enter" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <input
          type="text"
          className="field-input"
          style={{ width: 180 }}
          placeholder="搜索型号或厂商..."
          value={keyword}
          onChange={(e) => {
            const v = e.target.value;
            startTransition(() => setKeyword(v));
          }}
        />
        <select
          className="field-select"
          style={{ width: 175 }}
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
        >
          <option value="ALL">全部分类</option>
          {categories.map(([catKey, catLabel]) => (
            <option key={catKey} value={catKey}>
              {catLabel}
            </option>
          ))}
        </select>
        <select
          className="field-select"
          style={{ width: 108 }}
          value={originFilter}
          onChange={(e) => setOriginFilter(e.target.value)}
        >
          <option value="ALL">全部来源</option>
          <option value="imported">原厂进口</option>
          <option value="domestic">国产替代</option>
        </select>
        <input
          type="password"
          className="field-input"
          style={{ width: 150 }}
          placeholder="工程师口令"
          title="核验激活未核验器件时使用"
          value={engineerKey}
          onChange={(e) => {
            const v = e.target.value;
            setEngineerKey(v);
            if (typeof window !== "undefined") {
              if (v.trim()) window.localStorage.setItem("chipswap_engineer_key", v.trim());
              else window.localStorage.removeItem("chipswap_engineer_key");
            }
          }}
        />
      </div>

      {statusMsg ? <div className="notice-strip">{statusMsg}</div> : null}

      <div className="glass-panel">
        <div className="clean-table-wrap">
          <table className="clean-table">
            <thead>
              <tr>
                <th>型号 (MPN)</th>
                <th>厂商</th>
                <th>类型</th>
                <th>品类</th>
                <th>封装</th>
                <th>参考单价</th>
                <th>核验状态</th>
                <th style={{ textAlign: "right" }}>操作</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((c) => (
                <tr key={c.id}>
                  <td className="mono" style={{ fontWeight: 650 }}>
                    {c.mpn}
                  </td>
                  <td style={{ color: "var(--text-secondary)" }}>{c.manufacturer}</td>
                  <td>
                    <span className={`micro-badge ${c.origin_type === "domestic" ? "blue" : ""}`}>
                      {c.origin_type === "domestic" ? "国产" : "原厂"}
                    </span>
                  </td>
                  <td>{c.category_label || c.category}</td>
                  <td className="mono">{c.package}</td>
                  <td className="tabular">¥{c.unit_price_cny.toFixed(2)}</td>
                  <td>
                    <span
                      className={`micro-badge ${
                        c.verification_status === "VERIFIED" ? "green" : "amber"
                      }`}
                    >
                      <ShieldCheckIcon size={11} /> {c.verification_status}
                    </span>
                  </td>
                  <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                    {c.origin_type === "imported" ? (
                      <button
                        type="button"
                        className="locate-btn"
                        onClick={() => onJumpToSingle(c.mpn)}
                      >
                        选型预审
                      </button>
                    ) : null}
                    {c.datasheet_file ? (
                      <a
                        className="locate-btn"
                        href={buildDatasheetRenderUrl(c.datasheet_file, 2, "")}
                        target="_blank"
                        rel="noreferrer"
                      >
                        手册 <ExternalLinkIcon size={11} />
                      </a>
                    ) : null}
                    {c.verification_status !== "VERIFIED" ? (
                      <button
                        type="button"
                        className="locate-btn"
                        onClick={() => handleVerify(c)}
                      >
                        激活核验
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
});
