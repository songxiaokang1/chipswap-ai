from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func

from backend.config import DATASHEET_DIR
from backend.database import Component, SessionLocal, init_db
from backend.live_catalog import download_lcsc_datasheet_bytes, lookup_live_component
from backend.pdf_pipeline import ingest_datasheet_pdf

# 精选高校实验室与工业硬件最高频 6 大品类“进口原厂 ↔ 国产替代”真实多页 Datasheet 清单
# 注意：所有型号均避开 20 颗内置演示基线 MPN（防冲突），并刻意保留 OPA2171AIDR 在库外用于演示“在线初筛→一键深度核验”
REAL_CHIP_CATALOG: list[dict[str, str]] = [
    # --- 1. LDO 低压差稳压器 ---
    {"mpn": "LM1117IMPX-3.3/NOPB", "lcsc_code": "C23984", "origin_type": "imported", "category": "LDO", "package": "SOT-223"},
    {"mpn": "SGM2212-3.3XKC3G/TR", "lcsc_code": "C3294699", "origin_type": "domestic", "category": "LDO", "package": "SOT-223"},
    {"mpn": "ME6211C33M5G-N", "lcsc_code": "C82942", "origin_type": "domestic", "category": "LDO", "package": "SOT-23-5"},
    {"mpn": "SGM2019-3.3YN5G/TR", "lcsc_code": "C20496", "origin_type": "domestic", "category": "LDO", "package": "SOT-23-5"},
    {"mpn": "RT9193-33GB", "lcsc_code": "C15651", "origin_type": "imported", "category": "LDO", "package": "SOT-23-5"},
    {"mpn": "XC6206P332MR-G", "lcsc_code": "C5446", "origin_type": "imported", "category": "LDO", "package": "SOT-23-3"},
    {"mpn": "HT7333-A", "lcsc_code": "C21583", "origin_type": "domestic", "category": "LDO", "package": "SOT-89"},
    {"mpn": "BL9198-33BAPRN", "lcsc_code": "C150892", "origin_type": "domestic", "category": "LDO", "package": "SOT-23-5"},
    {"mpn": "TPS73633DBVR", "lcsc_code": "C129224", "origin_type": "imported", "category": "LDO", "package": "SOT-23-5"},

    # --- 2. DC-DC 降压 / 升压开关电源 ---
    {"mpn": "TPS54331DR", "lcsc_code": "C9865", "origin_type": "imported", "category": "DC-DC-Adj", "package": "SOIC-8"},
    {"mpn": "XL4015E1", "lcsc_code": "C51661", "origin_type": "domestic", "category": "DC-DC-Adj", "package": "TO-263-5"},
    {"mpn": "LM2596S-5.0/NOPB", "lcsc_code": "C29781", "origin_type": "imported", "category": "DC-DC-Fixed", "package": "TO-263-5"},
    {"mpn": "TPS54302DDCR", "lcsc_code": "C196557", "origin_type": "imported", "category": "DC-DC-Adj", "package": "SOT-23-6"},
    {"mpn": "SY8089AAAC", "lcsc_code": "C78989", "origin_type": "domestic", "category": "DC-DC-Adj", "package": "SOT-23-5"},
    {"mpn": "MT3608", "lcsc_code": "C84817", "origin_type": "domestic", "category": "DC-DC-Adj", "package": "SOT-23-6"},
    {"mpn": "SCT2450STER", "lcsc_code": "C2886066", "origin_type": "domestic", "category": "DC-DC-Adj", "package": "SOIC-8-EP"},
    {"mpn": "TMI3253T", "lcsc_code": "C2843781", "origin_type": "domestic", "category": "DC-DC-Adj", "package": "SOT-23-6"},
    {"mpn": "RY8411", "lcsc_code": "C2927481", "origin_type": "domestic", "category": "DC-DC-Adj", "package": "SOT-23-6"},

    # --- 3. 运放与比较器 (OpAmp) ---
    {"mpn": "OPA2333AIDR", "lcsc_code": "C111013", "origin_type": "imported", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "LM393DR", "lcsc_code": "C7953", "origin_type": "imported", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "TP1562-SR", "lcsc_code": "C2683047", "origin_type": "domestic", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "TP5552-SR", "lcsc_code": "C424808", "origin_type": "domestic", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "SGM8552XS/TR", "lcsc_code": "C85478", "origin_type": "domestic", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "LMC6482AIMX/NOPB", "lcsc_code": "C7974", "origin_type": "imported", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "GS8552-SR", "lcsc_code": "C2683049", "origin_type": "domestic", "category": "OpAmp", "package": "SOIC-8"},

    # --- 4. RS-485 / CAN 工业通信接口 ---
    {"mpn": "SP3485EN-L/TR", "lcsc_code": "C8963", "origin_type": "imported", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "SIT3485EESA", "lcsc_code": "C2683522", "origin_type": "domestic", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "MAX485ESA+T", "lcsc_code": "C19738", "origin_type": "imported", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "MAX3485ESA+T", "lcsc_code": "C8962", "origin_type": "imported", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "SN65HVD230DR", "lcsc_code": "C12084", "origin_type": "imported", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "SIT1040T/3", "lcsc_code": "C2683516", "origin_type": "domestic", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "TJA1050T/CM", "lcsc_code": "C20856", "origin_type": "imported", "category": "Interface", "package": "SOIC-8"},

    # --- 5. 常用外设 / 电池管理 / EEPROM ---
    {"mpn": "TP4056", "lcsc_code": "C16581", "origin_type": "domestic", "category": "LDO", "package": "SOIC-8-EP"},
    {"mpn": "NE555DR", "lcsc_code": "C7593", "origin_type": "imported", "category": "OpAmp", "package": "SOIC-8"},
    {"mpn": "AT24C02N-SSHM-T", "lcsc_code": "C6482", "origin_type": "imported", "category": "Interface", "package": "SOIC-8"},
    {"mpn": "BL24C02F-PARC", "lcsc_code": "C504365", "origin_type": "domestic", "category": "Interface", "package": "SOIC-8"},
]


