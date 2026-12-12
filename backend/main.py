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
from backend.compatibility_engine import (
    audit_bom,
    evaluate_pair,
    get_missing_required_conditions,
    parse_bom_bytes,
    parse_quantity,
    parse_unit_float,
)
from backend.component_validator import validate_component_record
from backend.config import BASE_DIR, DATASHEET_DIR, settings
from backend.database import BomAudit, Component, SessionLocal, get_db, init_db
from backend.live_catalog import download_lcsc_datasheet_bytes, lookup_live_component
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
    evaluate_package_match,
    get_condition_schema_payload,
    normalize_enum_field,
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
    demo_ref_count = (
        db.query(Component)
        .filter(Component.verified_by == "seed-demo-reference")
        .count()
    )
    independent_verified_count = (
        db.query(Component)
        .filter(
            Component.verification_status == "VERIFIED",
            (Component.verified_by != "seed-demo-reference") | (Component.verified_by.is_(None)),
        )
        .count()
    )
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
        "demo_reference_components_count": demo_ref_count,
        "independent_verified_components_count": independent_verified_count,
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
    design_vin_min: Optional[float] = Query(None),
    vin_mode: Optional[str] = Query(None),
    vout_target: Optional[float] = Query(None),
    iload_a: Optional[float] = Query(None),
    rtop_kohm: Optional[float] = Query(None),
    rbot_kohm: Optional[float] = Query(None),
    inductor_uh: Optional[float] = Query(None),
    cout_type: Optional[str] = Query(None),
    en_net: Optional[str] = Query(None),
    mcu_io_v: Optional[float] = Query(None),
    tamb_c: Optional[float] = Query(None),
    db: Session = Depends(get_db),
):
    orig = db.query(Component).filter(func.lower(Component.mpn) == orig_mpn.strip().lower()).first()
    cand = db.query(Component).filter(func.lower(Component.mpn) == cand_mpn.strip().lower()).first()
    if not orig or not cand:
        raise HTTPException(status_code=404, detail="原厂或国产芯片型号未在 RDS 芯片库中找到")

    sub: dict[str, Any] = {}
    for k, v in (
        ("design_vin_max", design_vin_max),
        ("design_vin_min", design_vin_min),
        ("vin_mode", vin_mode),
        ("vout_target", vout_target),
        ("iload_a", iload_a),
        ("rtop_kohm", rtop_kohm),
        ("rbot_kohm", rbot_kohm),
        ("inductor_uh", inductor_uh),
        ("cout_type", cout_type),
        ("en_net", en_net),
        ("mcu_io_v", mcu_io_v),
        ("tamb_c", tamb_c),
    ):
        if v is not None:
            sub[k] = v

    res = dict(evaluate_pair(orig, cand, design_vin_max=design_vin_max, subcircuit=sub))
    # BE-02：与 BOM 流程共用同一必填工况门禁，缺少必填工况时保留参数差异但降级待复核且严禁自动采纳
    missing_req = get_missing_required_conditions(orig.category, sub)
    if missing_req:
        miss_msg = f"缺少必填工况字段: {', '.join(missing_req)}（禁止自动采纳，请补全后复审）"
        res["missing_required_fields"] = missing_req
        res["can_adopt_zero_mod"] = False
        res["can_adopt_max_saving"] = False
        if res.get("status") != "RED":
            res["status"] = "REVIEW_REQUIRED"
        issues = list(res.get("issues") or [])
        if miss_msg not in issues:
            issues.insert(0, miss_msg)
        res["issues"] = issues
        if res.get("status") == "REVIEW_REQUIRED":
            res["engineering_advice"] = "【待工程复核 · 禁止自动采纳】" + "；".join(issues) + "。"
    return res


class PackagePreferenceModel(BaseModel):
    policy: Literal["any", "strict_same", "compact_smd", "easy_solder", "custom"] = "strict_same"
    preferred_packages: list[str] = Field(default_factory=list, max_length=64)
    filter_mode: Literal["hard_filter", "soft_boost"] = "soft_boost"


