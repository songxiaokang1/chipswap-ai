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
        assert_true(len(boost_entry["all_candidates"]) == 2, "soft_boost 应保留全部候选")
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
        assert_true(
            ldo_red_cands[0]["cand_mpn"] == "BL1117-33CX"
            and ldo_red_cands[1]["cand_mpn"] == "XC6206P332MR"
            and ldo_red_cands[1]["status"] == "RED",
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

    print("================ 三步式工作流 v3.0 验收完成: 7/7 PASS ================")


if __name__ == "__main__":
    run_all_tests()
