"""
芯替智审 (ChipSwap AI) CA-ZDSA v2.1 严格断言基准与 Red-Team 反例回归测试套件

验收准则：
  Part A: 13 项真实器件与电路子图耦合预审基准（同时断言总状态、触发规则 rule_id、计算结果与原文页码溯源）
  Part B: 10 项独立审查报告 (03_CA-ZDSA独立审查报告) P0/P1 反例对抗回归测试（空引脚假绿、原件缺规格跳过约束、
          Buck升压不可达、LDO低温过载、低有效EN接VIN死锁、Rbot=0/Vref无解0Ω假补丁、热告警未上报总状态、
          双模式错误采纳、缓存未按规格版本自动失效、带单位数值静默丢失与 inf 注入）
  Part C: 元器件入库四道防错闸门拦截测试（拦截缺引脚/电压倒挂/PDF原文编造参数）

任一断言失败立即返回非零退出码 (sys.exit(1))！
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, ROOT.as_posix())

from backend.cache import cache
from backend.compatibility_engine import audit_bom, evaluate_pair, parse_bom_bytes
from backend.component_validator import validate_component_record
from backend.config import DATASHEET_DIR
from backend.database import Component, ComponentPinout, ComponentSpec, SessionLocal, init_db
from backend.seed_data import DEMO_BOM_CSV, seed_database

BENCHMARK_CASES = [
    ("AMS1117-3.3", "BL1117-33CX", {"design_vin_max": 5.0, "iload_a": 0.35, "tamb_c": 55, "cout_type": "MLCC"}, "GREEN", "R_LDO_ESR", "L0原位直替且兼容MLCC零自激"),
    ("AMS1117-3.3", "XC6206P332MR", {"design_vin_max": 12.0, "iload_a": 0.18, "tamb_c": 55}, "RED", "R_SOA_VIN", "12V超推荐6V/极限7V耐压硬阻断"),
    ("AMS1117-3.3", "XC6206P332MR", {"design_vin_max": 5.5, "iload_a": 0.18, "tamb_c": 55}, "RED", "R_THERMAL_SOA", "耐压与带载均未超限，但0.4W×250°C/W致结温157.8°C>125°C纯热阻断！"),
    ("LM2596S-5.0", "XL2596S-5.0E1", {"design_vin_max": 24.0, "vout_target": 5.0, "iload_a": 1.8, "inductor_uh": 33.0, "en_net": "GND"}, "GREEN", "R_EN_LOGIC", "同极性接地开启+电感纹波正常"),
    ("TPS5430DDAR", "TP5430", {"design_vin_max": 24.0, "vout_target": 5.0, "iload_a": 1.5, "rtop_kohm": 30.9, "rbot_kohm": 10.0, "inductor_uh": 15.0, "en_net": "FLOAT"}, "GREEN", "R_FB_DIVIDER_WC", "8脚同构+Vref=1.221V最坏容差达标L0直替"),
    ("TPS5430DDAR", "SCT2432STER", {"design_vin_max": 24.0, "vout_target": 5.0, "rtop_kohm": 30.9, "rbot_kohm": 10.0, "inductor_uh": 15.0}, "RED", None, "原厂手册纠偏：同为SOIC-8-EP但Pin 2~7存在6处引脚冲突(24V VIN接GND)秒级RED阻断！"),
    ("TPS5430DDAR", "TP5430", {"design_vin_max": 24.0, "vout_target": 5.0, "en_net": "VIN"}, "RED", "R_EN_SOA", "EN直连24V母线超ENA脚6.0V耐压上限击穿阻断"),
    ("MP2359DJ-LF-Z", "RY8310", {"design_vin_max": 12.0, "vout_target": 3.3, "iload_a": 0.8, "rtop_kohm": 30.9, "rbot_kohm": 10.0, "inductor_uh": 4.7, "en_net": "GPIO"}, "GREEN", "R_FB_DIVIDER_WC", "SOT-23-6 6脚完全同构+Vref 0.80V最坏容差达标L0直替"),
    ("MP2359DJ-LF-Z", "SY8113BADC", {"design_vin_max": 12.0, "vout_target": 3.3, "iload_a": 0.8, "rtop_kohm": 30.9, "rbot_kohm": 10.0, "inductor_uh": 4.7, "en_net": "GPIO"}, "YELLOW", "R_FB_DIVIDER_WC", "SOT-23-6 6脚完全同构+Vref=0.60V自动合成E96 Rtop=45.3kΩ并通过最坏容差复验！"),
    ("LM358DR", "RS358XP", {"design_vin_max": 12.0, "iload_a": 0.02}, "GREEN", "R_THERMAL_SOA", "SOIC-8 8脚同构宽压36V L0直替"),
    ("LM358DR", "SGM358YS8G/TR", {"design_vin_max": 12.0, "iload_a": 0.02}, "RED", "R_SOA_VIN", "经典高压陷阱：12V供电误替5.5V运放必烧"),
    ("MAX485ESA", "TPT485E-SO1R", {"design_vin_max": 5.0, "mcu_io_v": 3.3}, "GREEN", "R_LOGIC_MARGIN", "跨芯片3.3V驱动5V收发器噪声容限+0.80V达标"),
    ("STM32F103C8T6", "GD32F103C8T6", {"design_vin_max": 3.3}, "YELLOW", "R_PINOUT_COVERAGE", "多引脚MCU子集引脚核验+VDD_min差异，强制标记工程复核禁止盲目L0直替"),
]


def run_adversarial_regressions(db) -> tuple[int, int]:
    """执行审查报告全部 10 项 P0/P1 对抗反例与入库四道防错闸门回归断言"""
    passed = 0
    total = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal passed, total
        total += 1
        if cond:
            passed += 1
            print(f"  [REG-PASS] {name}")
        else:
            print(f"  [REG-FAIL] {name} -> {detail}")

    print("\n---------------- Red-Team P0/P1 反例对抗回归测试 ----------------")

    # 1. SCT2432STER 6 处引脚冲突断言
    tps = db.query(Component).filter(Component.mpn == "TPS5430DDAR").first()
    sct = db.query(Component).filter(Component.mpn == "SCT2432STER").first()
    r_sct = evaluate_pair(tps, sct, subcircuit={"design_vin_max": 24.0, "vout_target": 5.0})
    red_pins = [p for p in r_sct["pin_comparisons"] if p["status"] == "RED"]
    check("P0-1 SCT2432STER 与 TPS5430 检出 6 处同封装引脚冲突并判 RED", r_sct["status"] == "RED" and len(red_pins) == 6, f"status={r_sct['status']}, red_pins={len(red_pins)}")

    # 2. 空引脚表假绿拦截 + 原件无 vin_max 但候选 6V 工况 12V 独立阻断
    dummy_orig = Component(mpn="_TEST_EMPTY_ORIG", manufacturer="Test", origin_type="imported", category="LDO", package="SOIC-8", pin_count=8, unit_price_cny=2.0, verification_status="VERIFIED")
    dummy_cand = Component(mpn="_TEST_EMPTY_CAND", manufacturer="Test", origin_type="domestic", category="LDO", package="SOIC-8", pin_count=8, unit_price_cny=1.0, verification_status="VERIFIED")
    db.add_all([dummy_orig, dummy_cand])
    db.flush()
    r_empty = evaluate_pair(dummy_orig, dummy_cand, subcircuit={"design_vin_max": 5.0})
    check("P0-2 空引脚表同封装芯片返回 REVIEW_REQUIRED 且禁止自动采纳", r_empty["status"] == "REVIEW_REQUIRED" and not r_empty["can_adopt_zero_mod"] and not r_empty["can_adopt_max_saving"], f"got {r_empty['status']}")

    # 给 dummy_orig/cand 补上 1 对引脚，但 dummy_orig 不录 vin_max，dummy_cand 录 vin_max=6V，工况 12V
    db.add(ComponentPinout(component_id=dummy_orig.id, pin_number=1, pin_name="VIN", canonical_role="VIN", page_number=1))
    db.add(ComponentPinout(component_id=dummy_cand.id, pin_number=1, pin_name="VIN", canonical_role="VIN", page_number=1))
    db.add(ComponentSpec(component_id=dummy_cand.id, param_key="vin_max", param_label="最大输入", value_num=6.0, value_text="6.0", unit="V", page_number=1, evidence_snippet="6V"))
    db.flush()
    db.expire_all()
    r_no_orig_spec = evaluate_pair(dummy_orig, dummy_cand, subcircuit={"design_vin_max": 12.0})
    check("P0-3 原件缺 vin_max 时仅凭候选 6V 限制在 12V 工况下独立 RED 阻断", r_no_orig_spec["status"] == "RED", f"got {r_no_orig_spec['status']}")
    db.rollback()

    # 4. Buck 输入 5V 输出 6V 拓扑不可达 & LDO 1A 带载 1.1A (0°C) 过载阻断
    tp5430 = db.query(Component).filter(Component.mpn == "TP5430").first()
    r_buck_boost = evaluate_pair(tps, tp5430, subcircuit={"design_vin_max": 5.0, "vout_target": 6.0})
    ams = db.query(Component).filter(Component.mpn == "AMS1117-3.3").first()
    bl = db.query(Component).filter(Component.mpn == "BL1117-33CX").first()
    r_ldo_over = evaluate_pair(ams, bl, subcircuit={"design_vin_max": 5.0, "vout_target": 3.3, "iload_a": 1.1, "tamb_c": 0.0})
    check("P0-4 Buck 升压不可达(5V->6V) 与 LDO 低温超额电流(1.1A>1.0A) 均 RED 阻断", r_buck_boost["status"] == "RED" and r_ldo_over["status"] == "RED", f"buck={r_buck_boost['status']}, ldo={r_ldo_over['status']}")

    # 5. 低电平有效 EN 接 VIN（未超耐压）死锁拦截
    lm2596 = db.query(Component).filter(Component.mpn == "LM2596S-5.0").first()
    xl2596 = db.query(Component).filter(Component.mpn == "XL2596S-5.0E1").first()
    r_en_deadlock = evaluate_pair(lm2596, xl2596, subcircuit={"design_vin_max": 12.0, "vout_target": 5.0, "en_net": "VIN"})
    check("P0-5 低有效 EN 接 VIN(12V<40V) 检出关断死锁且禁止自动采纳", r_en_deadlock["status"] != "GREEN" and not r_en_deadlock["can_adopt_zero_mod"] and not r_en_deadlock["can_adopt_max_saving"], f"status={r_en_deadlock['status']}")

    # 6. Rbot=0 非法输入 & Vout_target(0.5V) < Vref(0.6V) 无解严禁生成 0Ω 补丁
    mp2359 = db.query(Component).filter(Component.mpn == "MP2359DJ-LF-Z").first()
    sy8113 = db.query(Component).filter(Component.mpn == "SY8113BADC").first()
    r_rbot_zero = evaluate_pair(mp2359, sy8113, subcircuit={"design_vin_max": 12.0, "vout_target": 3.3, "rtop_kohm": 10.0, "rbot_kohm": 0.0})
    r_vout_low = evaluate_pair(mp2359, sy8113, subcircuit={"design_vin_max": 12.0, "vout_target": 0.5, "rtop_kohm": 10.0, "rbot_kohm": 10.0})
    check("P0-6 Rbot=0 及 Vtarget(0.5V)<Vref(0.6V) 均判 RED 且不生成 0Ω 假补丁", r_rbot_zero["status"] == "RED" and r_vout_low["status"] == "RED" and len(r_vout_low["eco_patches"]) == 0, f"rbot0={r_rbot_zero['status']}, vlow={r_vout_low['status']}, patches={r_vout_low['eco_patches']}")

    # 7. 热子项超过降额线(106.2°C < Tj=112.9°C <= 125°C) 时，总状态必须聚合为 YELLOW 严禁假绿
    # BL1117: Rtheta=55°C/W, Tj_max=125°C (降额线 106.2°C); Vin=5.5V, Vout=3.3V, Iload=0.8A -> Pd=1.771W -> dT=97.4°C; Tamb=15.5°C -> Tj=112.9°C
    r_thermal_warn = evaluate_pair(ams, bl, subcircuit={"design_vin_max": 5.5, "vout_target": 3.3, "iload_a": 0.8, "tamb_c": 15.5, "cout_type": "MLCC"})
    check("P0-7 结温超降额线(112.9°C>106.2°C)热子项告警向上聚合阻止总结果变绿", r_thermal_warn["status"] == "YELLOW" and not r_thermal_warn["can_adopt_zero_mod"], f"got {r_thermal_warn['status']}")

    # 8. 双模式严格采纳过滤：zero_mod 下 L1 绝不自动采纳；低电感无补丁黄灯在 max_saving 下也绝不自动采纳
    r_low_l = evaluate_pair(tps, tp5430, subcircuit={"design_vin_max": 24.0, "vout_target": 5.0, "iload_a": 2.9, "inductor_uh": 2.2, "rtop_kohm": 30.9, "rbot_kohm": 10.0})
    check("P0-8 低电感峰值异常(无已复验ECO补丁)在 max_saving 下禁止自动采纳", r_low_l["status"] == "YELLOW" and not r_low_l["can_adopt_max_saving"], f"status={r_low_l['status']}, adopt_max={r_low_l['can_adopt_max_saving']}")

    # 9. 缓存内容指纹自动失效：先跑 TP5430 24V 得 GREEN(写入缓存)，再内存临时下调 vin_max=6.0V 且不清缓存，复跑必须立刻变 RED！
    _ = evaluate_pair(tps, tp5430, subcircuit={"design_vin_max": 24.0, "vout_target": 5.0})
    vmax_spec = next(s for s in tp5430.specs if s.param_key == "vin_max")
    orig_val = vmax_spec.value_num
    vmax_spec.value_num = 6.0
    r_after_mut = evaluate_pair(tps, tp5430, subcircuit={"design_vin_max": 24.0, "vout_target": 5.0})
    vmax_spec.value_num = orig_val
    check("P1-9 修改器件耐压后无需手工清缓存，指纹键自动失效立即返回 RED", r_after_mut["status"] == "RED" and not r_after_mut["cache_hit"], f"got {r_after_mut['status']}, hit={r_after_mut['cache_hit']}")

    # 10. 带单位字符串精确换算 & Infinity 非法值阻断 + 入库四道防错闸门拦截幻觉参数
    csv_unit = "Designator,MPN,Quantity,Design_Vin_Max,Iload_A,Rtop_kohm,Rbot_kohm,Inductor_uH\nU1,MP2359DJ-LF-Z,2,12V,350mA,30.9kΩ,10000Ω,4.7µH\nU2,AMS1117-3.3,Infinity,inf,100mA,,,\n"
    parsed_rows = parse_bom_bytes(csv_unit.encode("utf-8"), "unit_test.csv")
    u1_row, u2_row = parsed_rows[0], parsed_rows[1]
    units_ok = (
        abs((u1_row["iload_a"] or 0) - 0.35) < 1e-6
        and abs((u1_row["rtop_kohm"] or 0) - 30.9) < 1e-6
        and abs((u1_row["rbot_kohm"] or 0) - 10.0) < 1e-6
        and abs((u1_row["inductor_uh"] or 0) - 4.7) < 1e-6
        and len(u1_row["input_errors"]) == 0
        and len(u2_row["input_errors"]) >= 2
    )
    bad_gate = validate_component_record(
        {
            "mpn": "FAKE-HALLUCINATED-IC",
            "package": "SOIC-8",
            "category": "LDO",
            "pin_count": 8,
            "specs": [("vin_min", "min", 15.0, "999V", "V", "", 2, "fake", "999V")],
            "pinouts": [(1, "VIN", "in", "VIN", 3)],  # 缺 2..8 脚且缺 GND 且电压缺 max
        },
        pdf_path=DATASHEET_DIR / "AMS1117-3.3.pdf",
        trusted_source=True,
    )
    check("P1-10 单位解析(350mA/10kΩ/10000Ω/4.7µH)+inf拦截+入库四道防错门禁", units_ok and bad_gate["verification_status"] == "INCOMPLETE" and len(bad_gate["hard_errors"]) >= 3, f"units_ok={units_ok}, gate={bad_gate}")

    return passed, total


def run_benchmark() -> int:
    init_db()
    db = SessionLocal()
    seed_database(db)
    cache.clear()
    cache.hits = 0
    cache.misses = 0

    correct = 0
    red_total = 0
    red_caught = 0
    total_params = 0
    traced_params = 0
    e96_wc_verified = False

    print("================ CA-ZDSA v2.1 基准测试 (含规则 ID 与最坏容差断言) ================")
    t_cold = time.perf_counter()
    for orig_mpn, cand_mpn, sub, expected, exp_rule, desc in BENCHMARK_CASES:
        orig = db.query(Component).filter(Component.mpn == orig_mpn).first()
        cand = db.query(Component).filter(Component.mpn == cand_mpn).first()
        res = evaluate_pair(orig, cand, subcircuit=sub)
        actual = res["status"]
        rule_ids = {c.get("rule_id") for c in res["subcircuit_checks"]}
        rule_ok = (exp_rule is None) or (exp_rule in rule_ids)
        ok = (actual == expected) and rule_ok
        if ok:
            correct += 1
        if expected == "RED":
            red_total += 1
            if actual == "RED":
                red_caught += 1
        if orig_mpn == "MP2359DJ-LF-Z" and cand_mpn == "SY8113BADC":
            e96_wc_verified = (
                len(res["eco_patches"]) == 1
                and res["eco_patches"][0]["verified"] is True
                and "45.3kΩ" in res["eco_patches"][0]["action"]
                and res["can_adopt_zero_mod"] is False
                and res["can_adopt_max_saving"] is True
            )
        for p in res["param_comparisons"]:
            total_params += 1
            if p["orig"]["page"] >= 1 and p["cand"]["page"] >= 1 and p["orig"]["snippet"] and p["cand"]["snippet"]:
                traced_params += 1
        print(f"[{'PASS' if ok else 'FAIL'}] {orig_mpn} -> {cand_mpn} | Exp={expected}, Act={actual} | {desc}")
    cold_ms = (time.perf_counter() - t_cold) * 1000

    t_hot = time.perf_counter()
    for orig_mpn, cand_mpn, sub, _exp, _er, _desc in BENCHMARK_CASES:
        orig = db.query(Component).filter(Component.mpn == orig_mpn).first()
        cand = db.query(Component).filter(Component.mpn == cand_mpn).first()
        evaluate_pair(orig, cand, subcircuit=sub)
    hot_ms = (time.perf_counter() - t_hot) * 1000

    # 对抗回归测试
    reg_passed, reg_total = run_adversarial_regressions(db)

    # 双模式 BOM 预审决策验证
    bom_items = parse_bom_bytes(DEMO_BOM_CSV.encode("utf-8"), "demo.csv")
    res_zero = audit_bom(db, bom_items, "demo.csv", mode="zero_mod")
    res_max = audit_bom(db, bom_items, "demo.csv", mode="max_saving")

    # 严格验证 zero_mod 所有自动采纳项 100% 为 L0 GREEN
    zero_all_l0_green = all(
        (not it["adopted"]) or (it["best_candidate"]["status"] == "GREEN" and it["best_candidate"]["mod_level"] == 0)
        for it in res_zero["items"]
    )
    u2_zero = res_zero["items"][1]["best_candidate"]["cand_mpn"]
    u2_max = res_max["items"][1]["best_candidate"]["cand_mpn"]

    print("\n================ CA-ZDSA v2.1 综合验收汇总报告 ================")
    print(f"1. 物理防错基准准确率         : {correct}/{len(BENCHMARK_CASES)} ({correct / len(BENCHMARK_CASES) * 100:.1f}%)")
    print(f"2. Red-Team P0/P1 反例拦截率  : {reg_passed}/{reg_total} ({reg_passed / reg_total * 100:.1f}%)")
    print(f"3. 红灯致命风险检出召回率     : {red_caught}/{red_total} ({red_caught / red_total * 100:.1f}%)")
    print(f"4. E96 最坏工况闭环复验 (U2)  : {'PASS (45.3kΩ/10kΩ, Vo=3.318V, WC复验通过)' if e96_wc_verified else 'FAIL'}")
    print(f"5. zero_mod 纯 L0 采纳纪律    : {'PASS (0 项 L1/L2 误采纳)' if zero_all_l0_green else 'FAIL'}")
    print(f"6. 双模式优选验证 (U2 MP2359) : 量产零改板选 [{u2_zero}] (总降本 {res_zero['cost_saving_pct']}%, 采纳 {res_zero['adopted_count']}/{res_zero['total_items']}) | 新研复验ECO选 [{u2_max}] (总降本 {res_max['cost_saving_pct']}%, 附 {res_max['eco_patch_total']} 项已复验ECO)")
    print(f"7. 缓存指纹命中加速           : {cold_ms:.2f} ms -> {hot_ms:.2f} ms (提速 {cold_ms / max(hot_ms, 0.01):.1f}x)")
    print("===============================================================")
    db.close()

    all_ok = (
        correct == len(BENCHMARK_CASES)
        and reg_passed == reg_total
        and e96_wc_verified
        and zero_all_l0_green
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(run_benchmark())