class ConfirmedItemModel(BaseModel):
    item_uid: Optional[str] = Field(default="", max_length=128)
    designator: str = Field(default="U1", max_length=64)
    mpn: str = Field(..., min_length=1, max_length=128)
    lcsc_code: Optional[str] = Field(default="", max_length=32)
    package: Optional[str] = Field(default="", max_length=64)
    quantity: int = Field(default=1, ge=1, le=1_000_000)
    raw_quantity: Optional[str] = Field(default=None, max_length=64)
    input_errors: list[str] = Field(default_factory=list, max_length=32)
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


_REVALIDATED_ERROR_TOKENS = (
    "Quantity",
    "数量",
    "Design_Vin_Max",
    "最高输入电压",
    "Design_Vin_Min",
    "最低输入电压",
    "Vout_Target",
    "目标输出电压",
    "Iload_A",
    "负载电流",
    "Rtop_kohm",
    "Rbot_kohm",
    "反馈下分压电阻",
    "Inductor_uH",
    "Tamb_C",
    "MCU_IO_V",
    "vin_mode",
    "输入电压模式",
    "波动输入模式",
    "Cout_Type",
    "输出电容类型",
    "EN_Net",
    "使能连接网络",
)


def _normalize_confirmed_item(idx: int, item: ConfirmedItemModel) -> dict[str, Any]:
    sub = item.subcircuit or {}
    # BE-04：凡属于下方会按当前值完整重校验的字段，其历史导入错误由本次重校验结果权威替代；仅保留其他独立导入错误
    row_errors: list[str] = [
        str(e)
        for e in (item.input_errors or [])
        if str(e).strip() and not any(tok in str(e) for tok in _REVALIDATED_ERROR_TOKENS)
    ]

    # F05：复用与 BOM 粗筛完全一致的 parse_quantity 解析器，统一前导零(如 003->3)并校验与 quantity 一致性
    resolved_qty = int(item.quantity)
    if item.raw_quantity is not None and str(item.raw_quantity).strip() != "":
        rq = str(item.raw_quantity).strip()
        qty_errs: list[str] = []
        parsed_qty = parse_quantity(rq, qty_errs)
        if qty_errs:
            for qe in qty_errs:
                if qe not in row_errors:
                    row_errors.append(qe)
        elif parsed_qty != resolved_qty:
            row_errors.append(
                f"数量字段不一致：原始文本 Quantity='{rq}' 解析为 {parsed_qty}，但提交数量为 {resolved_qty}"
            )
        else:
            resolved_qty = parsed_qty

    def _pnum(key: str, kind: str, label: str) -> Optional[float]:
        val = sub.get(key)
        if val is None or val == "":
            return None
        return parse_unit_float(str(val), kind, label, row_errors)

    vin_max = _pnum("design_vin_max", "voltage", "Design_Vin_Max")
    vin_min = _pnum("design_vin_min", "voltage", "Design_Vin_Min")
    vout_target = _pnum("vout_target", "voltage", "Vout_Target")
    iload_a = _pnum("iload_a", "current", "Iload_A")
    rtop_kohm = _pnum("rtop_kohm", "resistance_kohm", "Rtop_kohm")
    rbot_kohm = _pnum("rbot_kohm", "resistance_kohm", "Rbot_kohm")

    # F03：显式拒绝非正数电压/电阻/负电流，禁止 0V 被静默折叠回退
    if vin_max is not None and vin_max <= 0:
        row_errors.append(f"最高输入电压 Design_Vin_Max({vin_max}V) 必须大于 0V")
    if vin_min is not None and vin_min <= 0:
        row_errors.append(f"最低输入电压 Design_Vin_Min({vin_min}V) 必须大于 0V")
    if vin_max is not None and vin_min is not None and vin_min > vin_max:
        row_errors.append(f"最低输入电压 Design_Vin_Min({vin_min}V) 不能大于最高输入电压 Design_Vin_Max({vin_max}V)")
    if vout_target is not None and vout_target <= 0:
        row_errors.append(f"目标输出电压 Vout_Target({vout_target}V) 必须大于 0V")
    if iload_a is not None and iload_a < 0:
        row_errors.append(f"负载电流 Iload_A({iload_a}A) 不能为负数")
    if rbot_kohm is not None and rbot_kohm <= 0:
        row_errors.append(f"反馈下分压电阻 Rbot_kohm({rbot_kohm}kΩ) 必须大于 0")

    raw_vin_mode = sub.get("vin_mode")
    vin_mode_norm, vin_mode_err = normalize_enum_field("vin_mode", raw_vin_mode)
    if vin_mode_err:
        row_errors.append(vin_mode_err)
        vin_mode = str(raw_vin_mode or "").strip().lower()
    else:
        vin_mode = vin_mode_norm or "fixed"
        if vin_mode == "range" and vin_min is None:
            row_errors.append("波动输入模式 (vin_mode=range) 必须填写最低输入电压 Design_Vin_Min，禁止以最高电压替代低压边界")

    # N01：归一化中英文枚举别名并拒绝未知枚举
    cout_norm, cout_err = normalize_enum_field("cout_type", sub.get("cout_type"))
    if cout_err:
        row_errors.append(cout_err)
    en_norm, en_err = normalize_enum_field("en_net", sub.get("en_net"))
    if en_err:
        row_errors.append(en_err)

    return {
        "row_number": idx + 1,
        "item_uid": (item.item_uid or f"{item.designator or f'U{idx + 1}'}-{item.mpn}-{idx}").strip(),
        "designator": (item.designator or f"U{idx + 1}").strip() or f"U{idx + 1}",
        "mpn": item.mpn.strip(),
        "lcsc_code": (item.lcsc_code or "").strip().upper(),
        "package": (item.package or "").strip(),
        "quantity": resolved_qty,
        "raw_quantity": item.raw_quantity,
        "comment": str(sub.get("comment") or "").strip(),
        "vin_mode": vin_mode,
        "design_vin_max": vin_max,
        "design_vin_min": vin_min,
        "vout_target": vout_target,
        "iload_a": iload_a,
        "tamb_c": _pnum("tamb_c", "temp", "Tamb_C"),
        "rtop_kohm": rtop_kohm,
        "rbot_kohm": rbot_kohm,
        "inductor_uh": _pnum("inductor_uh", "inductance_uh", "Inductor_uH"),
        "cout_type": cout_norm,
        "en_net": en_norm,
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
        item_errs = list(bi.get("input_errors") or [])
        has_qty_error = bool(bi.get("has_quantity_error")) or any("Quantity" in e or "数量" in e for e in item_errs)
        if not best:
            live_orig = entry.get("live_orig") or {}
            is_already_domestic = entry.get("best_status") == "GREEN" and live_orig.get("origin_type") == "domestic"
            orig_price_cell: object = (
                float(live_orig["unit_price_cny"])
                if isinstance(live_orig.get("unit_price_cny"), (int, float))
                else "-"
            )
            unmatched_qty_cell: Any = (
                f"{bi.get('raw_quantity') if bi.get('raw_quantity') not in (None, '') else bi.get('quantity', '')} (无效，未计入汇总)"
                if has_qty_error
                else int(bi["quantity"])
            )
            _write_excel_row(
                ws,
                [
                    bi["designator"],
                    bi["mpn"],
                    bi["package"] or live_orig.get("package", ""),
                    unmatched_qty_cell,
                    orig_price_cell,
                    "沿用原件(本身国产)" if is_already_domestic else "未匹配/待复核",
                    "沿用原件" if is_already_domestic else "否",
                    "L0" if is_already_domestic else "-",
                    orig_price_cell if is_already_domestic else "-",
                    entry["best_status"],
                    "不参与计算" if has_qty_error else (0.0 if is_already_domestic else "-"),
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

        # BE-05：无效数量行已排除在成本汇总外，Excel 中严禁写入可被公式误引用的数值数量或降本率
        item_errs = list(bi.get("input_errors") or [])
        has_qty_error = bool(bi.get("has_quantity_error")) or any("Quantity" in e or "数量" in e for e in item_errs)
        if has_qty_error:
            raw_q_display = str(bi.get("raw_quantity") if bi.get("raw_quantity") not in (None, "") else bi.get("quantity", ""))
            qty_cell: Any = f"{raw_q_display} (无效，未计入汇总)"
            saving_cell: Any = "不参与计算"
        else:
            qty_cell = int(bi["quantity"])
            saving_cell = float(best["price_saving_pct"])

        _write_excel_row(
            ws,
            [
                bi["designator"],
                best["orig_mpn"],
                best["orig_package"],
                qty_cell,
                float(best["orig_price_cny"]),
                best["cand_mpn"],
                adopt_str,
                best.get("mod_code", "L0"),
                float(best["cand_price_cny"]),
                best["status"],
                saving_cell,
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


class DeepVerifyLiveRequest(BaseModel):
    orig_mpn: str = Field(..., min_length=1, max_length=128)
    orig_pdf_url: Optional[str] = Field(default="", max_length=1024)
    orig_price_cny: Optional[float] = Field(default=None, ge=0.0, le=100000.0)
    orig_package: Optional[str] = Field(default="", max_length=64)
    orig_category: Optional[str] = Field(default="", max_length=64)
    cand_mpn: str = Field(..., min_length=1, max_length=128)
    cand_pdf_url: Optional[str] = Field(default="", max_length=1024)
    cand_price_cny: Optional[float] = Field(default=None, ge=0.0, le=100000.0)
    cand_package: Optional[str] = Field(default="", max_length=64)
    cand_category: Optional[str] = Field(default="", max_length=64)
    subcircuit: dict[str, Any] = Field(default_factory=dict)
    package_preference: Optional[PackagePreferenceModel] = None
    audit_id: Optional[int] = Field(default=None, ge=1)
    item_uid: Optional[str] = Field(default="", max_length=128)
    auto_verify: bool = False


@app.post("/api/workflow/deep-verify-live")
async def deep_verify_live_pair(
    payload: DeepVerifyLiveRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """闭环升级：一键拉取库外原厂+国产官方 PDF，完成多模态解析入库并重跑 CA-ZDSA 确定性预审"""
    actor = ensure_session_actor(request, response)
    enforce_rate_limit(request, "deep_verify", settings.RATE_LIMIT_AUDIT_PER_MIN)

    async def _ensure_component_in_db(
        mpn: str,
        pdf_url: str,
        origin_type: str,
        price_cny: Optional[float],
        package_hint: str,
        category_hint: str,
    ) -> tuple[Component, str, Optional[dict[str, Any]]]:
        comp = db.query(Component).filter(func.lower(Component.mpn) == mpn.strip().lower()).first()
        if comp and comp.datasheet_file:
            return comp, "existing", None

        resolved_url = (pdf_url or "").strip()
        resolved_price = price_cny
        resolved_pkg = (package_hint or "").strip()
        resolved_cat = (category_hint or "").strip()
        if not resolved_url:
            live_info = await anyio.to_thread.run_sync(lookup_live_component, mpn, "", resolved_pkg)
            if live_info:
                resolved_url = str(live_info.get("pdf_url") or "").strip()
                if resolved_price is None and live_info.get("unit_price_cny") is not None:
                    resolved_price = float(live_info["unit_price_cny"])
                if not resolved_pkg:
                    resolved_pkg = str(live_info.get("package") or "").strip()
                if not resolved_cat:
                    resolved_cat = str(live_info.get("category") or "").strip()

        if not resolved_url:
            raise HTTPException(status_code=400, detail=f"未找到 {mpn} 的立创官方 Datasheet PDF 链接，请手动上传 PDF 入库")

        try:
            pdf_bytes, pdf_name = await anyio.to_thread.run_sync(download_lcsc_datasheet_bytes, resolved_url, mpn)
            ingest_res = await anyio.to_thread.run_sync(
                ingest_datasheet_pdf,
                db,
                pdf_bytes,
                pdf_name,
                mpn,
                origin_type,
                resolved_price,
                resolved_cat,
                resolved_pkg,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"{mpn} 官方 PDF 深度入库失败: {exc}") from exc

        comp = db.query(Component).filter(Component.id == ingest_res["component_id"]).first()
        if not comp:
            raise HTTPException(status_code=500, detail=f"{mpn} 入库后未能读取数据库记录")

        # 仅当持有合法工程师密钥、通过四道防错闸门且解析出引脚与参数时，允许一键核验激活
        if (
            actor.is_engineer
            and payload.auto_verify
            and comp.verification_status in ("EXTRACTED_UNVERIFIED", "PENDING_REVIEW")
            and not ingest_res.get("gate_errors")
            and ingest_res.get("extracted_specs_count", 0) > 0
            and ingest_res.get("extracted_pinouts_count", 0) > 0
        ):
            comp.verification_status = "VERIFIED"
            comp.verified_by = "engineer-deep-verify"
            db.commit()
            db.refresh(comp)
            ingest_res["verification_status"] = "VERIFIED"

        return comp, "ingested", ingest_res

    async with HEAVY_TASK_SEMAPHORE:
        orig_comp, orig_state, orig_ingest = await _ensure_component_in_db(
            payload.orig_mpn,
            payload.orig_pdf_url or "",
            "imported",
            payload.orig_price_cny,
            payload.orig_package or "",
            payload.orig_category or "",
        )
        cand_comp, cand_state, cand_ingest = await _ensure_component_in_db(
            payload.cand_mpn,
            payload.cand_pdf_url or "",
            "domestic",
            payload.cand_price_cny,
            payload.cand_package or "",
            payload.cand_category or "",
        )

        sub = dict(payload.subcircuit or {})
        design_vin = sub.get("design_vin_max")
        try:
            design_vin_f = float(design_vin) if design_vin is not None and design_vin != "" else None
        except (TypeError, ValueError):
            design_vin_f = None

        eval_res = dict(
            await anyio.to_thread.run_sync(
                evaluate_pair,
                orig_comp,
                cand_comp,
                design_vin_f,
                sub,
            )
        )

        missing_req = get_missing_required_conditions(orig_comp.category, sub)
        if missing_req:
            miss_msg = f"缺少必填工况字段: {', '.join(missing_req)}（禁止自动采纳，请补全后复审）"
            eval_res["missing_required_fields"] = missing_req
            eval_res["can_adopt_zero_mod"] = False
            eval_res["can_adopt_max_saving"] = False
            if eval_res.get("status") != "RED":
                eval_res["status"] = "REVIEW_REQUIRED"
            issues = list(eval_res.get("issues") or [])
            if miss_msg not in issues:
                issues.insert(0, miss_msg)
            eval_res["issues"] = issues
            if eval_res.get("status") == "REVIEW_REQUIRED":
                eval_res["engineering_advice"] = "【待工程复核 · 禁止自动采纳】" + "；".join(issues) + "。"

        if payload.package_preference is not None:
            eval_res["package_match"] = evaluate_package_match(
                orig_comp.package,
                cand_comp.package,
                payload.package_preference.model_dump(),
            )

        # P1-3：若传入 audit_id 且归属当前会话或工程师，同步回写 BomAudit.result_json，确保 Excel 导出与界面一致
        persisted_audit = False
        if payload.audit_id:
            audit_row = db.query(BomAudit).filter(BomAudit.id == payload.audit_id).first()
            if audit_row and (actor.is_engineer or (audit_row.owner_id and audit_row.owner_id == actor.actor_id)):
                try:
                    stored = json.loads(audit_row.result_json)
                    updated = False
                    for entry in stored.get("items") or []:
                        e_uid = entry.get("item_uid") or (entry.get("bom_item") or {}).get("item_uid") or ""
                        e_mpn = str((entry.get("bom_item") or {}).get("mpn") or "")
                        if (payload.item_uid and e_uid == payload.item_uid) or (
                            not payload.item_uid and e_mpn.lower() == payload.orig_mpn.strip().lower()
                        ):
                            cands = entry.get("all_candidates") or []
                            replaced = False
                            for i, c in enumerate(cands):
                                if str(c.get("cand_mpn") or "").lower() == payload.cand_mpn.strip().lower():
                                    cands[i] = eval_res
                                    replaced = True
                                    break
                            if not replaced:
                                cands.insert(0, eval_res)
                            entry["all_candidates"] = cands
                            if not entry.get("best_candidate") or str(entry["best_candidate"].get("cand_mpn") or "").lower() == payload.cand_mpn.strip().lower():
                                entry["best_candidate"] = eval_res
                                entry["best_status"] = eval_res["status"]
                            updated = True
                            break
                    if updated:
                        audit_row.result_json = json.dumps(stored, ensure_ascii=False)
                        db.commit()
                        persisted_audit = True
                except Exception:
                    pass

        return {
            "orig_status": orig_state,
            "cand_status": cand_state,
            "orig_ingest": orig_ingest,
            "cand_ingest": cand_ingest,
            "persisted_audit": persisted_audit,
            "evaluation": eval_res,
        }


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
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
