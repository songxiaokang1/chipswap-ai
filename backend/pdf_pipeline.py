from __future__ import annotations

import base64
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pymupdf as fitz  # PyMuPDF
from sqlalchemy.orm import Session

from backend.component_validator import validate_component_record
from backend.taxonomy import normalize_component_category, normalize_pin_role
from backend.config import DATASHEET_DIR, settings
from backend.database import Component, ComponentPinout, ComponentSpec

KEY_PAGE_RULES: list[tuple[str, int, str]] = [
    (r"absolute\s+maximum\s+ratings|极限参数|最大额定值", 5, "Absolute Maximum Ratings"),
    (r"recommended\s+operating\s+conditions|推荐工作条件|electrical\s+characteristics|电气特性", 4, "Electrical Characteristics"),
    (r"pin\s+configuration|pin\s+functions|pinout|引脚定义|管脚定义|pin\s+assignment", 4, "Pin Configuration"),
    (r"thermal\s+information|thermal\s+resistance|rθja|r_theta|结到环境热阻|热特性", 4, "Thermal Information"),
    (r"features|general\s+description|特性|概述", 2, "Features & Overview"),
    (r"package\s+outline|mechanical\s+data|封装尺寸", 2, "Package Outline"),
]


def locate_key_pages(pdf_path: Path, max_pages: int = 5) -> dict[str, Any]:
    doc = fitz.open(pdf_path.as_posix())
    total_pages = len(doc)
    scored: list[dict[str, Any]] = []

    for idx in range(total_pages):
        text = doc[idx].get_text("text") or ""
        score = 0
        matched_tags: list[str] = []
        for pattern, weight, tag in KEY_PAGE_RULES:
            if re.search(pattern, text, re.IGNORECASE):
                score += weight
                matched_tags.append(tag)
        if idx == 0 and score == 0:
            score = 1
            matched_tags.append("Cover Page")
        if score > 0:
            scored.append({"page": idx + 1, "score": score, "tags": matched_tags})

    doc.close()
    scored.sort(key=lambda x: (-x["score"], x["page"]))
    selected = sorted(scored[:max_pages], key=lambda x: x["page"])
    if not selected and total_pages > 0:
        selected = [{"page": 1, "score": 1, "tags": ["First Page"]}]

    return {
        "total_pages": total_pages,
        "selected_pages": selected,
        "token_saving_pct": round((1 - len(selected) / max(total_pages, 1)) * 100, 1),
    }


def _render_page_base64(doc: fitz.Document, page_number: int, zoom: float = 1.5) -> str:
    page = doc[page_number - 1]
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    return base64.b64encode(pix.tobytes("png")).decode("ascii")


def _build_extraction_schema_prompt(hint_mpn: str, package_hint: str = "", category_hint: str = "") -> str:
    hint_line = f"目标型号: {hint_mpn}"
    if package_hint:
        hint_line += f"，优先抽取封装: {package_hint}"
    if category_hint:
        hint_line += f"，参考品类: {category_hint}"
    return (
        "你是电子元器件 Datasheet 结构化抽取专家。请严格从以下原厂芯片手册关键页中提取真实参数与逐引脚定义，"
        "禁止编造任何手册中未出现的数字；必须严格区分推荐工作上限(RECOMMENDED)与绝对最大极限(ABS_MAX)，"
        "以及工作环温(temp_max)与极限结温(tj_max)；每条参数必须标注真实页码 page_number，且 evidence_snippet 必须是原文连续片段，"
        "highlight_keyword 必须是该页原文中精确存在的短数字/词组以便 PDF 高亮检索。"
        "注意：SOT-223/SOT-89/TO-252 仅列 1..3 主引脚（pin_count=3，散热片 TAB 不单独计为 Pin 4）；SOIC-8-EP/ESOP-8 仅列 1..8 主引脚（pin_count=8，底部散热焊盘 EP 不单独计为 Pin 9）。\n"
        f"{hint_line}\n"
        "请仅输出一个合法 JSON 对象（不要输出 Markdown 围栏之外的多余解释），格式如下：\n"
        '{"mpn":"型号","manufacturer":"厂商","origin_type":"imported或domestic","category":"LDO|DC-DC-Fixed|DC-DC-Adj|OpAmp|Interface|MCU|USB-UART",'
        '"package":"封装如SOT-223或SOIC-8","pin_count":8,"unit_price_cny":1.0,"description":"一句话中文简介",'
        '"specs":[{"param_key":"vin_min|vin_max|vin_abs_max|vout|vref|iout_max|dropout_v|temp_min|temp_max|tj_max|r_theta_ja|fsw|gbw|data_rate",'
        '"param_label":"中文名","rating_type":"RECOMMENDED|ABS_MAX|TYPICAL","value_num":15.0,"value_text":"15.0","unit":"V","test_condition":"条件","page_number":2,"evidence_snippet":"原文句子","highlight_keyword":"15"}],'
        '"pinouts":[{"pin_number":1,"pin_name":"GND","pin_function":"Ground","canonical_role":"GND|VIN|VOUT|FB|EN|SW|BOOT|BST|COMP|IN+|IN-|OUT|VCC|VDD|TXD|RXD|A|B|RO|DI|DE|RE|NC","page_number":3}]}'
    )