def _download_with_retry(item: dict[str, str], retries: int = 2) -> dict[str, Any]:
    mpn = item["mpn"]
    last_err = ""
    for attempt in range(retries + 1):
        try:
            live = lookup_live_component(mpn, lcsc_code=item["lcsc_code"], package=item["package"])
            if not live or not live.get("pdf_url"):
                return {"item": item, "ok": False, "error": "no LCSC PDF URL"}
            pdf_bytes, pdf_name = download_lcsc_datasheet_bytes(live["pdf_url"], mpn)
            return {
                "item": item,
                "ok": True,
                "pdf_bytes": pdf_bytes,
                "pdf_name": pdf_name,
                "unit_price_cny": live.get("unit_price_cny"),
                "size_kb": round(len(pdf_bytes) / 1024.0, 1),
            }
        except Exception as exc:
            last_err = str(exc)
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    return {"item": item, "ok": False, "error": last_err}


def _ingest_one(dl: dict[str, Any]) -> dict[str, Any]:
    item = dl["item"]
    mpn = item["mpn"]
    db = SessionLocal()
    try:
        res = ingest_datasheet_pdf(
            db=db,
            pdf_bytes=dl["pdf_bytes"],
            original_filename=dl["pdf_name"],
            hint_mpn=mpn,
            origin_type_override=item["origin_type"],
            unit_price_override=dl.get("unit_price_cny"),
            category_hint=item["category"],
            package_hint=item["package"],
        )
        comp = db.query(Component).filter(Component.id == res["component_id"]).first()
        if (
            comp
            and comp.verification_status in ("EXTRACTED_UNVERIFIED", "PENDING_REVIEW")
            and not res.get("gate_errors")
            and res.get("extracted_specs_count", 0) >= 2
            and res.get("extracted_pinouts_count", 0) >= 3
        ):
            comp.verification_status = "VERIFIED"
            comp.verified_by = "real-datasheet-pipeline"
            db.commit()
            res["verification_status"] = "VERIFIED"
        return {
            "ok": True,
            "mpn": mpn,
            "origin": item["origin_type"],
            "pages": res["locator"]["total_pages"],
            "size_kb": dl["size_kb"],
            "tok_sav": res["locator"]["token_saving_pct"],
            "specs": res["extracted_specs_count"],
            "pins": res["extracted_pinouts_count"],
            "status": res["verification_status"],
            "extractor": res["extractor_mode"],
            "errors": res.get("gate_errors", []),
        }
    except Exception as exc:
        return {"ok": False, "mpn": mpn, "error": str(exc)}
    finally:
        db.close()


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        # 1. 筛选尚未真实入库的型号
        to_process: list[dict[str, str]] = []
        already_real = 0
        print("=" * 112, flush=True)
        print(f"{'MPN':<24} {'Origin':<9} {'Pages':>5} {'SizeKB':>7} {'TokSav':>7} {'Specs':>5} {'Pins':>4} {'Status':<16} {'Extractor'}", flush=True)
        print("-" * 112, flush=True)
        for item in REAL_CHIP_CATALOG:
            mpn = item["mpn"]
            existing = db.query(Component).filter(func.lower(Component.mpn) == mpn.lower()).first()
            if existing and existing.verification_status == "VERIFIED" and existing.verified_by != "seed-demo-reference":
                print(
                    f"{mpn:<24} {existing.origin_type:<9} {existing.datasheet_pages:>5} {'(kept)':>7} {'-':>7} "
                    f"{len(existing.specs):>5} {len(existing.pinouts):>4} {existing.verification_status:<16} already-real",
                    flush=True,
                )
                already_real += 1
            else:
                to_process.append(item)
    finally:
        db.close()

    if not to_process:
        print(f"全部 {already_real} 颗真实原厂手册均已入库！", flush=True)
        return

    # 2. 并发下载 PDF（4 线程，含 SSL 重试）
    downloaded: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_download_with_retry, item) for item in to_process]
        for f in as_completed(futs):
            dl = f.result()
            if dl["ok"]:
                downloaded.append(dl)
            else:
                print(f"{dl['item']['mpn']:<24} DOWNLOAD_FAIL: {dl['error']}", flush=True)

    # 3. 并发调用华为云 MaaS 解析 + 入库（3 线程避免触发 MaaS RPM 限流和 SQLite 写锁冲突）
    verified_new = 0
    incomplete_new = 0
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_ingest_one, dl) for dl in downloaded]
        for f in as_completed(futs):
            r = f.result()
            if not r["ok"]:
                print(f"{r['mpn']:<24} INGEST_ERROR: {r['error']}", flush=True)
                continue
            if r["status"] == "VERIFIED":
                verified_new += 1
            else:
                incomplete_new += 1
            print(
                f"{r['mpn']:<24} {r['origin']:<9} {r['pages']:>5} {r['size_kb']:>7.1f} "
                f"{r['tok_sav']:>6.1f}% {r['specs']:>5} {r['pins']:>4} {r['status']:<16} {r['extractor']}",
                flush=True,
            )

    # 4. 自动清理本次未能通过四道防错门禁的 INCOMPLETE 记录及其孤儿 PDF，保证知识库零脏数据
    db = SessionLocal()
    cleaned = 0
    try:
        for c in db.query(Component).filter(Component.verification_status != "VERIFIED").all():
            if c.datasheet_file:
                p = DATASHEET_DIR / Path(c.datasheet_file).name
                if p.exists():
                    p.unlink(missing_ok=True)
            db.delete(c)
            cleaned += 1
        db.commit()
        total_real = db.query(Component).filter(
            Component.verification_status == "VERIFIED",
            Component.verified_by != "seed-demo-reference",
        ).count()
        total_all = db.query(Component).filter(Component.verification_status == "VERIFIED").count()
    finally:
        db.close()

    print("=" * 112, flush=True)
    print(
        f"批量扩库完成: 原有真实核验 {already_real} 颗 + 新增 VERIFIED {verified_new} 颗 "
        f"(拦截未过门禁并清理 {cleaned} 颗) -> 当前库内真实原厂 VERIFIED 共 {total_real} 颗（含演示基线总计 {total_all} 颗）",
        flush=True,
    )


if __name__ == "__main__":
    main()
