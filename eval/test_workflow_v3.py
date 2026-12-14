from __future__ import annotations

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, ROOT.as_posix())

import openpyxl
from fastapi.testclient import TestClient

from backend.config import settings
from backend.main import app


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def run_all_tests() -> None:
    print("================ ChipSwap AI v3.0 三步式人机协同工作流专项测试 ================")
    with TestClient(app) as client:
        # 1. GET /api/workflow/condition-schema 差异化必填字段与封装目录
        r_mp = client.get("/api/workflow/condition-schema", params={"mpn": "MP2359DJ-LF-Z"})
        assert_true(r_mp.status_code == 200, f"condition-schema MP2359 失败: {r_mp.text}")
        d_mp = r_mp.json()
        assert_true(d_mp["category"] == "DC-DC-SOT23", f"MP2359 品类错误: {d_mp}")
        mp_req = set(d_mp["required_keys"])
        assert_true(
            {"design_vin_max", "vout_target", "iload_a", "rtop_kohm", "rbot_kohm"}.issubset(mp_req),
            f"MP2359 必填字段缺失: {mp_req}",
        )
        assert_true(
            "SOT-23-6" in d_mp["available_packages"]["compact_smd"]
            and "SOIC-8" in d_mp["available_packages"]["easy_solder"],
            f"封装目录分组异常: {d_mp['available_packages']}",
        )
        assert_true(len(d_mp["package_policies"]) == 5, "package_policies 枚举数应为 5")

        r_ldo = client.get("/api/workflow/condition-schema", params={"mpn": "AMS1117-3.3"})
        assert_true(r_ldo.status_code == 200, f"condition-schema AMS1117 失败: {r_ldo.text}")
        assert_true("cout_type" in r_ldo.json()["required_keys"], "LDO 必填字段缺少 cout_type")

        r_if = client.get("/api/workflow/condition-schema", params={"mpn": "MAX485ESA"})
        assert_true(r_if.status_code == 200, f"condition-schema MAX485 失败: {r_if.text}")
        assert_true("mcu_io_v" in r_if.json()["required_keys"], "Interface 必填字段缺少 mcu_io_v")

        r_all = client.get("/api/workflow/condition-schema")
        assert_true(r_all.status_code == 200 and "DC-DC-Adj" in r_all.json()["schemas"], "全品类 Schema 返回异常")
        print("  [WF-PASS] 01-SCHEMA 按 MP2359 / AMS1117 / MAX485 返回差异化必填字段及封装族群目录")

        # 2. POST /api/workflow/prescreen 演示模式 + BOM 无源过滤 + 离线图片降级
        r_demo_pre = client.post("/api/workflow/prescreen", data={"demo": "true"})
        assert_true(r_demo_pre.status_code == 200, f"prescreen demo 失败: {r_demo_pre.text}")
        d_demo_pre = r_demo_pre.json()
        assert_true(d_demo_pre["prescreen_mode"] == "demo_bom", f"demo prescreen_mode 错误: {d_demo_pre}")
        assert_true(len(d_demo_pre["detected_items"]) == 8, f"demo IC 数量应为 8: {len(d_demo_pre['detected_items'])}")

        mixed_bom = (
            "Designator,MPN,Package,Quantity,Design_Vin_Max,Vout_Target,Iload_A,Rbot_kohm,Cout_Type\n"
            "R1,RC0603FR-0710KL,0603,10,,,,,\n"
            "C1,CL10B104KB8NNNC,0603,12,,,,,\n"
            "L1,SWPA4020S4R7MT,4020,2,,,,,\n"
            "U1,MP2359DJ-LF-Z,SOT-23-6,2,12V,3.3V,0.8A,10k,\n"
            "U2,AMS1117-3.3,SOT-223,1,5V,3.3V,350mA,,MLCC\n"
        ).encode("utf-8")
        r_bom_pre = client.post(
            "/api/workflow/prescreen",
            files={"file": ("mixed.csv", mixed_bom, "text/csv")},
        )
        assert_true(r_bom_pre.status_code == 200, f"prescreen BOM 失败: {r_bom_pre.text}")
        d_bom_pre = r_bom_pre.json()
        assert_true(d_bom_pre["filtered_passive_count"] == 3, f"无源器件过滤数应为 3: {d_bom_pre}")
        det_mpns = [it["mpn"] for it in d_bom_pre["detected_items"]]
        assert_true(det_mpns == ["MP2359DJ-LF-Z", "AMS1117-3.3"], f"保留 IC 异常: {det_mpns}")
        u1_pre = d_bom_pre["detected_items"][0]
        assert_true(
            u1_pre["prefilled_subcircuit"]["design_vin_max"]["confidence"] == "high"
            and u1_pre["prefilled_subcircuit"]["design_vin_max"]["source"] == "bom_csv",
            "有值工况未标 high/bom_csv",
        )
        assert_true(
            "rtop_kohm" in u1_pre["missing_required_fields"]
            and u1_pre["prefilled_subcircuit"]["rtop_kohm"]["source"] == "missing"
            and u1_pre["prefilled_subcircuit"]["rtop_kohm"]["confidence"] == "low",
            f"缺失必填字段未标 missing/low: {u1_pre}",
        )

        # 离线图片上传优雅降级（临时确保 MAAS_API_KEY 为空）
        orig_key = settings.MAAS_API_KEY
        settings.MAAS_API_KEY = ""
        try:
            minimal_png = (
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
                b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
            )
            r_img = client.post(
                "/api/workflow/prescreen",
                files={"file": ("sch_crop.png", minimal_png, "image/png")},
            )
            assert_true(r_img.status_code == 200, f"离线图片上传不应报错: {r_img.text}")
            d_img = r_img.json()
            assert_true(d_img["prescreen_mode"] == "offline_fallback", f"未返回 offline_fallback: {d_img}")
            assert_true(d_img["detected_items"] == [], "离线降级不得编造假识别项")

            r_bad_png = client.post(
                "/api/workflow/prescreen",
                files={"file": ("fake.png", b"NOT_A_PNG_DATA", "image/png")},
            )
            assert_true(r_bad_png.status_code == 400, f"伪造 PNG 头应返回 400，实际 {r_bad_png.status_code}")
        finally:
            settings.MAAS_API_KEY = orig_key
        print("  [WF-PASS] 02-PRESCREEN 演示预筛 + 无源器件自动过滤(3颗) + 置信度标注 + 离线图片优雅降级与魔数校验")

        # 3. POST /api/workflow/audit-confirmed 单颗选型模式
        single_payload = {
            "items": [
                {
                    "designator": "U2",
                    "mpn": "MP2359DJ-LF-Z",
                    "package": "SOT-23-6",
                    "quantity": 4,
                    "subcircuit": {
                        "design_vin_max": 12.0,
                        "vout_target": 3.3,
                        "iload_a": 0.8,
                        "rtop_kohm": 30.9,
                        "rbot_kohm": 10.0,
                        "inductor_uh": 4.7,
                        "en_net": "GPIO",
                        "tamb_c": 55,
                    },
                }
            ],
            "mod_tolerance": "L0",
            "package_preference": {
                "policy": "strict_same",
                "preferred_packages": [],
                "filter_mode": "soft_boost",
            },
        }
        r_single = client.post("/api/workflow/audit-confirmed", json=single_payload)
        assert_true(r_single.status_code == 200, f"单颗选型失败: {r_single.text}")
        d_single = r_single.json()
        assert_true(d_single.get("audit_id") is not None, "未返回 audit_id")
        cands_mp = [c["cand_mpn"] for c in d_single["items"][0]["all_candidates"]]
        assert_true(set(cands_mp) == {"RY8310", "SY8113BADC"}, f"单颗选型候选异常: {cands_mp}")
        assert_true(d_single["items"][0]["best_candidate"]["cand_mpn"] == "RY8310", "L0 模式应首选 RY8310")
        print("  [WF-PASS] 03-SINGLE 单颗选型 MP2359DJ-LF-Z 正常返回 RY8310(首选) 与 SY8113BADC")

        # 4. 封装偏好测试：strict_same / custom hard_filter / soft_boost 与缓存隔离
        ldo_mild_item = {
            "designator": "U4",
            "mpn": "AMS1117-3.3",
            "package": "SOT-223",
            "quantity": 2,
            "subcircuit": {
                "design_vin_max": 5.0,
                "vout_target": 3.3,
                "iload_a": 0.08,
                "cout_type": "MLCC",
                "tamb_c": 55,
            },
        }
        # 4a. strict_same + hard_filter -> 仅保留 SOT-223 (BL1117-33CX)
        r_strict = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [ldo_mild_item],
                "mod_tolerance": "L0",
                "package_preference": {"policy": "strict_same", "preferred_packages": [], "filter_mode": "hard_filter"},
            },
        )
        assert_true(r_strict.status_code == 200, f"strict_same hard_filter 失败: {r_strict.text}")
        strict_cands = [c["cand_mpn"] for c in r_strict.json()["items"][0]["all_candidates"]]
        assert_true(strict_cands == ["BL1117-33CX"], f"strict_same hard_filter 应仅留 BL1117-33CX: {strict_cands}")

        # 4b. custom=["SOT-23-6"] hard_filter 对 MP2359 保留全部 2 颗；custom=["SOIC-8"] hard_filter 返回空与清晰 note
        r_c_hit = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": single_payload["items"],
                "mod_tolerance": "L1",
                "package_preference": {
                    "policy": "custom",
                    "preferred_packages": ["SOT-23-6"],
                    "filter_mode": "hard_filter",
                },
            },
        )
        assert_true(r_c_hit.status_code == 200, f"custom hit 失败: {r_c_hit.text}")
        assert_true(len(r_c_hit.json()["items"][0]["all_candidates"]) == 2, "SOT-23-6 hard_filter 应命中 2 颗")

        r_c_empty = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": single_payload["items"],
                "mod_tolerance": "L1",
                "package_preference": {
                    "policy": "custom",
                    "preferred_packages": ["SOIC-8"],
                    "filter_mode": "hard_filter",
                },
            },
        )
        assert_true(r_c_empty.status_code == 200, f"custom empty 过滤不应报错: {r_c_empty.text}")
        empty_entry = r_c_empty.json()["items"][0]
        assert_true(empty_entry["best_candidate"] is None and empty_entry["best_status"] == "UNMATCHED", "过滤为空应返回 UNMATCHED")
        assert_true("硬过滤" in empty_entry.get("note", ""), f"缺少清晰过滤提示: {empty_entry}")

        # 4c. soft_boost 在 L2 下加权排序（非 RED 候选 XC6206P332MR 为 SOT-23-3，偏好后排前且保持未自动采纳）
        r_boost = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [ldo_mild_item],
                "mod_tolerance": "L2",
                "package_preference": {
                    "policy": "custom",
                    "preferred_packages": ["sot-23-3"],
                    "filter_mode": "soft_boost",
                },
            },
        )
        assert_true(r_boost.status_code == 200, f"soft_boost 失败: {r_boost.text}")
        boost_entry = r_boost.json()["items"][0]
        assert_true(len(boost_entry["all_candidates"]) >= 2, "soft_boost 应保留全部候选")
        assert_true(
            boost_entry["best_candidate"]["cand_mpn"] == "XC6206P332MR"
            and boost_entry["best_candidate"]["package_match"]["matched"] is True
            and boost_entry["best_candidate"]["package_match"]["preference_bonus"] > 0,
            f"soft_boost 未正确加权 XC6206P332MR: {boost_entry['best_candidate']}",
        )
        assert_true(boost_entry["adopted"] is False, "L2 跨封装方案严禁自动采纳")

        # 紧接着切回 strict_same 验证缓存隔离不串味
        r_iso = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [ldo_mild_item],
                "mod_tolerance": "L2",
                "package_preference": {
                    "policy": "strict_same",
                    "preferred_packages": [],
                    "filter_mode": "soft_boost",
                },
            },
        )
        assert_true(
            r_iso.json()["items"][0]["best_candidate"]["cand_mpn"] == "BL1117-33CX",
            "切换封装偏好后命中了旧偏好结果（缓存隔离失败）",
        )
        print("  [WF-PASS] 04-PKG-PREF strict_same/custom hard_filter 与 soft_boost 加权排序及缓存隔离全部通过")

        # 5. 安全红线反例测试：封装偏好绝不洗白 RED 或把 RED 排在安全候选前面
        r_red1 = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [
                    {
                        "designator": "U1",
                        "mpn": "TPS5430DDAR",
                        "package": "SOIC-8-EP",
                        "quantity": 2,
                        "subcircuit": {
                            "design_vin_max": 24.0,
                            "vout_target": 5.0,
                            "iload_a": 2.0,
                            "rtop_kohm": 30.9,
                            "rbot_kohm": 10.0,
                            "en_net": "FLOAT",
                            "tamb_c": 55,
                        },
                    }
                ],
                "mod_tolerance": "L2",
                "package_preference": {
                    "policy": "custom",
                    "preferred_packages": ["SOIC-8-EP"],
                    "filter_mode": "soft_boost",
                },
            },
        )
        assert_true(r_red1.status_code == 200, f"TPS5430 反例请求失败: {r_red1.text}")
        tps_cands = r_red1.json()["items"][0]["all_candidates"]
        assert_true(tps_cands[0]["cand_mpn"] == "TP5430" and tps_cands[0]["status"] == "GREEN", f"TP5430 必须排第一: {tps_cands}")
        sct = next(c for c in tps_cands if c["cand_mpn"] == "SCT2432STER")
        assert_true(sct["status"] == "RED", "SCT2432STER 必须维持 RED 硬阻断")

        # 额外反例：12V 高压下 XC6206P332MR 为 RED，即使偏好 SOT-23-3 也必须排在 BL1117-33CX 后
        r_red2 = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [
                    {
                        "designator": "U4",
                        "mpn": "AMS1117-3.3",
                        "package": "SOT-223",
                        "quantity": 1,
                        "subcircuit": {
                            "design_vin_max": 12.0,
                            "vout_target": 3.3,
                            "iload_a": 0.1,
                            "cout_type": "MLCC",
                            "tamb_c": 55,
                        },
                    }
                ],
                "mod_tolerance": "L2",
                "package_preference": {
                    "policy": "custom",
                    "preferred_packages": ["SOT-23-3"],
                    "filter_mode": "soft_boost",
                },
            },
        )
        ldo_red_cands = r_red2.json()["items"][0]["all_candidates"]
        xc_red = next((c for c in ldo_red_cands if c["cand_mpn"] == "XC6206P332MR"), None)
        assert_true(
            ldo_red_cands[0]["cand_mpn"] == "BL1117-33CX"
            and xc_red is not None
            and xc_red["status"] == "RED"
            and ldo_red_cands.index(xc_red) > 0,
            f"偏好封装把 RED 排到了 GREEN 前面: {[(c['cand_mpn'], c['status']) for c in ldo_red_cands]}",
        )
        print("  [WF-PASS] 05-SAFETY-REDLINE 自定义封装偏好下 SCT2432STER/XC6206P332MR 均保持 RED 且严禁排在安全候选前")

        # 6. 动态特性与仿真待实测清单校验
        sy_cand = next(c for c in d_single["items"][0]["all_candidates"] if c["cand_mpn"] == "SY8113BADC")
        scope = sy_cand.get("verification_scope") or {}
        assert_true(
            scope.get("level") == "STATIC_BOUNDARY_PRE_AUDIT"
            and len(scope.get("covered", [])) >= 4
            and len(scope.get("not_covered", [])) >= 3,
            f"verification_scope 异常: {scope}",
        )
        sy_titles = " | ".join(b["title"] for b in sy_cand.get("bench_test_checklist", []))
        assert_true("相位裕度" in sy_titles and "阶跃瞬态" in sy_titles, f"L1 DC-DC 缺少环路/瞬态必测项: {sy_titles}")

        xc_cand = boost_entry["best_candidate"]  # SOT-223 -> SOT-23-3 封装缩小 + MLCC
        xc_bench = xc_cand.get("bench_test_checklist", [])
        assert_true(
            any("振荡" in b["title"] for b in xc_bench)
            and any(b["priority"] == "HIGH" and "热成像" in b["title"] for b in xc_bench),
            f"LDO 缩小封装/MLCC 缺少稳定性或红外热成像必测项: {xc_bench}",
        )

        r_if_audit = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [
                    {
                        "designator": "=cmd|' /C calc'!A0",
                        "mpn": "MAX485ESA",
                        "package": "SOIC-8",
                        "quantity": 2,
                        "subcircuit": {"design_vin_max": 5.0, "mcu_io_v": 3.3, "tamb_c": 55},
                    }
                ],
                "mod_tolerance": "L0",
                "package_preference": {"policy": "strict_same", "preferred_packages": [], "filter_mode": "soft_boost"},
            },
        )
        assert_true(r_if_audit.status_code == 200, f"Interface 预审失败: {r_if_audit.text}")
        if_data = r_if_audit.json()
        if_bench_titles = " | ".join(b["title"] for b in if_data["items"][0]["best_candidate"]["bench_test_checklist"])
        assert_true("眼图" in if_bench_titles and "ESD" in if_bench_titles, f"Interface 缺少眼图/ESD 必测项: {if_bench_titles}")
        print("  [WF-PASS] 06-BENCH-CHECKLIST verification_scope 与按品类/L1/封装缩小/热裕度动态必测清单校验通过")

        # 7. Excel 导出双 Sheet 与防公式注入校验
        audit_id = if_data["audit_id"]
        r_exp = client.get(f"/api/bom/export/{audit_id}")
        assert_true(r_exp.status_code == 200, f"Excel 导出失败: {r_exp.status_code} {r_exp.text}")
        wb = openpyxl.load_workbook(io.BytesIO(r_exp.content))
        assert_true(len(wb.sheetnames) == 2, f"Excel 应包含 2 张 Sheet，实际: {wb.sheetnames}")
        assert_true(wb.sheetnames[1] == "动态与仿真待实测清单", f"第二张 Sheet 名称异常: {wb.sheetnames}")

        ws1 = wb[wb.sheetnames[0]]
        headers1 = [ws1.cell(1, c).value for c in range(1, ws1.max_column + 1)]
        for expected_col in ("封装偏好策略", "封装命中状态", "动态/仿真待实测要点"):
            assert_true(expected_col in headers1, f"Sheet 1 缺少列 {expected_col}: {headers1}")
        cell_des1 = ws1.cell(2, 1)
        assert_true(
            isinstance(cell_des1.value, str) and cell_des1.value.startswith("'="),
            f"Sheet 1 公式注入未转义: {cell_des1.value!r}",
        )

        ws2 = wb["动态与仿真待实测清单"]
        assert_true(ws2.max_row >= 3, f"Sheet 2 待测清单行数不足: {ws2.max_row}")
        cell_des2 = ws2.cell(2, 1)
        assert_true(
            isinstance(cell_des2.value, str) and cell_des2.value.startswith("'="),
            f"Sheet 2 公式注入未转义: {cell_des2.value!r}",
        )
        print("  [WF-PASS] 07-EXPORT 双 Sheet 导出合法 .xlsx，新增封装/待测列且双表公式注入防线通过")

        # 8. 静态审查缺陷专项回归（通配符防误匹配 + 小数数量拦截 + input_errors_summary + 源码防暴露 + 多页PDF + 限流）
        from backend.config import DATASHEET_DIR
        from backend.security import rate_limiter
        from backend.workflow_engine import _coerce_positive_int

        # 8a. SQL LIKE 通配符不可误匹配
        r_wild = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [
                    {"designator": "U1", "mpn": "%", "quantity": 1, "subcircuit": {}},
                    {"designator": "U2", "mpn": "AMS1117_3.3", "quantity": 1, "subcircuit": {}},
                ],
                "mod_tolerance": "L0",
            },
        )
        assert_true(r_wild.status_code == 200, f"通配符请求异常: {r_wild.text}")
        wild_items = r_wild.json()["items"]
        assert_true(
            wild_items[0]["best_status"] == "UNMATCHED" and wild_items[1]["best_status"] == "UNMATCHED",
            f"SQL 通配符发生误匹配: {[(x['bom_item']['mpn'], x['best_status']) for x in wild_items]}",
        )

        # 8b. BOM 小数数量拒绝 + 顶层 input_errors_summary 暴露
        frac_bom = b"Designator,MPN,Package,Quantity,Design_Vin_Max\nU1,AMS1117-3.3,SOT-223,1.5,5.0\n"
        r_frac = client.post("/api/bom/audit", files={"file": ("frac.csv", frac_bom, "text/csv")})
        assert_true(r_frac.status_code == 200, f"小数数量 BOM 请求失败: {r_frac.text}")
        d_frac = r_frac.json()
        assert_true(
            d_frac["input_errors_count"] == 1
            and any("正整数" in e for e in d_frac["input_errors_summary"][0]["errors"]),
            f"小数数量未在 input_errors_summary 中阻断暴露: {d_frac.get('input_errors_summary')}",
        )
        assert_true(d_frac["items"][0]["adopted"] is False, "存在小数数量错误的行严禁自动采纳")

        # 8c. MaaS 异常 quantity 防 500
        assert_true(_coerce_positive_int("unknown") == 1, "异常字符串 quantity 未安全降级")
        assert_true(_coerce_positive_int("1.5") == 1, "小数 quantity 未安全降级")
        assert_true(_coerce_positive_int({"bad": 1}) == 1, "异常对象 quantity 未安全降级")
        assert_true(_coerce_positive_int("4.0") == 4 and _coerce_positive_int(3) == 3, "合法整数 quantity 解析异常")

        # 8d. /static 不再暴露前端源码目录
        r_src = client.get("/static/src/App.tsx")
        r_pkg = client.get("/static/package.json")
        assert_true(r_src.status_code == 404 and r_pkg.status_code == 404, f"前端源码仍被暴露: {r_src.status_code}/{r_pkg.status_code}")

        # 8e. 多页 PDF 预筛支持 page 参数与越界拦截
        sample_pdf = (DATASHEET_DIR / "AMS1117-3_3.pdf").read_bytes()
        r_pdf2 = client.post(
            "/api/workflow/prescreen",
            files={"file": ("sch.pdf", sample_pdf, "application/pdf")},
            data={"page": "2"},
        )
        assert_true(r_pdf2.status_code == 200 and r_pdf2.json()["pdf_page_scanned"] == 2 and r_pdf2.json()["pdf_total_pages"] == 3, f"PDF 多页参数异常: {r_pdf2.text}")
        r_pdf_oob = client.post(
            "/api/workflow/prescreen",
            files={"file": ("sch.pdf", sample_pdf, "application/pdf")},
            data={"page": "9"},
        )
        assert_true(r_pdf_oob.status_code == 400, f"PDF 越界页码应返回 400: {r_pdf_oob.status_code}")

        # 8f. 速率限制器 429 校验（临时调低阈值测完即恢复）
        orig_lim = settings.RATE_LIMIT_PRESCREEN_PER_MIN
        settings.RATE_LIMIT_PRESCREEN_PER_MIN = 2
        rate_limiter.reset()
        try:
            r1 = client.post("/api/workflow/prescreen", data={"demo": "true"})
            r2 = client.post("/api/workflow/prescreen", data={"demo": "true"})
            r3 = client.post("/api/workflow/prescreen", data={"demo": "true"})
            assert_true(r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 429, f"限流未生效: {r1.status_code}/{r2.status_code}/{r3.status_code}")
        finally:
            settings.RATE_LIMIT_PRESCREEN_PER_MIN = orig_lim
            rate_limiter.reset()
        print("  [WF-PASS] 08-HARDEN SQL通配符防误匹配 + 小数数量拦截 + input_errors汇总 + 源码防暴露 + 多页PDF + 429限流全部通过")

        # 9. P1/P2 门禁回归 (BE-01/02/04/05) + 库外深度核验闭环接口校验
        # 9a. BE-01: vin_mode=range 且缺失 Vin_min 必须阻断
        be01_csv = b"Designator,MPN,Package,Quantity,Vin_Mode,Design_Vin_Max,Design_Vin_Min,Vout_Target,Iload_A\nU2,MP2359DJ-LF-Z,SOT-23-6,1,range,12V,,3.3V,0.5A\n"
        r_be01_pre = client.post("/api/workflow/prescreen", files={"file": ("be01.csv", be01_csv, "text/csv")})
        assert_true(r_be01_pre.status_code == 200, f"BE-01 prescreen 失败: {r_be01_pre.text}")
        be01_it = r_be01_pre.json()["detected_items"][0]
        assert_true(
            be01_it["prefilled_subcircuit"].get("vin_mode", {}).get("value") == "range",
            f"BE-01 丢失 vin_mode: {be01_it['prefilled_subcircuit']}",
        )
        r_be01_cfm = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [
                    {
                        "designator": "U2",
                        "mpn": "MP2359DJ-LF-Z",
                        "package": "SOT-23-6",
                        "quantity": 1,
                        "input_errors": be01_it.get("input_errors", []),
                        "subcircuit": {"vin_mode": "range", "design_vin_max": 12.0, "vout_target": 3.3, "iload_a": 0.5},
                    }
                ],
                "mod_tolerance": "L0",
            },
        )
        assert_true(r_be01_cfm.status_code == 200, f"BE-01 confirm 失败: {r_be01_cfm.text}")
        be01_entry = r_be01_cfm.json()["items"][0]
        assert_true(
            be01_entry["best_status"] == "RED" and not be01_entry["adopted"],
            f"BE-01 波动输入无下限未阻断: {be01_entry['best_status']}",
        )

        # 9b. BE-02: /api/compare 缺少必填工况必须降级 REVIEW_REQUIRED 且禁止自动采纳
        r_be02 = client.get("/api/compare", params={"orig_mpn": "MP2359DJ-LF-Z", "cand_mpn": "RY8310"})
        assert_true(r_be02.status_code == 200, f"BE-02 compare 失败: {r_be02.text}")
        d_be02 = r_be02.json()
        assert_true(
            d_be02["status"] == "REVIEW_REQUIRED" and d_be02["can_adopt_zero_mod"] is False,
            f"BE-02 缺工况直比仍放行: {d_be02['status']} / {d_be02['can_adopt_zero_mod']}",
        )

        # 9c. BE-04: 修正电压后旧导入错误不再阻断
        r_be04 = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [
                    {
                        "designator": "U2",
                        "mpn": "MP2359DJ-LF-Z",
                        "package": "SOT-23-6",
                        "quantity": 1,
                        "input_errors": ["字段 Design_Vin_Max(12mA) 单位 mA 不合法，应为电压单位"],
                        "subcircuit": {
                            "design_vin_max": 12.0,
                            "vin_mode": "fixed",
                            "vout_target": 3.3,
                            "iload_a": 0.5,
                            "rtop_kohm": 31.6,
                            "rbot_kohm": 10.0,
                            "inductor_uh": 10.0,
                            "en_net": "VIN",
                            "tamb_c": 25.0,
                        },
                    }
                ],
                "mod_tolerance": "L0",
            },
        )
        assert_true(r_be04.status_code == 200 and r_be04.json()["items"][0]["best_status"] == "GREEN", f"BE-04 旧导入错误未随修正清除: {r_be04.text}")

        # 9d. deep-verify-live: 校验域名 SSRF 拦截 + 库内已有器件重算与缺工况门禁
        r_dv_ssrf = client.post(
            "/api/workflow/deep-verify-live",
            json={
                "orig_mpn": "NON_EXISTENT_ORIG_XYZ",
                "orig_pdf_url": "http://127.0.0.1:8000/evil.pdf",
                "cand_mpn": "RY8310",
                "subcircuit": {"design_vin_max": 12.0, "vin_mode": "fixed", "vout_target": 3.3, "iload_a": 0.5},
            },
        )
        assert_true(r_dv_ssrf.status_code == 400, f"deep-verify-live 未拦截非法 PDF 域名: {r_dv_ssrf.status_code}")

        r_dv_ok = client.post(
            "/api/workflow/deep-verify-live",
            json={
                "orig_mpn": "MP2359DJ-LF-Z",
                "cand_mpn": "RY8310",
                "subcircuit": {
                    "design_vin_max": 12.0,
                    "vin_mode": "fixed",
                    "vout_target": 3.3,
                    "iload_a": 0.5,
                    "rtop_kohm": 31.6,
                    "rbot_kohm": 10.0,
                    "inductor_uh": 10.0,
                    "en_net": "VIN",
                    "tamb_c": 25.0,
                },
            },
        )
        assert_true(r_dv_ok.status_code == 200, f"deep-verify-live 执行失败: {r_dv_ok.text}")
        d_dv = r_dv_ok.json()
        assert_true(
            d_dv["evaluation"]["status"] == "GREEN" and len(d_dv["evaluation"]["pin_comparisons"]) == 6,
            f"deep-verify-live 评估异常: {d_dv['evaluation']['status']}",
        )
        print("  [WF-PASS] 09-GATE-AND-DEEP-VERIFY BE-01/02/04 门禁回归 + deep-verify-live SSRF拦截与闭环重算通过")

        # ------------------------------------------------------------------
        # 10. 审查报告回归：P1-01(深度核验回写一致性) / P1-02(三入口工况校验一致) /
        #     P2-01(缓存指纹覆盖 highlight_keyword & evidence_snippet) /
        #     P2-03(子集引脚冲突与缺漏说明准确性)
        # ------------------------------------------------------------------
        base_sub_p1 = {
            "design_vin_max": 12,
            "vout_target": 3.3,
            "iload_a": 0.5,
            "rtop_kohm": 31.6,
            "rbot_kohm": 10,
            "inductor_uh": 10,
            "en_net": "VIN",
            "tamb_c": 25,
        }

        # P1-02: fixed / range(缺下限) / unknown 三种模式在确认审查、直比、深度核验三入口完全一致
        for mode_val, expect_status, expect_zero_adopt in (
            ("fixed", "GREEN", True),
            ("range", "RED", False),
            ("unknown", "RED", False),
        ):
            sub_case = {**base_sub_p1, "vin_mode": mode_val}
            r_conf = client.post(
                "/api/workflow/audit-confirmed",
                json={
                    "items": [{"item_uid": f"U-P102-{mode_val}", "designator": "U2", "mpn": "MP2359DJ-LF-Z", "package": "SOT-23-6", "quantity": 1, "subcircuit": sub_case}],
                    "mod_tolerance": "L0",
                    "package_preference": {"policy": "strict_same", "preferred_packages": [], "filter_mode": "soft_boost"},
                },
            )
            assert_true(r_conf.status_code == 200, f"P1-02 确认审查失败({mode_val}): {r_conf.text}")
            c_entry = r_conf.json()["items"][0]
            c_best = c_entry["best_candidate"]

            r_cmp = client.get(
                "/api/compare",
                params={"orig_mpn": "MP2359DJ-LF-Z", "cand_mpn": "RY8310", **sub_case},
            )
            assert_true(r_cmp.status_code == 200, f"P1-02 直比失败({mode_val}): {r_cmp.text}")
            d_cmp = r_cmp.json()

            r_dv_p102 = client.post(
                "/api/workflow/deep-verify-live",
                json={"orig_mpn": "MP2359DJ-LF-Z", "cand_mpn": "RY8310", "subcircuit": sub_case},
            )
            assert_true(r_dv_p102.status_code == 200, f"P1-02 深度核验失败({mode_val}): {r_dv_p102.text}")
            d_dv_ev = r_dv_p102.json()["evaluation"]

            assert_true(
                c_best["status"] == expect_status and d_cmp["status"] == expect_status and d_dv_ev["status"] == expect_status,
                f"P1-02 模式 {mode_val} 三入口状态不一致: conf={c_best['status']}, cmp={d_cmp['status']}, dv={d_dv_ev['status']}",
            )
            assert_true(
                bool(c_best["can_adopt_zero_mod"]) is expect_zero_adopt
                and bool(d_cmp["can_adopt_zero_mod"]) is expect_zero_adopt
                and bool(d_dv_ev["can_adopt_zero_mod"]) is expect_zero_adopt,
                f"P1-02 模式 {mode_val} 三入口采纳标志不一致",
            )

        # P1-01(a): 深度核验改变工况时拒绝覆盖原审查记录，原记录与 Excel 保持一致
        r_p101_base = client.post(
            "/api/workflow/audit-confirmed",
            json={
                "items": [{"item_uid": "U-P101-A", "designator": "U2", "mpn": "MP2359DJ-LF-Z", "package": "SOT-23-6", "quantity": 2, "subcircuit": {**base_sub_p1, "vin_mode": "fixed"}}],
                "mod_tolerance": "L0",
                "package_preference": {"policy": "strict_same", "preferred_packages": [], "filter_mode": "soft_boost"},
            },
        )
        assert_true(r_p101_base.status_code == 200, "P1-01 基准审查失败")
        base_audit = r_p101_base.json()
        base_aid = base_audit["audit_id"]
        assert_true(base_audit["items"][0]["adopted"] is True and base_audit["green_count"] == 1, "P1-01 基准应为绿灯采纳")

        r_p101_changed = client.post(
            "/api/workflow/deep-verify-live",
            json={
                "orig_mpn": "MP2359DJ-LF-Z",
                "cand_mpn": "RY8310",
                "subcircuit": {**base_sub_p1, "vin_mode": "range", "design_vin_min": 4},
                "audit_id": base_aid,
                "item_uid": "U-P101-A",
            },
        )
        assert_true(r_p101_changed.status_code == 200, "P1-01 改工况深度核验失败")
        d_changed = r_p101_changed.json()
        assert_true(d_changed["evaluation"]["status"] == "RED", "改工况 4V 应判 RED")
        assert_true(d_changed["persisted_audit"] is False and d_changed.get("persist_skipped_reason"), "改工况深度核验必须拒绝覆盖原审查记录")

        # P1-01(b): 同工况下器件参数变化触发绿转红回写时，明细/adopted/汇总/数据库列/Excel 必须完全一致
        from backend.database import BomAudit, Component, ComponentPinout, ComponentSpec, SessionLocal
        from backend.compatibility_engine import evaluate_pair

        db_iso = SessionLocal()
        orig_vin_max_val = None
        orig_kw = None
        orig_snip = None
        try:
            ry = db_iso.query(Component).filter(Component.mpn == "RY8310").first()
            assert_true(ry is not None, "缺少 RY8310")
            vin_spec = next((s for s in ry.specs if s.param_key == "vin_max"), None)
            assert_true(vin_spec is not None, "RY8310 缺少 vin_max")
            orig_vin_max_val = vin_spec.value_num
            vin_spec.value_num = 10.0  # 12V 工况下 RY8310 应由 GREEN 转为 RED
            db_iso.commit()

            r_p101_sync = client.post(
                "/api/workflow/deep-verify-live",
                json={
                    "orig_mpn": "MP2359DJ-LF-Z",
                    "cand_mpn": "RY8310",
                    "subcircuit": {**base_sub_p1, "vin_mode": "fixed"},
                    "audit_id": base_aid,
                    "item_uid": "U-P101-A",
                },
            )
            assert_true(r_p101_sync.status_code == 200, "P1-01 同工况绿转红回写失败")
            d_sync = r_p101_sync.json()
            assert_true(d_sync["persisted_audit"] is True and d_sync.get("updated_audit") is not None, "同工况应允许回写并返回 updated_audit")
            upd = d_sync["updated_audit"]
            # RY8310 变 RED 后，L0 模式下无其他 GREEN 候选（SY8113BADC 是 YELLOW），应变为非采纳且绿灯归 0
            assert_true(upd["green_count"] == 0 and upd["adopted_count"] == 0, f"绿转红后汇总未同步: {upd['green_count']}, {upd['adopted_count']}")
            assert_true(upd["items"][0]["adopted"] is False, "绿转红后条目仍显示 adopted=True")

            db_iso.expire_all()
            row_db = db_iso.query(BomAudit).filter(BomAudit.id == base_aid).first()
            assert_true(row_db is not None and row_db.green_count == 0, f"数据库 BomAudit.green_count 未同步: {row_db.green_count if row_db else None}")

            r_exp_p101 = client.get(f"/api/bom/export/{base_aid}")
            assert_true(r_exp_p101.status_code == 200, "P1-01 导出 Excel 失败")
            wb_p101 = openpyxl.load_workbook(io.BytesIO(r_exp_p101.content))
            ws_p101 = wb_p101.active
            assert_true(ws_p101.cell(2, 7).value != "自动采纳", f"Excel 仍显示自动采纳: {ws_p101.cell(2, 7).value}")
        finally:
            if orig_vin_max_val is not None:
                ry = db_iso.query(Component).filter(Component.mpn == "RY8310").first()
                if ry:
                    vin_spec = next((s for s in ry.specs if s.param_key == "vin_max"), None)
                    if vin_spec:
                        vin_spec.value_num = orig_vin_max_val
                        db_iso.commit()

        # P2-01: 仅修改 highlight_keyword 或 evidence_snippet 时缓存必须立即失效并返回新值
        try:
            mp = db_iso.query(Component).filter(Component.mpn == "MP2359DJ-LF-Z").first()
            ry = db_iso.query(Component).filter(Component.mpn == "RY8310").first()
            vref_spec = next((s for s in ry.specs if s.param_key == "vref"), None)
            assert_true(mp is not None and ry is not None and vref_spec is not None, "P2-01 缺少基准器件")
            orig_kw = vref_spec.highlight_keyword
            orig_snip = vref_spec.evidence_snippet

            ev1 = evaluate_pair(mp, ry, design_vin_max=12.0, subcircuit={**base_sub_p1, "vin_mode": "fixed"})
            vref_spec.highlight_keyword = "0.800V_NEW_KW"
            db_iso.commit()
            db_iso.refresh(ry)
            ev2 = evaluate_pair(mp, ry, design_vin_max=12.0, subcircuit={**base_sub_p1, "vin_mode": "fixed"})
            kw2 = next(p["cand"]["keyword"] for p in ev2["param_comparisons"] if p["param_key"] == "vref")
            assert_true(kw2 == "0.800V_NEW_KW", f"P2-01 改 highlight_keyword 未使缓存失效: {kw2}")

            vref_spec.evidence_snippet = "NEW_SNIPPET_PROOF"
            db_iso.commit()
            db_iso.refresh(ry)
            ev3 = evaluate_pair(mp, ry, design_vin_max=12.0, subcircuit={**base_sub_p1, "vin_mode": "fixed"})
            sn3 = next(p["cand"]["snippet"] for p in ev3["param_comparisons"] if p["param_key"] == "vref")
            assert_true(sn3 == "NEW_SNIPPET_PROOF", f"P2-01 改 evidence_snippet 未使缓存失效: {sn3}")
        finally:
            if orig_kw is not None or orig_snip is not None:
                ry = db_iso.query(Component).filter(Component.mpn == "RY8310").first()
                if ry:
                    vref_spec = next((s for s in ry.specs if s.param_key == "vref"), None)
                    if vref_spec:
                        vref_spec.highlight_keyword = orig_kw
                        vref_spec.evidence_snippet = orig_snip
                        db_iso.commit()

        # P2-03: 子集引脚冲突时 ECO 绝不能宣称“已核验关键电源/调试引脚均匹配”
        orig_gd_pin1_role = None
        try:
            stm = db_iso.query(Component).filter(Component.mpn == "STM32F103C8T6").first()
            gd = db_iso.query(Component).filter(Component.mpn == "GD32F103C8T6").first()
            assert_true(stm is not None and gd is not None, "P2-03 缺少 MCU 器件")
            pin1 = next((p for p in gd.pinouts if p.pin_number == 1), None)
            assert_true(pin1 is not None, "GD32 缺少 Pin 1")
            orig_gd_pin1_role = pin1.canonical_role
            pin1.canonical_role = "GND" if orig_gd_pin1_role != "GND" else "VIN"
            db_iso.commit()
            db_iso.refresh(gd)

            ev_mcu = evaluate_pair(stm, gd, design_vin_max=3.3, subcircuit={"design_vin_max": 3.3, "vin_mode": "fixed"})
            assert_true(ev_mcu["status"] == "RED", f"P2-03 子集引脚冲突应判 RED: {ev_mcu['status']}")
            eco_all_txt = " ".join(p.get("action", "") for p in ev_mcu.get("eco_patches") or [])
            assert_true("均匹配" not in eco_all_txt, f"P2-03 子集引脚冲突时 ECO 仍误称均匹配: {eco_all_txt}")
            assert_true("冲突" in eco_all_txt, f"P2-03 子集引脚冲突时 ECO 未明确指出冲突: {eco_all_txt}")
        finally:
            if orig_gd_pin1_role is not None:
                gd = db_iso.query(Component).filter(Component.mpn == "GD32F103C8T6").first()
                if gd:
                    pin1 = next((p for p in gd.pinouts if p.pin_number == 1), None)
                    if pin1:
                        pin1.canonical_role = orig_gd_pin1_role
                        db_iso.commit()
            db_iso.close()

        print("  [WF-PASS] 10-REVIEW-FIXES P1-01深度核验回写一致性 + P1-02三入口一致 + P2-01缓存指纹 + P2-03子集引脚冲突说明通过")

    print("================ 三步式工作流 v3.0 验收完成: 10/10 PASS ================")


if __name__ == "__main__":
    run_all_tests()
