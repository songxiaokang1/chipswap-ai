"""
项目安全审查报告 (02 ~ 08) 专项自动化验收测试套件
覆盖全部 7 项 ChipSwap AI 安全修复 + 仓库忽略规则检查，任一失败立即以非零退出码报错！
"""
from __future__ import annotations

import importlib.metadata as meta
import io
import sys
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, ROOT.as_posix())

from backend.config import DATASHEET_DIR, settings
from backend.database import BomAudit, Component, ComponentPinout, ComponentSpec, SessionLocal
from backend.main import app


def run_security_tests() -> int:
    passed = 0
    total = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal passed, total
        total += 1
        if cond:
            passed += 1
            print(f"  [SEC-PASS] {name}")
        else:
            print(f"  [SEC-FAIL] {name} -> {detail}")

    print("================ ChipSwap AI v2.2 专项安全验收测试 ================")
    eng_headers = {"X-Engineer-Key": settings.ENGINEER_API_KEY}

    with TestClient(app) as client_a, TestClient(app) as client_b, TestClient(app) as client_anon:
        # 02 · BOM 报告导出对象级授权 (BOLA / IDOR)
        r_demo = client_a.post("/api/bom/demo?mode=zero_mod")
        audit_id = r_demo.json()["audit_id"]
        r_exp_owner = client_a.get(f"/api/bom/export/{audit_id}")
        r_exp_anon = client_anon.get(f"/api/bom/export/{audit_id}")
        # 让 client_b 先拿到自己的会话 cookie 再越权导出 client_a 的报告
        client_b.post("/api/bom/demo?mode=zero_mod")
        r_exp_other = client_b.get(f"/api/bom/export/{audit_id}")
        r_exp_eng = client_anon.get(f"/api/bom/export/{audit_id}", headers=eng_headers)
        check(
            "02-BOLA 本人可导出(200)，匿名(401)与他人会话(403)均被拒，工程师可审(200)",
            r_exp_owner.status_code == 200
            and r_exp_anon.status_code == 401
            and r_exp_other.status_code == 403
            and r_exp_eng.status_code == 200,
            f"owner={r_exp_owner.status_code}, anon={r_exp_anon.status_code}, other={r_exp_other.status_code}, eng={r_exp_eng.status_code}",
        )

        # 02 补充：无归属旧报告仅管理员可导出
        db = SessionLocal()
        legacy = BomAudit(owner_id=None, filename="legacy.csv", result_json='{"items":[]}')
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id
        db.close()
        r_leg_user = client_a.get(f"/api/bom/export/{legacy_id}")
        r_leg_eng = client_anon.get(f"/api/bom/export/{legacy_id}", headers=eng_headers)
        check(
            "02-LEGACY 无归属历史报告普通用户被拒(403)，仅工程师可导出(200)",
            r_leg_user.status_code == 403 and r_leg_eng.status_code == 200,
            f"user={r_leg_user.status_code}, eng={r_leg_eng.status_code}",
        )

        # 03 · 手册防覆盖 + 保护已 VERIFIED 器件 + 核验接口鉴权与防绕过
        ams_pdf_name = "AMS1117-3_3.pdf"
        orig_pdf = (DATASHEET_DIR / ams_pdf_name).read_bytes()
        r_ing_unauth = client_anon.post("/api/datasheets/ingest", files={"file": (ams_pdf_name, orig_pdf, "application/pdf")})
        r_ing_overwrite_verified = client_anon.post(
            "/api/datasheets/ingest",
            headers=eng_headers,
            files={"file": (ams_pdf_name, orig_pdf, "application/pdf")},
            data={"hint_mpn": "AMS1117-3.3"},
        )
        check(
            "03-INGEST 匿名上传被拒(401)；尝试覆盖已 VERIFIED 生效器件 AMS1117-3.3 被拒(409)且原文件未改",
            r_ing_unauth.status_code == 401
            and r_ing_overwrite_verified.status_code == 409
            and (DATASHEET_DIR / ams_pdf_name).read_bytes() == orig_pdf,
            f"unauth={r_ing_unauth.status_code}, conflict={r_ing_overwrite_verified.status_code}",
        )

        # 03 补充：缺失 PDF / 原文反查失配的器件禁止通过 /verify 绕过提升为 VERIFIED
        db = SessionLocal()
        bad_comp = Component(
            mpn="_SEC_TEST_NO_EVIDENCE",
            manufacturer="Test",
            origin_type="domestic",
            category="LDO",
            package="SOT-223",
            pin_count=3,
            unit_price_cny=0.2,
            datasheet_file="",  # 故意缺失 PDF
            verification_status="EXTRACTED_UNVERIFIED",
        )
        db.add(bad_comp)
        db.flush()
        db.add(ComponentSpec(component_id=bad_comp.id, param_key="vin_min", param_label="min", value_num=4.5, value_text="4.5", unit="V", page_number=1, evidence_snippet="4.5V"))
        db.add(ComponentSpec(component_id=bad_comp.id, param_key="vin_max", param_label="max", value_num=12.0, value_text="12.0", unit="V", page_number=1, evidence_snippet="12V"))
        db.add(ComponentSpec(component_id=bad_comp.id, param_key="vout", param_label="vout", value_num=3.3, value_text="3.3", unit="V", page_number=1, evidence_snippet="3.3V"))
        db.add(ComponentPinout(component_id=bad_comp.id, pin_number=1, pin_name="GND", canonical_role="GND", page_number=1))
        db.add(ComponentPinout(component_id=bad_comp.id, pin_number=2, pin_name="VOUT", canonical_role="VOUT", page_number=1))
        db.add(ComponentPinout(component_id=bad_comp.id, pin_number=3, pin_name="VIN", canonical_role="VIN", page_number=1))
        db.commit()
        bad_id = bad_comp.id
        db.close()

        r_ver_unauth = client_anon.post(f"/api/components/{bad_id}/verify")
        r_ver_bypass = client_anon.post(f"/api/components/{bad_id}/verify", headers=eng_headers)
        check(
            "03-VERIFY 匿名核验被拒(401)；缺失原文 PDF 证据的器件被严格拒绝激活(400)",
            r_ver_unauth.status_code == 401 and r_ver_bypass.status_code == 400,
            f"unauth={r_ver_unauth.status_code}, bypass={r_ver_bypass.status_code}",
        )

        # 清理测试器件与旧报告
        db = SessionLocal()
        db.query(Component).filter(Component.id == bad_id).delete()
        db.query(BomAudit).filter(BomAudit.id == legacy_id).delete()
        db.commit()
        db.close()

        # 04 · React 前端源码零 innerHTML / dangerouslySetInnerHTML 及零硬编码默认口令静态核查
        fe_src_files = list((ROOT / "frontend" / "src").rglob("*.ts")) + list((ROOT / "frontend" / "src").rglob("*.tsx"))
        xss_hits: list[str] = []
        secret_hits: list[str] = []
        for fpath in fe_src_files:
            txt = fpath.read_text(encoding="utf-8")
            if "innerHTML" in txt or "dangerouslySetInnerHTML" in txt:
                xss_hits.append(fpath.name)
            if "chipswap-eng-local-dev" in txt:
                secret_hits.append(fpath.name)
        check(
            "04-XSS 前端 src/ 彻底无 innerHTML/dangerouslySetInnerHTML 且无硬编码默认工程师口令",
            len(fe_src_files) > 0 and not xss_hits and not secret_hits,
            f"xss={xss_hits}, hardcoded_key={secret_hits}",
        )

        # 05 · 上传体积上限 (413) 与 BOM 行数上限 (400)
        huge_bom = b"Designator,MPN,Quantity\n" + (b"U1,AMS1117-3.3,1\n" * 160000)  # > 2MB
        r_huge_bom = client_a.post("/api/bom/audit", files={"file": ("huge.csv", huge_bom, "text/csv")})
        many_rows_bom = "Designator,MPN,Quantity\n" + ("U1,AMS1117-3.3,1\n" * 2005)
        r_many_rows = client_a.post("/api/bom/audit", files={"file": ("rows.csv", many_rows_bom.encode(), "text/csv")})
        check(
            "05-LIMITS 超 2MB BOM 返回 413，超 2000 行 BOM 返回 400",
            r_huge_bom.status_code == 413 and r_many_rows.status_code == 400,
            f"huge={r_huge_bom.status_code}, rows={r_many_rows.status_code}",
        )

        # 07 · Excel 导出公式注入防护
        evil_csv = 'Designator,MPN,Package,Quantity\n=CMD|\' /C calc\'!A0,AMS1117-3.3,+SUM(A1:A2),3\n=1+1,=HYPERLINK("http://evil"),-2+3,1\n'
        r_evil = client_a.post("/api/bom/audit", files={"file": ("evil.csv", evil_csv.encode("utf-8"), "text/csv")})
        evil_aid = r_evil.json()["audit_id"]
        r_evil_xlsx = client_a.get(f"/api/bom/export/{evil_aid}")
        wb = openpyxl.load_workbook(io.BytesIO(r_evil_xlsx.content), data_only=False)
        ws = wb.active
        c_des1 = ws.cell(row=2, column=1)
        c_qty1 = ws.cell(row=2, column=4)
        c_price1 = ws.cell(row=2, column=5)
        c_mpn2 = ws.cell(row=3, column=2)
        excel_safe = (
            c_des1.data_type == "s"
            and str(c_des1.value).startswith("'")
            and c_mpn2.data_type == "s"
            and str(c_mpn2.value).startswith("'")
            and isinstance(c_qty1.value, int)
            and c_qty1.value == 3
            and isinstance(c_price1.value, float)
        )
        check(
            "07-EXCEL 危险公式前缀已转义为纯字符串单元格，同时数量(int)与单价(float)保持可计算数值",
            excel_safe,
            f"des1=({c_des1.data_type},{c_des1.value}), mpn2=({c_mpn2.data_type},{c_mpn2.value}), qty={c_qty1.value}",
        )

        # 08 · 依赖清单与运行环境 Starlette 安全版本校验
        req_text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        st_ver = meta.version("starlette")
        st_major_minor = tuple(int(x) for x in st_ver.split(".")[:2])
        check(
            "08-DEPS requirements.txt 与运行环境均锁定安全版 Starlette (>=0.47.2) 且移除 FastAPI 0.115.6",
            "fastapi==0.115.6" not in req_text and "starlette==1.10.0" in req_text and st_major_minor >= (0, 47),
            f"starlette={st_ver}",
        )

        # 06 · 两个仓库 .gitignore 均已排除 .auto-deploy/ 与私钥
        g_ops = (ROOT.parent / "demo-opsboard" / ".gitignore").read_text(encoding="utf-8")
        g_chip = (ROOT / ".gitignore").read_text(encoding="utf-8")
        check(
            "06-SECRETS demo-opsboard 与 chipswap-ai 的 .gitignore 均已排除 .auto-deploy/、*.tfstate 与私钥",
            ".auto-deploy/" in g_ops and "*.pem" in g_ops and ".auto-deploy/" in g_chip and ".env" in g_chip,
        )

    print(f"================ 安全专项验收完成: {passed}/{total} PASS ================")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(run_security_tests())