def _parse_json_from_llm(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        raise ValueError("MaaS returned empty content")
    # 优先剥离 markdown json 围栏
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    if fenced:
        return json.loads(fenced.group(1))
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        raise ValueError("MaaS response did not contain valid JSON")
    return json.loads(match.group(0))


def _extract_with_maas(
    pdf_path: Path,
    selected_pages: list[int],
    hint_mpn: str = "",
    package_hint: str = "",
    category_hint: str = "",
) -> tuple[dict[str, Any], str]:
    doc = fitz.open(pdf_path.as_posix())
    pages_text: list[tuple[int, str]] = []
    for pg in selected_pages[:5]:
        if 1 <= pg <= len(doc):
            pages_text.append((pg, (doc[pg - 1].get_text("text") or "").strip()))

    total_text_chars = sum(len(t) for _, t in pages_text)
    headers = {
        "Authorization": f"Bearer {settings.MAAS_API_KEY}",
        "Content-Type": "application/json",
    }
    schema_prompt = _build_extraction_schema_prompt(hint_mpn, package_hint, category_hint)

    # 策略 1：当 PDF 具备可提取文本层时，优先调用 MaaS 文本结构化抽取（速度快、兼容所有模型、原文高亮命中率高）
    if total_text_chars >= 300:
        try:
            text_blocks = [
                f"--- Page {pg} Text ---\n{txt[:2400]}"
                for pg, txt in pages_text[:4]
                if txt
            ]
            payload_text = {
                "model": settings.MAAS_MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": "你是电子元器件 Datasheet 结构化 JSON 抽取器。禁止长篇分析，直接精准提取并输出合法 JSON。",
                    },
                    {
                        "role": "user",
                        "content": schema_prompt + "\n\n" + "\n\n".join(text_blocks),
                    },
                ],
                "temperature": 0.1,
                "max_tokens": 8192,
            }
            resp = httpx.post(
                f"{settings.MAAS_BASE_URL}/chat/completions",
                headers=headers,
                json=payload_text,
                timeout=90.0,
            )
            resp.raise_for_status()
            msg = (resp.json().get("choices") or [{}])[0].get("message") or {}
            raw = str(msg.get("content") or "").strip()
            parsed = _parse_json_from_llm(raw)
            if parsed.get("specs") or parsed.get("pinouts"):
                doc.close()
                return parsed, f"huaweicloud-maas-text ({settings.MAAS_MODEL})"
        except Exception:
            pass

    # 策略 2：扫描件或文本层抽取为空时，调用 MaaS 多模态视觉抽取
    content_parts: list[dict[str, Any]] = [{"type": "text", "text": schema_prompt}]
    for pg, txt in pages_text[:3]:
        img_b64 = _render_page_base64(doc, pg, zoom=1.3)
        content_parts.append({"type": "text", "text": f"--- Page {pg} Text ---\n{txt[:1600]}"})
        content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}})
    doc.close()

    payload = {
        "model": settings.MAAS_VISION_MODEL,
        "messages": [{"role": "user", "content": content_parts}],
        "temperature": 0.1,
        "max_tokens": 8192,
    }
    resp = httpx.post(f"{settings.MAAS_BASE_URL}/chat/completions", headers=headers, json=payload, timeout=90.0)
    resp.raise_for_status()
    msg = (resp.json().get("choices") or [{}])[0].get("message") or {}
    raw = str(msg.get("content") or "").strip()
    return _parse_json_from_llm(raw), f"huaweicloud-maas-vision ({settings.MAAS_VISION_MODEL})"


