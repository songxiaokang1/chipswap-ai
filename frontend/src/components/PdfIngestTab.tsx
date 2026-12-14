import { memo, useEffect, useState } from "react";
import { fetchComponentCategories, ingestDatasheet, upsertDomesticComponent } from "../api";
import type { CategoryCatalogItem } from "../types";
import { UploadIcon } from "./Icons";

interface PdfIngestTabProps {
  onIngestSuccess: () => void;
}

type IngestMode = "pdf" | "quick_domestic";

export const PdfIngestTab = memo(function PdfIngestTab({ onIngestSuccess }: PdfIngestTabProps) {
  const [mode, setMode] = useState<IngestMode>("pdf");
  const [categories, setCategories] = useState<CategoryCatalogItem[]>([]);

  // PDF 入库表单
  const [file, setFile] = useState<File | null>(null);
  const [hintMpn, setHintMpn] = useState("");
  const [originType, setOriginType] = useState("domestic");
  const [pdfCategory, setPdfCategory] = useState("");
  const [unitPrice, setUnitPrice] = useState("");

  // 快捷结构化录入国产器件表单
  const [domMpn, setDomMpn] = useState("");
  const [domManufacturer, setDomManufacturer] = useState("");
  const [domCategory, setDomCategory] = useState("LDO");
  const [domPackage, setDomPackage] = useState("SOT-223");
  const [domPrice, setDomPrice] = useState("0.50");
  const [domVinMax, setDomVinMax] = useState("15");
  const [domVinMin, setDomVinMin] = useState("4.5");
  const [domVout, setDomVout] = useState("3.3");
  const [domIoutMax, setDomIoutMax] = useState("1.0");
  const [domPinsText, setDomPinsText] = useState("1:GND:GND\n2:VOUT:VOUT\n3:VIN:VIN");
  const [domAutoVerify, setDomAutoVerify] = useState(true);

  const [engineerKey, setEngineerKey] = useState(() =>
    typeof window !== "undefined" ? window.localStorage.getItem("chipswap_engineer_key") || "" : ""
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    fetchComponentCategories()
      .then((list) => setCategories(list))
      .catch(() => undefined);
  }, []);

  const handleSaveEngineerKey = (v: string) => {
    setEngineerKey(v);
    if (typeof window !== "undefined") {
      if (v.trim()) window.localStorage.setItem("chipswap_engineer_key", v.trim());
      else window.localStorage.removeItem("chipswap_engineer_key");
    }
  };

  const handlePdfSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) {
      setError("请先选择 PDF 格式芯片手册文件");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await ingestDatasheet({
        file,
        hint_mpn: hintMpn,
        origin_type: originType,
        unit_price_cny: unitPrice,
        category: pdfCategory,
        engineerKey,
      });
      setResult(res);
      onIngestSuccess();
    } catch (err) {
      setError(err instanceof Error ? err.message : "PDF 解析入库失败");
    } finally {
      setBusy(false);
    }
  };

  const handleQuickDomesticSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!domMpn.trim() || !domManufacturer.trim() || !domPackage.trim()) {
      setError("请填写国产芯片型号、厂商与封装");
      return;
    }

    const specs: Array<{
      param_key: string;
      param_label?: string;
      rating_type?: "RECOMMENDED" | "ABS_MAX" | "TYPICAL";
      value_num?: number | null;
      value_text: string;
      unit?: string;
    }> = [];
    const pushNumSpec = (key: string, label: string, raw: string, unit: string) => {
      const trimmed = raw.trim();
      if (!trimmed) return;
      const num = Number(trimmed);
      if (!Number.isFinite(num)) return;
      specs.push({
        param_key: key,
        param_label: label,
        rating_type: "RECOMMENDED",
        value_num: num,
        value_text: `${trimmed}${unit}`,
        unit,
      });
    };
    pushNumSpec("vin_max", "最大输入电压 Vin_max", domVinMax, "V");
    pushNumSpec("vin_min", "最低启动电压 Vin_min", domVinMin, "V");
    pushNumSpec("vout", "输出电压 Vout", domVout, "V");
    pushNumSpec("iout_max", "最大输出电流 Iout_max", domIoutMax, "A");

    const pinouts: Array<{ pin_number: number; pin_name: string; canonical_role?: string }> = [];
    for (const line of domPinsText.split(/\r?\n/)) {
      const clean = line.trim();
      if (!clean) continue;
      const parts = clean.split(/[:：,\t]+/).map((s) => s.trim());
      const pnum = Number(parts[0]);
      const pname = parts[1] || "";
      const prole = parts[2] || pname;
      if (Number.isInteger(pnum) && pnum > 0 && pname) {
        pinouts.push({ pin_number: pnum, pin_name: pname, canonical_role: prole });
      }
    }

    setBusy(true);
    setError(null);
    try {
      const res = await upsertDomesticComponent(
        {
          mpn: domMpn.trim(),
          manufacturer: domManufacturer.trim(),
          category: domCategory,
          package: domPackage.trim(),
          unit_price_cny: Number(domPrice) || 0.5,
          specs,
          pinouts,
          auto_verify: domAutoVerify,
        },
        engineerKey
      );
      setResult(res);
      onIngestSuccess();
    } catch (err) {
      setError(err instanceof Error ? err.message : "新国产器件入库失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel-enter" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", gap: 8 }}>
        <button
          type="button"
          className={`btn ${mode === "pdf" ? "btn-primary" : ""}`}
          onClick={() => {
            setMode("pdf");
            setError(null);
          }}
        >
          PDF 手册解析入库
        </button>
        <button
          type="button"
          className={`btn ${mode === "quick_domestic" ? "btn-primary" : ""}`}
          onClick={() => {
            setMode("quick_domestic");
            setError(null);
          }}
        >
          快捷录入新国产器件
        </button>
      </div>

      {mode === "pdf" ? (
        <form className="glass-panel form-stack" onSubmit={handlePdfSubmit}>
          <div className="panel-head" style={{ marginBottom: 4 }}>
            <h2 className="panel-title">
              <UploadIcon size={15} /> 上传 Datasheet PDF
            </h2>
          </div>

          <div className="form-group">
            <label htmlFor="ingest-file">芯片手册文件 (.pdf)</label>
            <input
              id="ingest-file"
              type="file"
              accept=".pdf"
              className="field-input"
              style={{ paddingTop: 4 }}
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </div>

          <div className="form-group">
            <label htmlFor="ingest-mpn">提示型号 (可选)</label>
            <input
              id="ingest-mpn"
              type="text"
              className="field-input"
              placeholder="如 SY8113BADC"
              value={hintMpn}
              onChange={(e) => setHintMpn(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label htmlFor="ingest-category">规范分类 (可选，留空自动识别)</label>
            <select
              id="ingest-category"
              className="field-select"
              value={pdfCategory}
              onChange={(e) => setPdfCategory(e.target.value)}
            >
              <option value="">自动识别分类</option>
              {categories.map((cat) => (
                <option key={cat.key} value={cat.key}>
                  {cat.label} ({cat.key})
                </option>
              ))}
            </select>
          </div>

          <div className="form-group">
            <label htmlFor="ingest-origin">器件来源类型</label>
            <select
              id="ingest-origin"
              className="field-select"
              value={originType}
              onChange={(e) => setOriginType(e.target.value)}
            >
              <option value="domestic">国产替代料 (domestic)</option>
              <option value="imported">原厂进口料 (imported)</option>
            </select>
          </div>

          <div className="form-group">
            <label htmlFor="ingest-price">参考单价 (CNY，可选)</label>
            <input
              id="ingest-price"
              type="text"
              inputMode="decimal"
              className="field-input tabular"
              placeholder="如 0.85"
              value={unitPrice}
              onChange={(e) => setUnitPrice(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label htmlFor="ingest-key">工程师鉴权口令 (X-Engineer-Key)</label>
            <input
              id="ingest-key"
              type="password"
              className="field-input"
              value={engineerKey}
              onChange={(e) => handleSaveEngineerKey(e.target.value)}
            />
          </div>

          {error ? <div className="notice-strip error">{error}</div> : null}

          <button type="submit" className="btn btn-primary btn-full" disabled={busy}>
            {busy ? "解析与闸门校验中..." : "执行 PDF 解析与防错入库"}
          </button>
        </form>
      ) : (
        <form className="glass-panel form-stack" onSubmit={handleQuickDomesticSubmit}>
          <div className="panel-head" style={{ marginBottom: 4 }}>
            <h2 className="panel-title">结构化快捷入库新国产替代器件</h2>
          </div>

          <div className="form-group">
            <label htmlFor="dom-mpn">国产芯片型号 (MPN)</label>
            <input
              id="dom-mpn"
              type="text"
              className="field-input"
              placeholder="如 TP485E-SO1R / AMS1117-3.3-CN"
              value={domMpn}
              onChange={(e) => setDomMpn(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label htmlFor="dom-mfr">国产厂商</label>
            <input
              id="dom-mfr"
              type="text"
              className="field-input"
              placeholder="如 思瑞浦 3PEAK / 圣邦微 / 芯力特"
              value={domManufacturer}
              onChange={(e) => setDomManufacturer(e.target.value)}
            />
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
            <div className="form-group">
              <label htmlFor="dom-cat">规范分类</label>
              <select
                id="dom-cat"
                className="field-select"
                value={domCategory}
                onChange={(e) => setDomCategory(e.target.value)}
              >
                {(categories.length > 0
                  ? categories
                  : [
                      { key: "LDO", label: "线性稳压器 (LDO)" },
                      { key: "DC-DC-Adj", label: "降压 DC-DC (可调 Buck)" },
                      { key: "Interface", label: "RS-485 接口收发器" },
                      { key: "CAN", label: "CAN 总线收发器" },
                      { key: "OpAmp", label: "运算放大器 (OpAmp)" },
                    ]
                ).map((cat) => (
                  <option key={cat.key} value={cat.key}>
                    {cat.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="form-group">
              <label htmlFor="dom-pkg">封装</label>
              <input
                id="dom-pkg"
                type="text"
                className="field-input mono"
                placeholder="如 SOIC-8 / SOT-223"
                value={domPackage}
                onChange={(e) => setDomPackage(e.target.value)}
              />
            </div>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "repeat(5, 1fr)", gap: 6 }}>
            <div className="form-group">
              <label htmlFor="dom-price">单价(¥)</label>
              <input id="dom-price" type="text" className="field-input tabular" value={domPrice} onChange={(e) => setDomPrice(e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="dom-vinmax">Vin_max(V)</label>
              <input id="dom-vinmax" type="text" className="field-input tabular" value={domVinMax} onChange={(e) => setDomVinMax(e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="dom-vinmin">Vin_min(V)</label>
              <input id="dom-vinmin" type="text" className="field-input tabular" value={domVinMin} onChange={(e) => setDomVinMin(e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="dom-vout">Vout(V)</label>
              <input id="dom-vout" type="text" className="field-input tabular" value={domVout} onChange={(e) => setDomVout(e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="dom-iout">Iout(A)</label>
              <input id="dom-iout" type="text" className="field-input tabular" value={domIoutMax} onChange={(e) => setDomIoutMax(e.target.value)} />
            </div>
          </div>

          <div className="form-group">
            <label htmlFor="dom-pins">引脚定义（每行：脚号:脚名:规范角色，自动统一命名）</label>
            <textarea
              id="dom-pins"
              className="field-input mono"
              rows={4}
              style={{ height: "auto", padding: "6px 8px", fontSize: 12 }}
              value={domPinsText}
              onChange={(e) => setDomPinsText(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label htmlFor="dom-key">工程师鉴权口令 (X-Engineer-Key)</label>
            <input
              id="dom-key"
              type="password"
              className="field-input"
              value={engineerKey}
              onChange={(e) => handleSaveEngineerKey(e.target.value)}
            />
          </div>

          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, color: "var(--ink-2)" }}>
            <input
              type="checkbox"
              checked={domAutoVerify}
              onChange={(e) => setDomAutoVerify(e.target.checked)}
            />
            填写完整规格与引脚后立即激活为 VERIFIED（即时参与替代匹配）
          </label>

          {error ? <div className="notice-strip error">{error}</div> : null}

          <button type="submit" className="btn btn-primary btn-full" disabled={busy}>
            {busy ? "正在规范化入库..." : "一键入库新国产器件"}
          </button>
        </form>
      )}

      <section className="glass-panel">
        <div className="panel-head">
          <h2 className="panel-title">入库与规范化校验结果</h2>
        </div>
        {result ? (
          <pre
            className="mono"
            style={{
              margin: 0,
              padding: 12,
              borderRadius: 10,
              background: "rgba(248, 250, 252, 0.9)",
              border: "1px solid var(--hairline)",
              fontSize: 12,
              overflowX: "auto",
              maxHeight: 460,
            }}
          >
            {JSON.stringify(result, null, 2)}
          </pre>
        ) : (
          <div className="empty-placeholder">
            入库后将展示自动规范化的品类分类、统一后的引脚角色表与核验状态。
          </div>
        )}
      </section>
    </div>
  );
});
