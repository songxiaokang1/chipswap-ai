from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    text,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from backend.config import settings

connect_args = {"check_same_thread": False} if settings.DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(settings.DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Component(Base):
    """芯片/元器件主表（含入库防错核验门禁状态与全引脚完整性标识）"""
    __tablename__ = "components"

    id = Column(Integer, primary_key=True, index=True)
    mpn = Column(String(128), unique=True, nullable=False, index=True)
    manufacturer = Column(String(128), nullable=False)
    origin_type = Column(String(16), nullable=False, default="imported")  # imported | domestic
    category = Column(String(64), nullable=False, index=True)
    package = Column(String(64), nullable=False)
    pin_count = Column(Integer, nullable=False, default=0)
    unit_price_cny = Column(Float, nullable=False, default=0.0)
    lifecycle = Column(String(32), nullable=False, default="Active")
    description = Column(Text, default="")
    datasheet_file = Column(String(256), default="")
    datasheet_pages = Column(Integer, default=1)

    # 数据治理与入库防错闸门字段（v2.1/v2.2）
    verification_status = Column(String(32), nullable=False, default="EXTRACTED_UNVERIFIED")
    partial_pinout = Column(Boolean, nullable=False, default=False)
    integrity_notes = Column(Text, default="")
    verified_by = Column(String(64), default="")
    verified_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    specs = relationship("ComponentSpec", back_populates="component", cascade="all, delete-orphan")
    pinouts = relationship("ComponentPinout", back_populates="component", cascade="all, delete-orphan")


class ComponentSpec(Base):
    """归一化电气参数与 Datasheet 原文页码溯源表（显式隔离 RECOMMENDED 与 ABS_MAX）"""
    __tablename__ = "component_specs"

    id = Column(Integer, primary_key=True, index=True)
    component_id = Column(Integer, ForeignKey("components.id", ondelete="CASCADE"), nullable=False, index=True)
    param_key = Column(String(64), nullable=False, index=True)
    param_label = Column(String(128), nullable=False)
    rating_type = Column(String(24), nullable=False, default="RECOMMENDED")  # RECOMMENDED | ABS_MAX | TYPICAL
    value_num = Column(Float, nullable=True)
    value_text = Column(String(128), nullable=False)
    unit = Column(String(32), default="")
    test_condition = Column(String(256), default="")
    page_number = Column(Integer, nullable=False, default=1)
    evidence_snippet = Column(Text, nullable=False, default="")
    highlight_keyword = Column(String(128), default="")

    component = relationship("Component", back_populates="specs")


class ComponentPinout(Base):
    """封装引脚定义表"""
    __tablename__ = "component_pinouts"

    id = Column(Integer, primary_key=True, index=True)
    component_id = Column(Integer, ForeignKey("components.id", ondelete="CASCADE"), nullable=False, index=True)
    pin_number = Column(Integer, nullable=False)
    pin_name = Column(String(64), nullable=False)
    pin_function = Column(String(256), default="")
    canonical_role = Column(String(64), nullable=False)
    page_number = Column(Integer, nullable=False, default=1)

    component = relationship("Component", back_populates="pinouts")


class BomAudit(Base):
    """BOM 审查与国产化替代历史记录表"""
    __tablename__ = "bom_audits"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(String(64), nullable=True, index=True)  # 报告归属会话/用户 ID（对象级授权）
    filename = Column(String(256), nullable=False)
    total_items = Column(Integer, default=0)
    green_count = Column(Integer, default=0)
    yellow_count = Column(Integer, default=0)
    red_count = Column(Integer, default=0)
    unmatched_count = Column(Integer, default=0)
    cost_before_cny = Column(Float, default=0.0)
    cost_after_cny = Column(Float, default=0.0)
    cost_saving_pct = Column(Float, default=0.0)
    result_json = Column(Text().with_variant(LONGTEXT(), "mysql"), nullable=False)
    used_maas = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    # F06：针对存量 MySQL RDS 数据库执行幂等列容量升级（TEXT -> LONGTEXT），避免 >64KiB 报告写入截断或失败
    if engine.dialect.name == "mysql":
        with engine.begin() as conn:
            col_type = conn.execute(
                text(
                    "SELECT DATA_TYPE FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'bom_audits' AND COLUMN_NAME = 'result_json'"
                )
            ).scalar()
            if col_type and str(col_type).lower() != "longtext":
                conn.execute(text("ALTER TABLE bom_audits MODIFY COLUMN result_json LONGTEXT NOT NULL"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