def _normalize_value(num: float, unit: str, param_key: str = "") -> tuple[float, str]:
    u = unit.strip()
    ul = u.lower().replace("µ", "u").replace("μ", "u")
    if ul == "mv":
        return round(num / 1000.0, 4), "V"
    if ul == "ma":
        return round(num / 1000.0, 4), "A"
    if ul == "ua":
        return round(num / 1_000_000.0, 6), "A"
    if param_key == "fsw":
        if ul == "mhz":
            return round(num * 1000.0, 2), "kHz"
        if ul == "hz":
            return round(num / 1000.0, 4), "kHz"
    return num, u


def _normalize_extracted_specs(raw_specs: list[Any]) -> list[dict[str, Any]]:
    """统一归一化所有抽取渠道（含 MaaS 与离线规则）的电气参数单位，并按 (param_key, rating_type) 去重"""
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for sp in raw_specs or []:
        if not isinstance(sp, dict) or not sp.get("param_key"):
            continue
        key = str(sp["param_key"]).strip()
        rating = str(sp.get("rating_type") or "RECOMMENDED").strip().upper()
        dedup_key = (key, rating)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        item = dict(sp)
        unit = str(item.get("unit") or "").strip()
        raw_num = item.get("value_num")
        num_val: float | None = None
        if raw_num is not None and raw_num != "" and not isinstance(raw_num, bool):
            try:
                num_val = float(raw_num)
            except (TypeError, ValueError):
                m = re.search(r"[+-]?\d+(?:\.\d+)?", str(raw_num))
                num_val = float(m.group(0)) if m else None

        if num_val is not None and unit:
            norm_num, norm_unit = _normalize_value(num_val, unit, param_key=key)
            if norm_unit != unit:
                item["value_num"] = norm_num
                item["value_text"] = str(norm_num)
                item["unit"] = norm_unit
        normalized.append(item)
    return normalized


