import { memo, useState } from "react";
import { ingestDatasheet } from "../api";
import { UploadIcon } from "./Icons";

interface PdfIngestTabProps {
  onIngestSuccess: () => void;
}

export const PdfIngestTab = memo(function PdfIngestTab({ onIngestSuccess }: PdfIngestTabProps) {
  const [file, setFile] = useState<File | null>(null);
  const [hintMpn, setHintMpn] = useState("");
  const [originType, setOriginType] = useState("domestic");
  const [unitPrice, setUnitPrice] = useState("");
  const [engineerKey, setEngineerKey] = useState(() =>
    typeof window !== "undefined" ? window.localStorage.getItem("chipswap_engineer_key") || "" : ""
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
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

  return (
    <div className="panel-enter" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="page-subtitle">
        上传芯片原厂 Datasheet，经四道入库防错闸门与 PDF 原文页码双向反查后进入 RDS 芯片库
      </div>

      <form className="glass-panel form-stack" onSubmit={handleSubmit}>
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

          {error ? <div className="notice-strip error">{error}</div> : null}

          <button type="submit" className="btn btn-primary btn-full" disabled={busy}>
            {busy ? "解析与闸门校验中..." : "执行 PDF 解析与防错入库"}
          </button>
        </form>

        <section className="glass-panel">
          <div className="panel-head">
            <h2 className="panel-title">解析与入库防错闸门结果</h2>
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
              上传芯片手册后将展示提取的电气参数、引脚表、PDF 页码反查状态与入库核验等级。
            </div>
          )}
        </section>
    </div>
  );
});
