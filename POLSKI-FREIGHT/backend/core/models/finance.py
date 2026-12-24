import datetime as dt
import enum
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.core.models.base import Entity, choice
from backend.core.models.identity import AccountType, Company


class InvoiceStatus(enum.StrEnum):
    issued = "issued"
    partially_paid = "partially_paid"
    paid = "paid"
    cancelled = "cancelled"


class PaymentStatus(enum.StrEnum):
    unmatched = "unmatched"
    matched = "matched"


class ExpenseCategory(enum.StrEnum):
    carrier_payment = "carrier_payment"
    fuel = "fuel"
    toll = "toll"
    driver = "driver"
    vehicle = "vehicle"
    insurance = "insurance"
    warehouse = "warehouse"
    loading = "loading"
    unloading = "unloading"
    customs = "customs"
    administration = "administration"
    other = "other"


class RevenueStream(enum.StrEnum):
    booking_commission = "booking_commission"
    carrier_subscription = "carrier_subscription"
    shipper_subscription = "shipper_subscription"
    premium_listing = "premium_listing"
    enterprise_account = "enterprise_account"
    fleet_subscription = "fleet_subscription"
    tracking_service = "tracking_service"
    analytics_subscription = "analytics_subscription"
    api_access = "api_access"


class Invoice(Entity):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("issuer_id", "number"),
        Index(
            "uq_invoice_shipment_pair",
            "shipment_id",
            "issuer_id",
            "recipient_id",
            unique=True,
            postgresql_where=text("shipment_id IS NOT NULL AND status <> 'cancelled'"),
        ),
        CheckConstraint("paid >= 0 AND paid <= gross", name="paid_within_gross"),
    )
    number: Mapped[str] = mapped_column(String(40))
    issuer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"), index=True)
    issued_on: Mapped[dt.date]
    service_date: Mapped[dt.date]
    due_on: Mapped[dt.date] = mapped_column(index=True)
    currency: Mapped[str] = mapped_column(String(3))
    net: Mapped[Decimal]
    vat: Mapped[Decimal]
    gross: Mapped[Decimal]
    paid: Mapped[Decimal] = mapped_column(default=Decimal(0))
    tax_code: Mapped[str] = mapped_column(String(32))
    status: Mapped[InvoiceStatus] = mapped_column(choice(InvoiceStatus), default=InvoiceStatus.issued, index=True)
    factoring_ref: Mapped[str | None] = mapped_column(String(64))
    issuer: Mapped[Company] = relationship(foreign_keys=[issuer_id], lazy="joined")
    recipient: Mapped[Company] = relationship(foreign_keys=[recipient_id], lazy="joined")
    lines: Mapped[list["InvoiceLine"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class InvoiceLine(Entity):
    __tablename__ = "invoice_lines"
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    description: Mapped[str] = mapped_column(String(300))
    net: Mapped[Decimal]
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    vat: Mapped[Decimal]


class Payment(Entity):
    """A receipt recorded by the invoice issuer, or imported from its bank statement."""

    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("company_id", "external_ref"), CheckConstraint("amount > 0", name="positive"))
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invoices.id"), index=True)
    amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    received_on: Mapped[dt.date]
    title: Mapped[str | None] = mapped_column(String(300))
    external_ref: Mapped[str] = mapped_column(String(80))
    source: Mapped[str] = mapped_column(String(24), default="manual")
    status: Mapped[PaymentStatus] = mapped_column(choice(PaymentStatus), default=PaymentStatus.unmatched)


class Expense(Entity):
    __tablename__ = "expenses"
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shipments.id"), index=True)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vehicles.id"), index=True)
    category: Mapped[ExpenseCategory] = mapped_column(choice(ExpenseCategory))
    amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    incurred_on: Mapped[dt.date] = mapped_column(index=True)
    litres: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    description: Mapped[str | None] = mapped_column(String(300))


class FeeRule(Entity):
    """Platform price list. The most specific active rule wins."""

    __tablename__ = "fee_rules"
    __table_args__ = (UniqueConstraint("stream", "account_type", "category"),)
    stream: Mapped[RevenueStream] = mapped_column(choice(RevenueStream))
    account_type: Mapped[AccountType | None] = mapped_column(choice(AccountType))
    # Transaction category for commissions: "domestic", "international" or null for any.
    category: Mapped[str | None] = mapped_column(String(32))
    percent: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=Decimal(0))
    flat_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    currency: Mapped[str] = mapped_column(String(3), default="EUR")


class MarketplaceFee(Entity):
    __tablename__ = "marketplace_fees"
    stream: Mapped[RevenueStream] = mapped_column(choice(RevenueStream), index=True)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    contract_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("freight_contracts.id"), unique=True)
    base_amount: Mapped[Decimal]
    percent: Mapped[Decimal] = mapped_column(Numeric(6, 3))
    amount: Mapped[Decimal]
    currency: Mapped[str] = mapped_column(String(3))
    # Accrued when a contract is concluded, earned when the shipment completes.
    earned_on: Mapped[dt.date | None]
    reversed: Mapped[bool] = mapped_column(default=False)


class TaxRule(Entity):
    """Configurable VAT treatment. Rates need confirmation by a tax adviser before use."""

    __tablename__ = "tax_rules"
    code: Mapped[str] = mapped_column(String(32), unique=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    note_pl: Mapped[str] = mapped_column(String(300))
    note_en: Mapped[str] = mapped_column(String(300))


class AuditLog(Entity):
    """Append-only (enforced by a database trigger)."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_entity", "entity", "entity_id"),)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    company_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("companies.id"), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(40))
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    ip: Mapped[str | None] = mapped_column(String(45))


class Notification(Entity):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_unsent", "created_at", postgresql_where=text("sent_at IS NULL")),)
    company_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(48))
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    note: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[dt.datetime | None]
    read_at: Mapped[dt.datetime | None]