def _extract_offline_rule_based(pdf_path: Path, selected_pages: list[int], hint_mpn: str = "") -> dict[str, Any]:
    doc = fitz.open(pdf_path.as_posix())
    pages_text: dict[int, str] = {}
    for pg in selected_pages:
        if 1 <= pg <= len(doc):
            pages_text[pg] = doc[pg - 1].get_text("text") or ""
    full_text = "\n".join(pages_text.values())
    doc.close()

    stem_mpn = hint_mpn.strip() or pdf_path.stem.replace("_", "-")
    pkg_match = re.search(r"\b(SOT-223|SOT-23-[356]|SOIC-8-EP|SOIC-8|SOP-8|SOP-16|SSOP-28|TO-263-5|LQFP-48|QFN-\d+|DIP-\d+)\b", full_text, re.IGNORECASE)
    package = pkg_match.group(1).upper() if pkg_match else "SOIC-8"

    category = "LDO"
    if re.search(r"vref|vsense|vfb|adjustable\s+buck", full_text, re.IGNORECASE):
        category = "DC-DC-Adj"
    elif re.search(r"buck|switching|dc-dc|降压|2596", full_text, re.IGNORECASE):
        category = "DC-DC-Fixed"
    elif re.search(r"opamp|operational\s+amplifier|运放|358|gbw", full_text, re.IGNORECASE):
        category = "OpAmp"
    elif re.search(r"rs-485|rs485|transceiver|485", full_text, re.IGNORECASE):
        category = "Interface"
    elif re.search(r"cortex|mcu|microcontroller|flash|stm32|gd32", full_text, re.IGNORECASE):
        category = "MCU"
    elif re.search(r"usb|uart|ch340|ft232", full_text, re.IGNORECASE):
        category = "USB-UART"

    origin_type = "domestic" if re.search(r"domestic|china|圣邦微|芯龙|思瑞浦|兆易|沁恒|润石|贝岭|芯洲|拓尔微|国产", full_text, re.IGNORECASE) else "imported"

    specs: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def add_spec(key: str, label: str, num: float, unit: str, pg: int, snippet: str, kw: str, rating: str = "RECOMMENDED", cond: str = "Datasheet") -> None:
        if key in seen_keys:
            return
        norm_num, norm_unit = _normalize_value(num, unit)
        seen_keys.add(key)
        specs.append(
            {
                "param_key": key,
                "param_label": label,
                "rating_type": rating,
                "value_num": norm_num,
                "value_text": str(norm_num),
                "unit": norm_unit,
                "test_condition": cond,
                "page_number": pg,
                "evidence_snippet": snippet.strip()[:180],
                "highlight_keyword": kw,
            }
        )

    for pg, text in pages_text.items():
        for line in text.splitlines():
            clean = line.strip()
            if not clean:
                continue
            m_range = re.search(r"(?:input|supply|operating|vdd|vcc)[^\d\-]{0,30}(\d+(?:\.\d+)?)\s*(m?V)\s*(?:to|~|-)\s*(\d+(?:\.\d+)?)\s*(m?V)", clean, re.IGNORECASE)
            if m_range:
                add_spec("vin_min", "最小工作输入电压 Vin_min", float(m_range.group(1)), m_range.group(2), pg, clean, f"{m_range.group(1)}{m_range.group(2)}")
                add_spec("vin_max", "最大推荐输入电压 Vin_max", float(m_range.group(3)), m_range.group(4), pg, clean, f"{m_range.group(3)}{m_range.group(4)}")
            m_vmax = re.search(r"(?:absolute\s+maximum)\s+(?:input|supply)\s+voltage[^\d]{0,20}(\d+(?:\.\d+)?)\s*(V)", clean, re.IGNORECASE)
            if m_vmax:
                add_spec("vin_abs_max", "绝对最大耐压 Vin_abs_max", float(m_vmax.group(1)), m_vmax.group(2), pg, clean, f"{m_vmax.group(1)}{m_vmax.group(2)}", "ABS_MAX", "Absolute Max")
            m_vout = re.search(r"output\s+voltage[^\d]{0,25}(\d+(?:\.\d+)?)\s*(V)", clean, re.IGNORECASE)
            if m_vout:
                add_spec("vout", "输出电压 Vout", float(m_vout.group(1)), m_vout.group(2), pg, clean, f"{m_vout.group(1)}{m_vout.group(2)}")
            m_iout = re.search(r"(?:output|load)\s+current[^\d]{0,25}(\d+(?:\.\d+)?)\s*(m?A)", clean, re.IGNORECASE)
            if m_iout:
                add_spec("iout_max", "最大输出电流 Iout_max", float(m_iout.group(1)), m_iout.group(2), pg, clean, f"{m_iout.group(1)}{m_iout.group(2)}")
            m_temp = re.search(r"(-\d+)\s*°?C\s*(?:to|~)\s*\+?(\d+)\s*°?C", clean, re.IGNORECASE)
            if m_temp:
                add_spec("temp_min", "最低工作温度 Temp_min", float(m_temp.group(1)), "°C", pg, clean, f"{m_temp.group(1)}°C")
                add_spec("temp_max", "最高工作温度 Temp_max", float(m_temp.group(2)), "°C", pg, clean, f"{m_temp.group(2)}°C")

    pinouts: list[dict[str, Any]] = []
    seen_pins: set[int] = set()
    for pg, text in pages_text.items():
        for m_pin in re.finditer(r"^\s*(\d{1,2})\s+([A-Z0-9_/#+-]{2,12})\s+([A-Z0-9_]{2,10})\s+([A-Za-z0-9 ,/()+-]{3,60})$", text, re.MULTILINE):
            pnum = int(m_pin.group(1))
            if 1 <= pnum <= 64 and pnum not in seen_pins:
                seen_pins.add(pnum)
                pinouts.append(
                    {
                        "pin_number": pnum,
                        "pin_name": m_pin.group(2).strip(),
                        "canonical_role": m_pin.group(3).strip().upper(),
                        "pin_function": m_pin.group(4).strip(),
                        "page_number": pg,
                    }
                )

    return {
        "mpn": stem_mpn,
        "manufacturer": "Uploaded Datasheet",
        "origin_type": origin_type,
        "category": category,
        "package": package,
        "pin_count": len(pinouts) if pinouts else 8,
        "unit_price_cny": 1.0,
        "description": f"通过多模态 PDF 流水线自动解析入库的 {category} 器件（{package}）。",
        "specs": specs,
        "pinouts": pinouts,
    }


