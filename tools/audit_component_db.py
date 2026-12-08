"""
全库元器件数据完整性与 PDF 原文双向反查审计工具
用途：后期每当队友新增或批量导入任何芯片后，运行本脚本一键扫描 RDS/SQLite 全库，
确保 0 物理单调性冲突、0 封装引脚缺漏（8脚及以下 100% 录齐，多引脚显式标记 partial_pinout）、100% 原文页码可反查。
存在任何硬错误时以非零退出码 (exit 1) 阻断发布！
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, ROOT.as_posix())

from backend.component_validator import validate_component_record
from backend.config import DATASHEET_DIR
from backend.database import Component, SessionLocal, init_db
from backend.seed_data import seed_database


def main() -> int:
    init_db()
    db = SessionLocal()
    seed_database(db)

    comps = db.query(Component).order_by(Component.category, Component.mpn).all()
    if not comps:
        print("[FAIL] 数据库中没有任何元器件记录！")
        db.close()
        return 1

    hard_fail_count = 0
    unverified_mismatch_count = 0

    print(f"================ 元器件知识库全量防错体检 (共 {len(comps)} 颗) ================")
    for c in comps:
        rec = {
            "mpn": c.mpn,
            "package": c.package,
            "category": c.category,
            "pin_count": c.pin_count,
            "specs": [
                {
                    "param_key": s.param_key,
                    "value_num": s.value_num,
                    "value_text": s.value_text,
                    "page_number": s.page_number,
                    "highlight_keyword": s.highlight_keyword,
                }
                for s in c.specs
            ],
            "pinouts": [
                {
                    "pin_number": p.pin_number,
                    "pin_name": p.pin_name,
                    "canonical_role": p.canonical_role,
                    "page_number": p.page_number,
                }
                for p in c.pinouts
            ],
        }
        pdf_path = DATASHEET_DIR / c.datasheet_file if c.datasheet_file else None
        gate = validate_component_record(rec, pdf_path=pdf_path, trusted_source=(c.verification_status == "VERIFIED"))

        if gate["hard_errors"]:
            hard_fail_count += 1
            print(f"[FAIL] {c.mpn:16s} ({c.package:10s}) | 硬错误: {gate['hard_errors']}")
        elif c.verification_status == "VERIFIED" and gate["verification_status"] != "VERIFIED":
            unverified_mismatch_count += 1
            print(f"[FAIL] {c.mpn:16s} ({c.package:10s}) | 声明 VERIFIED 但原文反查未通过: {gate['warnings']}")
        else:
            pin_tag = "PARTIAL_PINOUT" if gate["partial_pinout"] else f"FULL_{c.pin_count}P"
            print(f"[PASS] {c.mpn:16s} ({c.package:10s}) | {c.verification_status:10s} | {pin_tag:14s} | {len(c.specs)} 参数已原文反查")

    db.close()
    print("==========================================================================")
    if hard_fail_count > 0 or unverified_mismatch_count > 0:
        print(f"审计未通过：发现 {hard_fail_count} 颗硬错误器件，{unverified_mismatch_count} 颗原文反查失配器件！")
        return 1

    print(f"审计 100% 通过：全部 {len(comps)} 颗器件均通过封装引脚完整性、物理单调性与 PDF 原文双向反查！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
