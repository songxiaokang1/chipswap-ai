from __future__ import annotations

import asyncio
import io
import json
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional

import anyio
import openpyxl
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.ca_zdsa_engine import RULE_ENGINE_VERSION
from backend.cache import cache
from backend.compatibility_engine import audit_bom, evaluate_pair, parse_bom_bytes, parse_unit_float
from backend.component_validator import validate_component_record
from backend.config import BASE_DIR, DATASHEET_DIR, settings
from backend.database import BomAudit, Component, SessionLocal, get_db, init_db
from backend.live_catalog import download_lcsc_datasheet_bytes
from backend.pdf_pipeline import ingest_datasheet_pdf, render_page_with_highlight
from backend.security import (
    Actor,
    enforce_rate_limit,
    ensure_session_actor,
    get_current_actor,
    read_upload_limited,
    require_engineer,
    sanitize_excel_text,
)
from backend.seed_data import DEMO_BOM_CSV, seed_database
from backend.workflow_engine import (
    get_condition_schema_payload,
    prescreen_bom_items,
    prescreen_schematic_bytes,
    validate_magic_header,
)

FRONTEND_DIR = BASE_DIR / "frontend"
HEAVY_TASK_SEMAPHORE = asyncio.Semaphore(settings.MAX_HEAVY_CONCURRENCY)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.assert_production_safety()
    init_db()
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="基于华为云 MaaS + RDS + Redis 与 CA-ZDSA v2.1 可审计防错预审引擎的国产芯片替代平台（v2.2 安全加固版）",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=bool(settings.CORS_ORIGINS and "*" not in settings.CORS_ORIGINS),
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Engineer-Key"],
)


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    comp_count = db.query(Component).count()
    verified_count = db.query(Component).filter(Component.verification_status == "VERIFIED").count()
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "version": f"{settings.APP_VERSION} ({RULE_ENGINE_VERSION})",
        "database_mode": "huaweicloud-rds" if settings.is_rds else "local-sqlite",
        "cache": cache.stats(),
        "maas_enabled": settings.maas_enabled,
        "live_catalog_enabled": settings.LIVE_CATALOG_ENABLED,
        "components_count": comp_count,
        "verified_components_count": verified_count,
    }