def ingest_datasheet_pdf(
    db: Session,
    pdf_bytes: bytes,
    original_filename: str,
    hint_mpn: str = "",
    origin_type_override: str = "",
    unit_price_override: float | None = None,
    category_hint: str = "",
    package_hint: str = "",
) -> dict[str, Any]:
    """端到端 PDF 入库流水线（v2.2 安全加固：唯一存储键防覆盖、页数上限校验、禁止覆盖已 VERIFIED 生效器件）"""
    t0 = time.perf_counter()
    if len(pdf_bytes) > settings.MAX_PDF_BYTES:
        raise ValueError(f"PDF 体积超过限制（最大 {round(settings.MAX_PDF_BYTES / (1024 * 1024), 1)} MB）")

    # 先验证是否为合法 PDF 且未超过页数上限，再落盘（防覆盖既有文件、解析失败不留脏文件）
    try:
        probe_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        page_count = len(probe_doc)
        probe_doc.close()
    except Exception as exc:
        raise ValueError(f"无法解析 PDF 文件，可能已损坏或格式非法: {exc}") from exc

    if page_count <= 0 or page_count > settings.MAX_PDF_PAGES:
        raise ValueError(f"PDF 页数 ({page_count}) 超出允许范围 (1..{settings.MAX_PDF_PAGES})")

    base_clean = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in Path(original_filename).name)
    if not base_clean.lower().endswith(".pdf"):
        base_clean += ".pdf"
    # 使用服务端唯一前缀防止同名覆盖原溯源证据文件
    unique_name = f"{uuid.uuid4().hex[:12]}_{base_clean}"
    pdf_path = DATASHEET_DIR / unique_name
    pdf_path.write_bytes(pdf_bytes)

    try:
        locator = locate_key_pages(pdf_path)
        selected_page_nums = [p["page"] for p in locator["selected_pages"]]

        extractor_mode = "offline-rule-parser"
        if settings.maas_enabled:
            try:
                parsed, extractor_mode = _extract_with_maas(
                    pdf_path,
                    selected_page_nums,
                    hint_mpn=hint_mpn,
                    package_hint=package_hint,
                    category_hint=category_hint,
                )
            except Exception:
                parsed = _extract_offline_rule_based(pdf_path, selected_page_nums, hint_mpn=hint_mpn)
                extractor_mode = "offline-rule-fallback"
        else:
            parsed = _extract_offline_rule_based(pdf_path, selected_page_nums, hint_mpn=hint_mpn)

        if origin_type_override in ("imported", "domestic"):
            parsed["origin_type"] = origin_type_override
        if unit_price_override is not None and unit_price_override >= 0:
            parsed["unit_price_cny"] = unit_price_override
        if category_hint and (not parsed.get("category") or parsed.get("category") == "General-IC"):
            parsed["category"] = category_hint
        if package_hint and not parsed.get("package"):
            parsed["package"] = package_hint

        mpn = (hint_mpn.strip() or parsed.get("mpn") or Path(base_clean).stem).upper()
        parsed["mpn"] = mpn
        parsed["specs"] = _normalize_extracted_specs(parsed.get("specs") or [])

        # 保护既有已核验生效器件：禁止通过普通导入覆盖已 VERIFIED 器件及其原厂证据
        existing_comp = db.query(Component).filter(Component.mpn == mpn).first()
        if existing_comp and existing_comp.verification_status == "VERIFIED":
            raise PermissionError(
                f"器件 {mpn} 已处于 VERIFIED 生效状态，禁止直接覆盖原厂规格与证据；如需录入新版本请使用带修订后缀的型号名。"
            )

        gate = validate_component_record(parsed, pdf_path=pdf_path, trusted_source=False)
        safe_name = unique_name
    except Exception:
        # 任何校验/冲突/解析失败，立即清理刚写入的临时 PDF，保证零脏文件且原证据完好
        if pdf_path.exists():
            pdf_path.unlink(missing_ok=True)
        raise

    def _safe_int(val: Any, default: int = 0) -> int:
        try:
            return int(float(val))
        except (TypeError, ValueError):
            return default

    def _safe_float(val: Any, default: float | None = None) -> float | None:
        if val is None or val == "" or isinstance(val, bool):
            return default
        try:
            return float(val)
        except (TypeError, ValueError):
            m = re.search(r"[+-]?\d+(?:\.\d+)?", str(val))
            return float(m.group(0)) if m else default

    norm_category = normalize_component_category(
        mpn=mpn,
        category_hint=str(parsed.get("category") or (existing_comp.category if existing_comp else "") or "General-IC"),
        description=str(parsed.get("description") or ""),
        pinouts=parsed.get("pinouts") or [],
    )
    comp = existing_comp
    if comp:
        comp.manufacturer = str(parsed.get("manufacturer") or comp.manufacturer or "Unknown")
        comp.origin_type = str(parsed.get("origin_type") or comp.origin_type or "domestic")
        comp.category = norm_category
        comp.package = str(parsed.get("package") or comp.package or "SOIC-8")
        comp.pin_count = _safe_int(parsed.get("pin_count"), comp.pin_count or 0)
        comp.unit_price_cny = _safe_float(parsed.get("unit_price_cny"), comp.unit_price_cny or 1.0) or 1.0
        comp.description = str(parsed.get("description") or comp.description or "")
        comp.datasheet_file = safe_name
        comp.datasheet_pages = locator["total_pages"]
        comp.verification_status = gate["verification_status"]
        comp.partial_pinout = gate["partial_pinout"]
        comp.integrity_notes = gate["integrity_notes"]
        db.query(ComponentSpec).filter(ComponentSpec.component_id == comp.id).delete(synchronize_session="fetch")
        db.query(ComponentPinout).filter(ComponentPinout.component_id == comp.id).delete(synchronize_session="fetch")
    else:
        comp = Component(
            mpn=mpn,
            manufacturer=str(parsed.get("manufacturer") or "Unknown"),
            origin_type=str(parsed.get("origin_type") or "domestic"),
            category=norm_category,
            package=str(parsed.get("package") or "SOIC-8"),
            pin_count=_safe_int(parsed.get("pin_count"), 0),
            unit_price_cny=_safe_float(parsed.get("unit_price_cny"), 1.0) or 1.0,
            lifecycle="Active",
            description=str(parsed.get("description") or ""),
            datasheet_file=safe_name,
            datasheet_pages=locator["total_pages"],
            verification_status=gate["verification_status"],
            partial_pinout=gate["partial_pinout"],
            integrity_notes=gate["integrity_notes"],
        )
        db.add(comp)
        db.flush()

    for sp in parsed.get("specs") or []:
        if not isinstance(sp, dict) or not sp.get("param_key"):
            continue
        db.add(
            ComponentSpec(
                component_id=comp.id,
                param_key=str(sp["param_key"]).strip(),
                param_label=str(sp.get("param_label") or sp["param_key"]).strip(),
                rating_type=str(sp.get("rating_type") or "RECOMMENDED").strip().upper(),
                value_num=_safe_float(sp.get("value_num"), None),
                value_text=str(sp.get("value_text", "")),
                unit=str(sp.get("unit", "")),
                test_condition=str(sp.get("test_condition", "")),
                page_number=max(1, _safe_int(sp.get("page_number"), 1)),
                evidence_snippet=str(sp.get("evidence_snippet", "")),
                highlight_keyword=str(sp.get("highlight_keyword", "")),
            )
        )

    for pin in parsed.get("pinouts") or []:
        if not isinstance(pin, dict):
            continue
        pnum = _safe_int(pin.get("pin_number"), 0)
        pname = str(pin.get("pin_name") or "").strip()
        if pnum <= 0 or not pname:
            continue
        db.add(
            ComponentPinout(
                component_id=comp.id,
                pin_number=pnum,
                pin_name=pname,
                pin_function=str(pin.get("pin_function", "")),
                canonical_role=normalize_pin_role(str(pin.get("canonical_role") or ""), pname),
                page_number=max(1, _safe_int(pin.get("page_number"), 1)),
            )
        )

    db.commit()
    db.expire_all()
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    return {
        "component_id": comp.id,
        "mpn": comp.mpn,
        "category": comp.category,
        "package": comp.package,
        "origin_type": comp.origin_type,
        "datasheet_file": safe_name,
        "verification_status": comp.verification_status,
        "partial_pinout": comp.partial_pinout,
        "integrity_notes": comp.integrity_notes,
        "gate_errors": gate["hard_errors"],
        "gate_warnings": gate["warnings"],
        "extractor_mode": extractor_mode,
        "elapsed_ms": elapsed_ms,
        "locator": locator,
        "extracted_specs_count": len(parsed.get("specs", [])),
        "extracted_pinouts_count": len(parsed.get("pinouts", [])),
        "specs": parsed.get("specs", []),
        "pinouts": parsed.get("pinouts", []),
    }


