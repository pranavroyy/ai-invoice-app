from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class InvoiceORM(Base):
    """Persistent invoice record storing upload metadata, extracted header/totals, and state."""

    __tablename__ = "invoices"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_type: Mapped[str] = mapped_column(String(16), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    upload_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    processing_status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="Uploaded", index=True
    )

    vendor_name: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    vendor_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    vendor_tax_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_number: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(32), nullable=True)
    purchase_order_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    tax_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    discount_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    shipping_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    grand_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    verification_status: Mapped[str | None] = mapped_column(
        String(50), nullable=True, index=True
    )

    text_extraction_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    data_extraction_meta_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_meta_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_meta_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    line_items: Mapped[list["LineItemORM"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        order_by="LineItemORM.position",
    )
    verification_results: Mapped[list["VerificationResultORM"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        order_by="VerificationResultORM.id",
    )
    review_history: Mapped[list["ReviewHistoryORM"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        order_by="ReviewHistoryORM.id",
    )


class LineItemORM(Base):
    """Persistent invoice line item linked to an invoice."""

    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    line_total: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)

    invoice: Mapped[InvoiceORM] = relationship(back_populates="line_items")


class VerificationResultORM(Base):
    """Persistent deterministic check result linked to an invoice."""

    __tablename__ = "verification_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    check_name: Mapped[str] = mapped_column(String(100), nullable=False)
    result: Mapped[str] = mapped_column(String(32), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    invoice: Mapped[InvoiceORM] = relationship(back_populates="verification_results")


class ReviewHistoryORM(Base):
    """Append-only audit log of human edits, verification runs, and review decisions."""

    __tablename__ = "review_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    changed_field: Mapped[str | None] = mapped_column(String(128), nullable=True)
    previous_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reviewer_identifier: Mapped[str] = mapped_column(String(255), nullable=False)

    invoice: Mapped[InvoiceORM] = relationship(back_populates="review_history")