@app.get("/api/components")
def list_components(
    category: Optional[str] = None,
    origin_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = db.query(Component)
    if category:
        q = q.filter(Component.category == category)
    if origin_type:
        q = q.filter(Component.origin_type == origin_type)
    comps = q.order_by(Component.category, Component.origin_type.desc(), Component.mpn).all()
    return [
        {
            "id": c.id,
            "mpn": c.mpn,
            "manufacturer": c.manufacturer,
            "origin_type": c.origin_type,
            "category": c.category,
            "package": c.package,
            "pin_count": c.pin_count,
            "unit_price_cny": c.unit_price_cny,
            "lifecycle": c.lifecycle,
            "verification_status": c.verification_status,
            "partial_pinout": c.partial_pinout,
            "integrity_notes": c.integrity_notes,
            "verified_by": c.verified_by,
            "description": c.description,
            "datasheet_file": c.datasheet_file,
            "datasheet_pages": c.datasheet_pages,
            "specs_count": len(c.specs),
            "pinouts_count": len(c.pinouts),
        }
        for c in comps
    ]


@app.post("/api/components/{comp_id}/verify")
def confirm_component_verified(
    comp_id: int,
    actor: Actor = Depends(require_engineer),
    db: Session = Depends(get_db),
):
    """工程师核验激活器件：强制工程师身份鉴权，且服务端严格要求校验器返回 VERIFIED（堵死原文缺失/失配绕过漏洞）"""
    comp = db.query(Component).filter(Component.id == comp_id).first()
    if not comp:
        raise HTTPException(status_code=404, detail="器件不存在")

    rec = {
        "mpn": comp.mpn,
        "package": comp.package,
        "category": comp.category,
        "pin_count": comp.pin_count,
        "specs": [
            {
                "param_key": s.param_key,
                "value_num": s.value_num,
                "value_text": s.value_text,
                "page_number": s.page_number,
                "evidence_snippet": s.evidence_snippet,
                "highlight_keyword": s.highlight_keyword,
            }
            for s in comp.specs
        ],
        "pinouts": [
            {
                "pin_number": p.pin_number,
                "pin_name": p.pin_name,
                "canonical_role": p.canonical_role,
                "page_number": p.page_number,
            }
            for p in comp.pinouts
        ],
    }
    pdf_path = DATASHEET_DIR / comp.datasheet_file if comp.datasheet_file else None
    gate = validate_component_record(rec, pdf_path=pdf_path, trusted_source=True)
    if gate["verification_status"] != "VERIFIED":
        raise HTTPException(
            status_code=400,
            detail={
                "message": "校验器未通过 VERIFIED 门槛（存在硬错误、缺失 PDF 或原文证据反查失配），拒绝激活",
                "verification_status": gate["verification_status"],
                "hard_errors": gate["hard_errors"],
                "warnings": gate["warnings"],
            },
        )

    comp.verification_status = "VERIFIED"
    comp.partial_pinout = gate["partial_pinout"]
    comp.integrity_notes = gate["integrity_notes"]
    comp.verified_by = actor.actor_id or "engineer_admin"
    comp.verified_at = datetime.utcnow()
    db.commit()
    return {
        "id": comp.id,
        "mpn": comp.mpn,
        "verification_status": comp.verification_status,
        "partial_pinout": comp.partial_pinout,
        "verified_by": comp.verified_by,
    }


@app.get("/api/compare")
def compare_two_components(
    orig_mpn: str = Query(...),
    cand_mpn: str = Query(...),
    design_vin_max: Optional[float] = Query(None),
    db: Session = Depends(get_db),
):
    orig = db.query(Component).filter(func.lower(Component.mpn) == orig_mpn.strip().lower()).first()
    cand = db.query(Component).filter(func.lower(Component.mpn) == cand_mpn.strip().lower()).first()
    if not orig or not cand:
        raise HTTPException(status_code=404, detail="原厂或国产芯片型号未在 RDS 芯片库中找到")
    return evaluate_pair(orig, cand, design_vin_max=design_vin_max)


class PackagePreferenceModel(BaseModel):
    policy: Literal["any", "strict_same", "compact_smd", "easy_solder", "custom"] = "strict_same"
    preferred_packages: list[str] = Field(default_factory=list, max_length=64)
    filter_mode: Literal["hard_filter", "soft_boost"] = "soft_boost"


class ConfirmedItemModel(BaseModel):
    designator: str = Field(default="U1", max_length=64)
    mpn: str = Field(..., min_length=1, max_length=128)
    lcsc_code: Optional[str] = Field(default="", max_length=32)
    package: Optional[str] = Field(default="", max_length=64)
    quantity: int = Field(default=1, ge=1, le=1_000_000)
    subcircuit: dict[str, Any] = Field(default_factory=dict)


class ConfirmedAuditRequest(BaseModel):
    items: list[ConfirmedItemModel] = Field(..., min_length=1, max_length=settings.MAX_BOM_ROWS)
    mod_tolerance: Literal["L0", "L1", "L2"] = "L0"
    package_preference: PackagePreferenceModel = Field(default_factory=PackagePreferenceModel)
    source_name: str = Field(default="confirmed_workflow", max_length=128)


def _build_optional_pkg_pref(
    package_policy: Optional[str],
    preferred_packages: Optional[str],
    package_filter_mode: Optional[str],
) -> Optional[dict[str, Any]]:
    if not package_policy and not preferred_packages and not package_filter_mode:
        return None
    pkg_list = [p.strip() for p in (preferred_packages or "").split(",") if p.strip()]
    return {
        "policy": package_policy or "strict_same",
        "preferred_packages": pkg_list,
        "filter_mode": package_filter_mode or "soft_boost",
    }


def _normalize_confirmed_item(idx: int, item: ConfirmedItemModel) -> dict[str, Any]:
    sub = item.subcircuit or {}
    row_errors: list[str] = []

    def _pnum(key: str, kind: str, label: str) -> Optional[float]:
        val = sub.get(key)
        if val is None or val == "":
            return None
        return parse_unit_float(str(val), kind, label, row_errors)

    return {
        "row_number": idx + 1,
        "designator": (item.designator or f"U{idx + 1}").strip() or f"U{idx + 1}",
        "mpn": item.mpn.strip(),
        "lcsc_code": (item.lcsc_code or "").strip().upper(),
        "package": (item.package or "").strip(),
        "quantity": int(item.quantity),
        "comment": str(sub.get("comment") or "").strip(),
        "design_vin_max": _pnum("design_vin_max", "voltage", "Design_Vin_Max"),
        "vout_target": _pnum("vout_target", "voltage", "Vout_Target"),
        "iload_a": _pnum("iload_a", "current", "Iload_A"),
        "tamb_c": _pnum("tamb_c", "temp", "Tamb_C"),
        "rtop_kohm": _pnum("rtop_kohm", "resistance_kohm", "Rtop_kohm"),
        "rbot_kohm": _pnum("rbot_kohm", "resistance_kohm", "Rbot_kohm"),
        "inductor_uh": _pnum("inductor_uh", "inductance_uh", "Inductor_uH"),
        "cout_type": str(sub.get("cout_type") or "").strip(),
        "en_net": str(sub.get("en_net") or "").strip(),
        "mcu_io_v": _pnum("mcu_io_v", "voltage", "MCU_IO_V"),
        "input_errors": row_errors,
    }


@app.get("/api/workflow/condition-schema")
def get_workflow_condition_schema(
    mpn: Optional[str] = Query(None, max_length=128, description="可选：原厂或国产器件型号"),
    category: Optional[str] = Query(None, max_length=64, description="可选：器件品类"),
    db: Session = Depends(get_db),
):
    return get_condition_schema_payload(db, mpn=mpn, category=category)


@app.post("/api/workflow/prescreen")
async def prescreen_workflow_input(
    request: Request,
    file: Optional[UploadFile] = File(None),
    demo: bool = Form(False),
    page: int = Form(1, ge=1, le=50),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request, "prescreen", settings.RATE_LIMIT_PRESCREEN_PER_MIN)
    if demo and file is None:
        async with HEAVY_TASK_SEMAPHORE:
            parsed = await anyio.to_thread.run_sync(
                parse_bom_bytes, DEMO_BOM_CSV.encode("utf-8"), "demo_industrial_controller_bom.csv"
            )
            return await anyio.to_thread.run_sync(prescreen_bom_items, db, parsed, "demo_bom")

    if file is None:
        raise HTTPException(status_code=400, detail="请上传 BOM/原理图文件，或设置 demo=true 加载演示样例")

    filename = file.filename or "upload.csv"
    ext = Path(filename).suffix.lower()
    bom_exts = {".csv", ".xlsx"}
    img_exts = {".png", ".jpg", ".jpeg", ".webp"}

    if ext in bom_exts:
        content = await read_upload_limited(file, settings.MAX_BOM_BYTES, "BOM 文件")
        async with HEAVY_TASK_SEMAPHORE:
            try:
                validate_magic_header(content, ext)
                parsed = await anyio.to_thread.run_sync(parse_bom_bytes, content, filename)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not parsed:
                raise HTTPException(status_code=400, detail="未能解析出有效 BOM 行，请确认包含 MPN / 型号 列")
            return await anyio.to_thread.run_sync(prescreen_bom_items, db, parsed, "bom_file")

    if ext in img_exts:
        content = await read_upload_limited(file, settings.MAX_IMAGE_BYTES, "原理图图片")
        async with HEAVY_TASK_SEMAPHORE:
            try:
                return await anyio.to_thread.run_sync(prescreen_schematic_bytes, db, content, filename, ext, page)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    if ext == ".pdf":
        content = await read_upload_limited(file, settings.MAX_PDF_BYTES, "原理图 PDF")
        async with HEAVY_TASK_SEMAPHORE:
            try:
                return await anyio.to_thread.run_sync(prescreen_schematic_bytes, db, content, filename, ext, page)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    raise HTTPException(
        status_code=400,
        detail="不支持的文件格式，仅支持 .csv/.xlsx BOM 或 .png/.jpg/.jpeg/.webp/.pdf 原理图",
    )


@app.post("/api/workflow/audit-confirmed")
async def audit_confirmed_workflow(
    payload: ConfirmedAuditRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request, "audit", settings.RATE_LIMIT_AUDIT_PER_MIN)
    actor = ensure_session_actor(request, response)
    normalized_items = [_normalize_confirmed_item(i, item) for i, item in enumerate(payload.items)]
    mode = "zero_mod" if payload.mod_tolerance == "L0" else "max_saving"
    pkg_pref = payload.package_preference.model_dump()
    async with HEAVY_TASK_SEMAPHORE:
        return await anyio.to_thread.run_sync(
            audit_bom,
            db,
            normalized_items,
            payload.source_name or "confirmed_workflow",
            mode,
            actor.actor_id,
            payload.mod_tolerance,
            pkg_pref,
        )


@app.post("/api/bom/demo")
async def run_demo_bom_audit(
    request: Request,
    response: Response,
    mode: str = Query("zero_mod", description="zero_mod 或 max_saving"),
    mod_tolerance: Optional[str] = Query(None, description="可选：L0 / L1 / L2"),
    package_policy: Optional[str] = Query(None, description="可选封装策略"),
    preferred_packages: Optional[str] = Query(None, description="可选逗号分隔封装列表"),
    package_filter_mode: Optional[str] = Query(None, description="hard_filter 或 soft_boost"),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request, "audit", settings.RATE_LIMIT_AUDIT_PER_MIN)
    actor = ensure_session_actor(request, response)
    pkg_pref = _build_optional_pkg_pref(package_policy, preferred_packages, package_filter_mode)
    async with HEAVY_TASK_SEMAPHORE:
        items = await anyio.to_thread.run_sync(parse_bom_bytes, DEMO_BOM_CSV.encode("utf-8"), "demo_industrial_controller_bom.csv")
        return await anyio.to_thread.run_sync(
            audit_bom,
            db,
            items,
            "demo_industrial_controller_bom.csv",
            mode,
            actor.actor_id,
            mod_tolerance,
            pkg_pref,
        )


@app.post("/api/bom/audit")
async def upload_and_audit_bom(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    mode: str = Form("zero_mod"),
    mod_tolerance: Optional[str] = Form(None),
    package_policy: Optional[str] = Form(None),
    preferred_packages: Optional[str] = Form(None),
    package_filter_mode: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(request, "audit", settings.RATE_LIMIT_AUDIT_PER_MIN)
    actor = ensure_session_actor(request, response)
    content = await read_upload_limited(file, settings.MAX_BOM_BYTES, "BOM 文件")
    pkg_pref = _build_optional_pkg_pref(package_policy, preferred_packages, package_filter_mode)
    async with HEAVY_TASK_SEMAPHORE:
        try:
            items = await anyio.to_thread.run_sync(parse_bom_bytes, content, file.filename or "bom.csv")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not items:
            raise HTTPException(status_code=400, detail="未能解析出有效 BOM 行，请确认包含 MPN / 型号 列")
        return await anyio.to_thread.run_sync(
            audit_bom,
            db,
            items,
            file.filename or "uploaded_bom.csv",
            mode,
            actor.actor_id,
            mod_tolerance,
            pkg_pref,
        )


def _write_excel_row(ws, values: list[object]) -> None:
    """安全写入 Excel 行：数值列保持数值类型可计算，所有外部文本经防公式注入处理并显式标为字符串类型"""
    row_idx = 1 if (ws.max_row == 1 and ws.cell(1, 1).value is None) else ws.max_row + 1
    for col_idx, val in enumerate(values, start=1):
        cell = ws.cell(row=row_idx, column=col_idx)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            cell.value = val
        else:
            cell.value = sanitize_excel_text(val)
            cell.data_type = "s"


@app.get("/api/audits")
def list_recent_audits(
    request: Request,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """查询当前会话（或工程师全量）的历史预审记录，严格执行对象级归属隔离"""
    actor = get_current_actor(request)
    if not actor.is_engineer and not actor.actor_id:
        return []
    q = db.query(BomAudit)
    if not actor.is_engineer:
        q = q.filter(BomAudit.owner_id == actor.actor_id)
    rows = q.order_by(BomAudit.id.desc()).limit(limit).all()
    return [
        {
            "audit_id": r.id,
            "filename": r.filename,
            "total_items": r.total_items,
            "green_count": r.green_count,
            "yellow_count": r.yellow_count,
            "red_count": r.red_count,
            "unmatched_count": r.unmatched_count,
            "cost_before_cny": r.cost_before_cny,
            "cost_after_cny": r.cost_after_cny,
            "cost_saving_pct": r.cost_saving_pct,
            "used_maas": r.used_maas,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@app.get("/api/bom/export/{audit_id}")
def export_bom_excel(
    audit_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    actor = get_current_actor(request)
    if not actor.is_engineer and not actor.actor_id:
        raise HTTPException(status_code=401, detail="请先在当前会话中发起审查或提供工程师凭证后再导出报告")

    row = db.query(BomAudit).filter(BomAudit.id == audit_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="审查记录不存在")

    # 对象级授权 (BOLA/IDOR 防护)：无归属历史报告仅工程师管理员可导出；普通会话仅可导出归属自己的报告
    if not actor.is_engineer and (not row.owner_id or row.owner_id != actor.actor_id):
        raise HTTPException(status_code=403, detail="无权导出他人或其他会话创建的 BOM 审查报告")

    data = json.loads(row.result_json)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CA-ZDSA_v2.2工程预审报告"
    pkg_pref_summary = data.get("package_preference") or {}
    pkg_policy_label = f"{pkg_pref_summary.get('policy', 'strict_same')} ({pkg_pref_summary.get('filter_mode', 'soft_boost')})"

    _write_excel_row(
        ws,
        [
            "位号",
            "原厂型号",
            "原厂封装",
            "数量",
            "原单价(元)",
            "首选国产候选",
            "自动采纳状态",
            "改板等级",
            "国产单价(元)",
            "预审安全等级",
            "单颗物料降本(%)",
            "已复验原理图 ECO 补丁 / 待复核事项",
            "工程预审结论",
            "封装偏好策略",
            "封装命中状态",
            "动态/仿真待实测要点",
        ],
    )

    ws_bench = wb.create_sheet(title="动态与仿真待实测清单")
    _write_excel_row(
        ws_bench,
        [
            "位号",
            "原厂型号",
            "国产候选型号",
            "预审安全等级",
            "自动采纳状态",
            "测试项编号",
            "测试类别",
            "优先级",
            "必测项目",
            "触发原因",
        ],
    )

    for entry in data.get("items", []):
        bi = entry["bom_item"]
        best = entry.get("best_candidate")
        if not best:
            live_orig = entry.get("live_orig") or {}
            is_already_domestic = entry.get("best_status") == "GREEN" and live_orig.get("origin_type") == "domestic"
            orig_price_cell: object = (
                float(live_orig["unit_price_cny"])
                if isinstance(live_orig.get("unit_price_cny"), (int, float))
                else "-"
            )
            _write_excel_row(
                ws,
                [
                    bi["designator"],
                    bi["mpn"],
                    bi["package"] or live_orig.get("package", ""),
                    int(bi["quantity"]),
                    orig_price_cell,
                    "沿用原件(本身国产)" if is_already_domestic else "未匹配/待复核",
                    "沿用原件" if is_already_domestic else "否",
                    "L0" if is_already_domestic else "-",
                    orig_price_cell if is_already_domestic else "-",
                    entry["best_status"],
                    0.0 if is_already_domestic else "-",
                    "无需替换" if is_already_domestic else "-",
                    entry.get("note", ""),
                    pkg_policy_label,
                    "原位沿用" if is_already_domestic else "未命中",
                    "-",
                ],
            )
            continue
        default_eco_desc = (
            "无（L0 零改动原位直替）"
            if best.get("status") == "GREEN"
            else ("红灯阻断，禁止替换" if best.get("status") == "RED" else "无 ECO 补丁（需人工复核手册引脚与热阻）")
        )
        eco_text = "；".join(
            f"[{'已复验' if p.get('verified') else '待复核'}|{p['type']}] {p['target']}: {p['action']}"
            for p in best.get("eco_patches", [])
        ) or default_eco_desc
        pm = best.get("package_match") or {}
        pkg_hit_text = (
            f"{'命中' if pm.get('matched') else '未命中'} | {pm.get('match_reason', '')}"
            if pm
            else "-"
        )
        bench_list = best.get("bench_test_checklist") or []
        bench_brief = "；".join(f"[{b.get('priority', 'MEDIUM')}] {b.get('title', '')}" for b in bench_list) or "-"
        adopt_str = "自动采纳" if entry.get("adopted") else "保留原件(需工程复核)"

        _write_excel_row(
            ws,
            [
                bi["designator"],
                best["orig_mpn"],
                best["orig_package"],
                int(bi["quantity"]),
                float(best["orig_price_cny"]),
                best["cand_mpn"],
                adopt_str,
                best.get("mod_code", "L0"),
                float(best["cand_price_cny"]),
                best["status"],
                float(best["price_saving_pct"]),
                eco_text,
                best["engineering_advice"],
                pkg_policy_label,
                pkg_hit_text,
                bench_brief,
            ],
        )

        for b_item in bench_list:
            _write_excel_row(
                ws_bench,
                [
                    bi["designator"],
                    best["orig_mpn"],
                    best["cand_mpn"],
                    best["status"],
                    adopt_str,
                    b_item.get("id", ""),
                    b_item.get("category", ""),
                    b_item.get("priority", ""),
                    b_item.get("title", ""),
                    b_item.get("reason", ""),
                ],
            )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="chipswap_v2_2_preaudit_{audit_id}.xlsx"'},
    )


@app.post("/api/datasheets/ingest")
async def upload_and_ingest_datasheet(
    file: UploadFile = File(...),
    hint_mpn: str = Form(""),
    origin_type: str = Form("domestic"),
    unit_price_cny: Optional[float] = Form(None),
    _actor: Actor = Depends(require_engineer),
    db: Session = Depends(get_db),
):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="请上传 PDF 格式的芯片 Datasheet 文件")
    pdf_bytes = await read_upload_limited(file, settings.MAX_PDF_BYTES, "PDF 手册")
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="上传的 PDF 文件为空")

    async with HEAVY_TASK_SEMAPHORE:
        try:
            return await anyio.to_thread.run_sync(
                ingest_datasheet_pdf,
                db,
                pdf_bytes,
                file.filename or "datasheet.pdf",
                hint_mpn,
                origin_type,
                unit_price_cny,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


class IngestFromUrlRequest(BaseModel):
    mpn: str = Field(..., min_length=1, max_length=128)
    pdf_url: str = Field(..., min_length=8, max_length=1024)
    origin_type: Literal["domestic", "imported"] = "domestic"
    unit_price_cny: Optional[float] = Field(default=None, ge=0.0, le=100000.0)


@app.post("/api/datasheets/ingest-from-url")
async def ingest_datasheet_from_lcsc_url(
    payload: IngestFromUrlRequest,
    _actor: Actor = Depends(require_engineer),
    db: Session = Depends(get_db),
):
    """一键从立创官方 CDN 拉取 Datasheet PDF 并执行关键页抽取与四道防错入库"""
    async with HEAVY_TASK_SEMAPHORE:
        try:
            pdf_bytes, pdf_name = await anyio.to_thread.run_sync(
                download_lcsc_datasheet_bytes, payload.pdf_url, payload.mpn
            )
            return await anyio.to_thread.run_sync(
                ingest_datasheet_pdf,
                db,
                pdf_bytes,
                pdf_name,
                payload.mpn,
                payload.origin_type,
                payload.unit_price_cny,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/datasheets/render")
async def render_datasheet_page(
    pdf: str = Query(..., description="PDF 文件名"),
    page: int = Query(1, ge=1, le=settings.MAX_PDF_PAGES, description="页码(1-based)"),
    keyword: str = Query("", max_length=128, description="需要高亮的参数关键词"),
):
    async with HEAVY_TASK_SEMAPHORE:
        try:
            png = await anyio.to_thread.run_sync(render_page_with_highlight, pdf, page, keyword)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"未找到手册文件: {pdf}")
    return Response(content=png, media_type="image/png")


# 仅对外提供构建产物目录 frontend/dist/assets，不再暴露整个 frontend 源码目录
FRONTEND_DIST_DIR = FRONTEND_DIR / "dist"
if (FRONTEND_DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=(FRONTEND_DIST_DIR / "assets").as_posix()), name="assets")


@app.get("/")
def serve_index():
    dist_index = FRONTEND_DIST_DIR / "index.html"
    if dist_index.exists():
        return FileResponse(dist_index.as_posix())
    return {"message": f"{settings.APP_NAME} API Running. Visit /docs"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host=settings.APP_HOST, port=settings.APP_PORT, reload=False)