def render_page_with_highlight(pdf_filename: str, page_number: int, keyword: str = "") -> bytes:
    pdf_path = DATASHEET_DIR / Path(pdf_filename).name
    if not pdf_path.exists():
        raise FileNotFoundError(f"Datasheet not found: {pdf_filename}")

    doc = fitz.open(pdf_path.as_posix())
    try:
        total_pages = len(doc)
        if page_number < 1 or page_number > total_pages:
            raise ValueError(f"请求页码 {page_number} 超出范围（{pdf_path.name} 共 {total_pages} 页）")
        pg_idx = page_number - 1
        page = doc[pg_idx]

        if keyword.strip():
            # 支持单个词组或 "||" 分隔的多词组高亮，同时过滤页眉/页脚区域（避免误标日期、文档编号、页码）
            header_y = page.rect.height * 0.10
            footer_y = page.rect.height * 0.92
            raw_terms = [t.strip() for t in keyword.split("||") if t.strip()]
            matched_rects: list[fitz.Rect] = []
            for term in raw_terms:
                candidates = [term]
                no_space = term.replace(" ", "")
                if no_space != term:
                    candidates.append(no_space)
                term_rects: list[fitz.Rect] = []
                for kw in candidates:
                    rects = [
                        r for r in page.search_for(kw)
                        if r.y0 >= header_y and r.y1 <= footer_y
                    ]
                    if rects:
                        term_rects = rects
                        break
                matched_rects.extend(term_rects)

            for rect in matched_rects:
                # 贴合参数单元格/整行，避免向右无限制溢出表格外框
                pad_right = 8 if (rect.x1 - rect.x0) > 80 else 28
                expanded = fitz.Rect(
                    max(28, rect.x0 - 4),
                    rect.y0 - 2.5,
                    min(page.rect.width - 36, rect.x1 + pad_right),
                    rect.y1 + 2.5,
                )
                annot = page.add_rect_annot(expanded)
                annot.set_colors(stroke=(0.92, 0.35, 0.05), fill=(1.0, 0.92, 0.23))
                annot.set_opacity(0.38)
                annot.set_border(width=1.4)
                annot.update()

        # 按最大像素上限自适应缩放，防止超大尺寸 PDF 导致渲染内存暴涨 DoS
        max_dim = max(float(page.rect.width), float(page.rect.height), 1.0)
        zoom = min(1.8, float(settings.MAX_RENDER_PIXELS) / max_dim)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), annots=True)
        return pix.tobytes("png")
    finally:
        doc.close()
