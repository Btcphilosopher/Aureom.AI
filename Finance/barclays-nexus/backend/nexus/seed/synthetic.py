"""Deterministic synthetic development dataset.

Everything is created through the real service layer with a frozen, backdated clock, so the data carries a
consistent event history, approval trail and audit chain — exactly as if people had worked the deals over the
past year. Dates are relative to the day the seed runs.

All entities are fictional (``is_synthetic = true``; LEIs use the reserved-looking ``SYNT`` prefix and carry valid
ISO 17442 check digits). Economic terms deliberately contain **no price levels**: prices come from the Phase 3
pricing engine, and nothing here should be mistaken for market data.

Refuses to run outside development/test.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.modules.crm import policy as crm_policy
from nexus.modules.crm import service as crm
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal import service as deals
from nexus.modules.deal.models import Transaction
from nexus.platform import bootstrap
from nexus.platform.audit import service as audit
from nexus.platform.events.models import OutboxEvent
from nexus.platform.iam import security
from nexus.platform.iam import service as iam
from nexus.platform.iam.models import User, UserRole
from nexus.platform.notifications.models import Notification
from nexus.platform.refdata.models import Desk, FxReferenceRate
from nexus.platform.workflow import service as workflow
from nexus.platform.workflow.models import ApprovalRequest

DEFAULT_PASSWORD = "Nexus-Demo-2026!"

# username, full name, job title, roles, desk code
USERS: list[tuple[str, str, str, tuple[str, ...], str | None]] = [
    ("r.okafor", "Ruth Okafor", "Head of Global Markets", ("EXECUTIVE",), None),
    ("j.whitmore", "James Whitmore", "Director, Corporate Coverage", ("RELATIONSHIP_MANAGER",), "COV-LDN"),
    ("p.sharma", "Priya Sharma", "Director, FI Coverage", ("RELATIONSHIP_MANAGER",), "COV-LDN"),
    ("d.laurent", "Delphine Laurent", "Commodity Derivatives Sales", ("SALES",), "COMM-LDN"),
    ("a.novak", "Anton Novak", "Head of Structuring", ("STRUCTURER",), "SOL-LDN"),
    ("k.tanaka", "Kenji Tanaka", "Quantitative Analyst", ("QUANT",), "SOL-LDN"),
    ("l.fischer", "Lena Fischer", "Commodities Trader", ("TRADER",), "COMM-LDN"),
    ("o.mensah", "Oliver Mensah", "Rates Trader", ("TRADER",), "RATES-LDN"),
    ("f.castillo", "Felipe Castillo", "FX Trader", ("TRADER",), "FX-LDN"),
    ("m.chen", "Mei Chen", "Equity Derivatives Trader", ("TRADER",), "EQD-LDN"),
    ("b.hartley", "Ben Hartley", "Credit Trader", ("TRADER",), "CRD-LDN"),
    ("i.romano", "Isabella Romano", "Structured Products Trader", ("TRADER",), "SOL-LDN"),
    ("s.reyes", "Sofia Reyes", "Market Risk Officer", ("RISK_OFFICER",), None),
    ("h.brandt", "Henrik Brandt", "Credit Risk Officer", ("CREDIT_OFFICER",), None),
    ("c.adeyemi", "Chidi Adeyemi", "Legal Counsel, Derivatives", ("LEGAL_COUNSEL",), None),
    ("e.walsh", "Eleanor Walsh", "Compliance Officer", ("COMPLIANCE_OFFICER",), None),
    ("g.moreau", "Gabriel Moreau", "Derivatives Operations", ("OPERATIONS",), None),
    ("n.kowalski", "Natalia Kowalski", "Internal Audit", ("AUDITOR",), None),
]
ADMIN = ("m.ellis", "Morgan Ellis", "Access Administration")


@dataclass(frozen=True)
class ClientSpec:
    short: str
    legal_name: str
    country: str
    sector: str
    client_type: str
    rating: str
    risk: str
    rm: str
    status: str = "ACTIVE"  # final status
    kyc: str = "APPROVED"  # final KYC status
    review_due_days: int = 300
    restricted: bool = False


CLIENTS: list[ClientSpec] = [
    ClientSpec("NORTHMOOR", "Northmoor Utilities Group plc", "GB", "Electric Utilities", "CORPORATE", "A-", "LOW", "j.whitmore"),
    ClientSpec("CALDERBROOK", "Calderbrook Logistics plc", "GB", "Transportation & Logistics", "CORPORATE", "BBB", "MEDIUM", "j.whitmore"),
    ClientSpec("ALDWYCH", "Aldwych Pension Trustees Ltd", "GB", "Pension Funds", "PENSION_SCHEME", "AA-", "LOW", "p.sharma"),
    ClientSpec("PEMBERTON", "Pemberton Shipping AS", "NO", "Shipping", "CORPORATE", "BB+", "HIGH", "j.whitmore"),
    ClientSpec("RHENVALE", "Rhenvale Chemie GmbH", "DE", "Chemicals", "CORPORATE", "BBB+", "MEDIUM", "j.whitmore"),
    ClientSpec("KESTREL", "Kestrel Ridge Capital LLP", "GB", "Asset Management", "FUND", "A", "MEDIUM", "p.sharma"),
    ClientSpec("SOLENT", "Solent Water Services plc", "GB", "Water Utilities", "CORPORATE", "A", "LOW", "j.whitmore"),
    ClientSpec("MERIDALE", "Meridale Grain Cooperative", "FR", "Agriculture", "CORPORATE", "BBB-", "MEDIUM", "j.whitmore"),
    ClientSpec("THAMESGATE", "Thamesgate Property REIT plc", "GB", "Real Estate", "CORPORATE", "BBB+", "MEDIUM", "p.sharma"),
    ClientSpec("CORRIGAN", "Corrigan Foods plc", "IE", "Food Manufacturing", "CORPORATE", "BBB", "MEDIUM", "j.whitmore"),
    ClientSpec("VANTOR", "Vantor Mining Corporation", "CA", "Metals & Mining", "CORPORATE", "BBB-", "HIGH", "j.whitmore"),
    ClientSpec("LINDQVIST", "Lindqvist Forest Products AB", "SE", "Paper & Forest Products", "CORPORATE", "BBB", "MEDIUM", "j.whitmore"),
    ClientSpec("CASTELLAN", "Castellan Re SE", "LU", "Reinsurance", "INSURER", "A+", "LOW", "p.sharma"),
    ClientSpec("NORRLAND", "Norrland Wind Energy AB", "SE", "Renewable Energy", "CORPORATE", "BBB", "MEDIUM", "j.whitmore",
               review_due_days=18),
    ClientSpec("HALDEN", "Halden Aviation Services Ltd", "GB", "Airlines", "CORPORATE", "BB", "HIGH", "j.whitmore",
               kyc="EXPIRED"),
    ClientSpec("ARDENT", "Ardent Semiconductor Holdings Ltd", "SG", "Semiconductors", "CORPORATE", "BBB+", "MEDIUM",
               "j.whitmore", restricted=True),
    ClientSpec("SABLEBAY", "Sable Bay Infrastructure Fund LP", "GB", "Infrastructure Funds", "FUND", "A-", "MEDIUM",
               "p.sharma", status="ONBOARDING", kyc="IN_PROGRESS"),
    ClientSpec("BRIGHTWATER", "Brightwater Municipal Authority", "GB", "Local Government", "PUBLIC_SECTOR", "AA", "LOW",
               "j.whitmore", status="PROSPECT", kyc="NOT_STARTED"),
]

DESK_TRADER = {"COMM-LDN": "l.fischer", "RATES-LDN": "o.mensah", "FX-LDN": "f.castillo", "EQD-LDN": "m.chen",
               "CRD-LDN": "b.hartley", "SOL-LDN": "i.romano"}


@dataclass(frozen=True)
class DealSpec:
    title: str
    client: str
    desk: str
    family: str
    product_type: str
    notional: int
    ccy: str
    tenor_days: int
    revenue_bps: int
    owner: str
    days_ago: int
    end: str  # target stage, or RISK_REVIEW_PARTIAL / RISK_REVIEW_REJECTED
    terms: dict
    rework: bool = False
    incomplete: bool = False


def _t(structure: str, purpose: str, settlement: str = "Cash", frequency: str = "Monthly", **extra: str) -> dict:
    return {"structure": structure, "hedge_purpose": purpose, "settlement": settlement, "payment_frequency": frequency,
            **extra, "pricing_status": "Not priced — pricing engine arrives in Phase 3"}


DEALS: list[DealSpec] = [
    # --- Live book ---
    DealSpec("Brent fixed-price swap — FY27 fuel hedge", "CALDERBROOK", "COMM-LDN", "COMMODITIES", "Brent crude swap", 180_000_000, "USD", 540, 18, "d.laurent", 260, "LIVE",
             _t("Client pays fixed / receives floating monthly average", "Diesel and bunker cost", underlying="ICE Brent front-month average")),
    DealSpec("NBP gas swap strip — winter procurement", "NORTHMOOR", "COMM-LDN", "COMMODITIES", "Natural gas swap", 240_000_000, "GBP", 365, 14, "d.laurent", 230, "LIVE",
             _t("Fixed-for-floating monthly", "Gas purchase cost for generation", underlying="NBP day-ahead index")),
    DealSpec("Baseload power forward hedge 2027", "NORTHMOOR", "COMM-LDN", "COMMODITIES", "UK power swap", 150_000_000, "GBP", 400, 15, "d.laurent", 200, "LIVE",
             _t("Fixed-for-floating, baseload", "Retail supply margin", underlying="UK baseload day-ahead index")),
    DealSpec("SONIA payer swap — term loan hedge", "SOLENT", "RATES-LDN", "RATES", "Interest rate swap (OIS)", 350_000_000, "GBP", 1825, 6, "j.whitmore", 210, "LIVE",
             _t("Pay fixed / receive compounded SONIA", "Floating-rate term loan", frequency="Quarterly")),
    DealSpec("EUR/GBP forward programme", "RHENVALE", "FX-LDN", "FX", "FX forward strip", 95_000_000, "EUR", 360, 12, "j.whitmore", 190, "LIVE",
             _t("Monthly forward strip, client sells EUR", "UK sales revenue", settlement="Physical", currency_pair="EURGBP")),
    DealSpec("RPI inflation swap — liability hedge", "ALDWYCH", "RATES-LDN", "INFLATION", "Zero-coupon inflation swap", 420_000_000, "GBP", 3650, 5, "p.sharma", 280, "LIVE",
             _t("Receive RPI-linked / pay fixed, zero coupon", "Index-linked pension liabilities", frequency="At maturity", index="UK RPI")),
    DealSpec("USD/NOK cross-currency swap", "PEMBERTON", "FX-LDN", "FX", "Cross-currency swap", 120_000_000, "USD", 1460, 9, "j.whitmore", 300, "LIVE",
             _t("Exchange USD fixed for NOK floating with notional exchange", "NOK operating cost base", settlement="Physical", frequency="Semi-annual"),
             rework=True),
    DealSpec("Aluminium average-price swap", "LINDQVIST", "COMM-LDN", "COMMODITIES", "Aluminium swap", 60_000_000, "USD", 365, 20, "d.laurent", 170, "LIVE",
             _t("Monthly average price, client pays fixed", "Packaging input cost", underlying="LME aluminium cash settlement")),
    DealSpec("Copper zero-cost collar", "VANTOR", "COMM-LDN", "COMMODITIES", "Copper collar", 85_000_000, "USD", 300, 25, "d.laurent", 160, "LIVE",
             _t("Bought put / sold call, zero premium", "Copper sales revenue", underlying="LME copper")),
    DealSpec("Jet fuel swap — summer schedule", "HALDEN", "COMM-LDN", "COMMODITIES", "Jet fuel swap", 45_000_000, "USD", 240, 22, "d.laurent", 300, "LIVE",
             _t("Fixed-for-floating monthly", "Jet fuel cost", underlying="NWE jet CIF cargoes")),
    DealSpec("FTSE 100 index put spread", "KESTREL", "EQD-LDN", "EQUITIES", "Index option spread", 70_000_000, "GBP", 270, 30, "p.sharma", 150, "LIVE",
             _t("Long put spread on index", "Portfolio drawdown protection", frequency="At expiry", underlying="FTSE 100")),
    DealSpec("SONIA cap — development facility", "THAMESGATE", "RATES-LDN", "RATES", "Interest rate cap", 140_000_000, "GBP", 1095, 11, "p.sharma", 120, "LIVE",
             _t("Bought cap on compounded SONIA", "Development loan interest", frequency="Quarterly")),
    DealSpec("Wheat swap — harvest hedge", "MERIDALE", "COMM-LDN", "COMMODITIES", "Agricultural swap", 30_000_000, "EUR", 280, 28, "d.laurent", 140, "LIVE",
             _t("Client receives fixed / pays floating", "Harvest sale price", underlying="Euronext milling wheat")),
    DealSpec("EUR payer swaption", "RHENVALE", "RATES-LDN", "RATES", "Swaption", 110_000_000, "EUR", 730, 9, "j.whitmore", 300, "LIVE",
             _t("Bought payer swaption into 5y swap", "Planned bond issuance", frequency="At expiry")),
    # --- Pipeline ---
    DealSpec("Brent three-way collar — 2027", "CALDERBROOK", "COMM-LDN", "COMMODITIES", "Brent three-way collar", 210_000_000, "USD", 365, 24, "d.laurent", 26, "EXECUTION",
             _t("Sold put / bought put / sold call", "Fuel cost ceiling", underlying="ICE Brent")),
    DealSpec("GBP/USD participating forward", "CORRIGAN", "FX-LDN", "FX", "Participating forward", 55_000_000, "USD", 270, 16, "j.whitmore", 22, "DOCUMENTATION",
             _t("Protected rate with 50% participation", "USD ingredient purchases", settlement="Physical", currency_pair="GBPUSD")),
    DealSpec("Power PPA hedge — wind portfolio", "NORRLAND", "COMM-LDN", "COMMODITIES", "Power swap", 260_000_000, "EUR", 1095, 12, "d.laurent", 20, "DOCUMENTATION",
             _t("Receive fixed / pay floating, as-produced profile", "Merchant power revenue", underlying="Nordic system price")),
    DealSpec("CDS protection — sector exposure", "CASTELLAN", "CRD-LDN", "CREDIT", "Single-name CDS basket", 75_000_000, "EUR", 1825, 7, "p.sharma", 9, "RISK_REVIEW_PARTIAL",
             _t("Bought protection on basket of reference entities", "Reinsurance counterparty concentration", frequency="Quarterly")),
    DealSpec("Autocallable dual-currency note", "KESTREL", "SOL-LDN", "STRUCTURED", "Autocallable (GBP/USD, FTSE 100)", 100_000_000, "GBP", 1095, 45, "p.sharma", 6, "RISK_REVIEW",
             _t("Quarterly autocall observation, worst-of", "Yield enhancement", frequency="Quarterly", underlyings="GBPUSD; FTSE 100")),
    DealSpec("Coal-to-gas switching spread option", "PEMBERTON", "COMM-LDN", "COMMODITIES", "Spread option", 65_000_000, "USD", 365, 35, "d.laurent", 12, "RISK_REVIEW_REJECTED",
             _t("Bought spread option", "Fuel switching margin", underlying="Gas vs coal spread")),
    DealSpec("SEK interest rate swap", "LINDQVIST", "RATES-LDN", "RATES", "Interest rate swap", 900_000_000, "SEK", 1825, 6, "j.whitmore", 5, "PRICING",
             _t("Pay fixed / receive STIBOR", "Mill expansion loan", frequency="Quarterly")),
    DealSpec("Gold forward — reserve hedge", "CASTELLAN", "COMM-LDN", "COMMODITIES", "Gold forward", 40_000_000, "USD", 365, 10, "p.sharma", 4, "STRUCTURING",
             _t("Client sells forward", "Gold-linked reserve assets", settlement="Physical", underlying="LBMA gold")),
    DealSpec("Infrastructure inflation-linked swap", "SABLEBAY", "RATES-LDN", "INFLATION", "Inflation swap", 300_000_000, "GBP", 5475, 8, "p.sharma", 8, "PRICING",
             _t("Pay CPI-linked / receive fixed", "Regulated inflation-linked revenue", frequency="Semi-annual", index="UK CPI")),
    DealSpec("Multi-asset hedge package — FY28", "NORTHMOOR", "SOL-LDN", "MULTI_ASSET", "Gas + power + FX package", 500_000_000, "GBP", 730, 10, "j.whitmore", 2, "ORIGINATION",
             _t("Combined gas, power and EUR/GBP hedge", "Group energy cost and FX", frequency="Monthly"), incomplete=True),
    DealSpec("Municipal debt interest hedge", "BRIGHTWATER", "RATES-LDN", "RATES", "Interest rate swap", 80_000_000, "GBP", 3650, 5, "j.whitmore", 3, "ORIGINATION",
             _t("Pay fixed / receive SONIA", "Planned borrowing", frequency="Quarterly"), incomplete=True),
    DealSpec("Semiconductor FX hedge (restricted)", "ARDENT", "FX-LDN", "FX", "FX option", 150_000_000, "USD", 365, 15, "j.whitmore", 7, "ORIGINATION",
             _t("Bought USD put / SGD call", "Transaction-related FX exposure", settlement="Physical", currency_pair="USDSGD")),
    DealSpec("Freight rate swap", "PEMBERTON", "COMM-LDN", "COMMODITIES", "Freight swap", 25_000_000, "USD", 365, 30, "d.laurent", 48, "STRUCTURING",
             _t("Fixed-for-floating time-charter rate", "Charter revenue", underlying="Capesize 5TC")),
    # --- History ---
    DealSpec("Summer gas storage hedge", "NORTHMOOR", "COMM-LDN", "COMMODITIES", "Gas storage spread swap", 90_000_000, "GBP", 150, 15, "d.laurent", 330, "CLOSED",
             _t("Summer-winter spread swap", "Storage injection margin", underlying="NBP")),
    DealSpec("EUR/GBP option — acquisition", "THAMESGATE", "FX-LDN", "FX", "FX option", 65_000_000, "EUR", 120, 20, "p.sharma", 300, "MATURED",
             _t("Bought EUR call", "Contingent EUR acquisition payment", settlement="Physical", currency_pair="EURGBP")),
    DealSpec("Diesel swap — terminated", "CALDERBROOK", "COMM-LDN", "COMMODITIES", "Diesel swap", 35_000_000, "USD", 365, 18, "d.laurent", 280, "TERMINATED",
             _t("Fixed-for-floating", "Fleet fuel", underlying="ULSD NWE")),
    DealSpec("Equity collar on strategic stake", "KESTREL", "EQD-LDN", "EQUITIES", "Equity collar", 50_000_000, "GBP", 365, 25, "p.sharma", 120, "CANCELLED",
             _t("Zero-cost collar", "Stake value protection", frequency="At expiry")),
]

# Business-day offsets (from the deal's start) for each lifecycle step.
STEP_DAYS = {"STRUCTURING": 1, "PRICING": 4, "RISK_REVIEW": 6, "RISK": 7, "CREDIT": 8, "DOCUMENTATION": 9,
             "LEGAL": 12, "COMPLIANCE": 13, "EXECUTION": 14, "LIVE": 15}
ORDER = ["ORIGINATION", "STRUCTURING", "PRICING", "RISK_REVIEW", "DOCUMENTATION", "EXECUTION", "LIVE"]


@dataclass
class SeedSummary:
    users: int
    clients: int
    transactions: int
    approvals: int
    audit_events: int
    already_seeded: bool = False


class _Seeder:
    def __init__(self, db: Session, password: str, now: datetime) -> None:
        self.db, self.password, self.now = db, password, now
        self.actors: dict[str, Actor] = {}
        self.clients: dict[str, LegalEntity] = {}
        self.desks: dict[str, Desk] = {d.code: d for d in db.execute(select(Desk)).scalars()}

    def actor(self, username: str) -> Actor:
        if username not in self.actors:
            user = self.db.execute(select(User).where(User.username == username)).scalar_one()
            self.actors[username] = iam.build_actor(self.db, user, None)
        return self.actors[username]

    # --- users ---
    def users(self, at: datetime) -> None:
        with clock.frozen_at(at):
            admin = User(username=ADMIN[0], email=f"{ADMIN[0]}@nexus.example", full_name=ADMIN[1], job_title=ADMIN[2],
                         region="LDN", password_hash=security.hash_password(self.password), is_synthetic=True)
            self.db.add(admin)
            self.db.flush()
            self.db.add(UserRole(user_id=admin.id, role_code="SYSTEM_ADMIN", granted_by=None))
            self.db.flush()
            self.db.refresh(admin)
            audit.record(self.db, action="admin.user_created", resource_type="user", resource_id=admin.id,
                         resource_ref=admin.username, actor_override=(None, "system"),
                         details={"roles": ["SYSTEM_ADMIN"], "bootstrap": True})
            admin_actor = self.actor(admin.username)
            for username, name, title, roles, desk in USERS:
                iam.create_user(self.db, admin_actor, username=username, email=f"{username}@nexus.example",
                                full_name=name, password=self.password, roles=set(roles), job_title=title,
                                desk_id=self.desks[desk].id if desk else None, region="LDN", is_synthetic=True)

    def fx_rates(self, at: datetime) -> None:
        # GBP per unit of currency. Synthetic reference values for aggregation only — not market data.
        rates = {"USD": "0.7850", "EUR": "0.8590", "JPY": "0.005250", "CHF": "0.8950", "NOK": "0.07120",
                 "SEK": "0.07350", "CAD": "0.5680", "AUD": "0.5150", "SGD": "0.5900", "HKD": "0.1008"}
        for ccy, rate in rates.items():
            self.db.add(FxReferenceRate(currency=ccy, as_of=at.date(), gbp_per_unit=Decimal(rate), source="SYNTHETIC",
                                        created_at=at))
        audit.record(self.db, action="refdata.fx_reference_loaded", resource_type="fx_reference_rate",
                     actor_override=(None, "system"), details={"as_of": at.date().isoformat(), "source": "SYNTHETIC", "count": len(rates)})

    # --- clients ---
    def clients_(self, start: datetime) -> None:
        compliance = self.actor("e.walsh")
        for i, spec in enumerate(CLIENTS):
            at = start + timedelta(days=i % 6, hours=i % 5)
            with clock.frozen_at(at):
                client = crm.create(self.db, self.actor(spec.rm), {
                    "legal_name": spec.legal_name, "short_name": spec.short.title(), "country_of_incorporation": spec.country,
                    "industry_sector": spec.sector, "client_type": spec.client_type, "risk_classification": spec.risk,
                    "internal_credit_rating": spec.rating, "relationship_manager_id": self.actor(spec.rm).user_id,
                    "is_restricted": spec.restricted,
                    "lei": crm_policy.lei_with_check_digits(f"SYNT00NX{i + 1:010d}"),
                    "registration_number": f"SYN{100000 + i * 7919}",
                    "registered_address": f"{10 + i} Synthetic Row, {'London' if spec.country == 'GB' else 'Capital City'}",
                    "notes": "Synthetic development record.",
                }, is_synthetic=True)
            self.clients[spec.short] = client
            if spec.status == "PROSPECT":
                continue
            with clock.frozen_at(at + timedelta(days=2)):
                client = crm.update(self.db, compliance, client.id, {"expected_row_version": client.row_version,
                                                                     "kyc_status": "IN_PROGRESS", "status": "ONBOARDING"})
            if spec.kyc == "IN_PROGRESS":
                continue
            with clock.frozen_at(at + timedelta(days=9)):
                crm.update(self.db, compliance, client.id, {
                    "expected_row_version": client.row_version, "kyc_status": "APPROVED", "status": "ACTIVE",
                    "kyc_review_due": (self.now + timedelta(days=spec.review_due_days)).date()})

    def expire_kyc(self) -> None:
        for spec in CLIENTS:
            if spec.kyc == "EXPIRED":
                client = self.clients[spec.short]
                with clock.frozen_at(self.now - timedelta(days=12)):
                    crm.update(self.db, self.actor("e.walsh"), client.id, {
                        "expected_row_version": client.row_version, "kyc_status": "EXPIRED",
                        "kyc_review_due": (self.now - timedelta(days=12)).date()})

    # --- deals ---
    def _approve(self, txn: Transaction, approval_type: str, username: str, at: datetime, *, approve: bool = True,
                 comment: str | None = None) -> None:
        approval = self.db.execute(select(ApprovalRequest).where(
            ApprovalRequest.subject_id == txn.id, ApprovalRequest.subject_version == txn.version,
            ApprovalRequest.approval_type == approval_type, ApprovalRequest.status == "PENDING")).scalar_one()
        default = {"RISK": "Within desk VaR and stress limits for this tenor.",
                   "CREDIT": "Exposure within counterparty limit; standard CSA terms apply.",
                   "LEGAL": "ISDA/CSA in place; confirmation terms reviewed.",
                   "COMPLIANCE": "Appropriateness and best-execution checks complete."}[approval_type]
        with clock.frozen_at(at):
            workflow.decide(self.db, self.actor(username), approval.id, approve=approve, comment=comment or default)

    def _move(self, txn: Transaction, target: str, username: str, at: datetime, **kw) -> Transaction:  # noqa: ANN003
        with clock.frozen_at(at):
            return deals.transition(self.db, self.actor(username), txn.id, target=target,
                                    expected_row_version=txn.row_version, **kw)

    def deal(self, spec: DealSpec) -> Transaction:
        start = (self.now - timedelta(days=spec.days_ago)).replace(hour=9, minute=15, second=0, microsecond=0)

        def at(day: float, hour: int = 0) -> datetime:
            moment = start + timedelta(days=day, hours=hour)
            return min(moment, self.now - timedelta(minutes=30))

        client = self.clients[spec.client]
        effective = (start + timedelta(days=21)).date()
        revenue = Decimal(spec.notional) * Decimal(spec.revenue_bps) / Decimal(10_000)
        data = {
            "title": spec.title, "client_id": client.id, "desk_id": self.desks[spec.desk].id,
            "product_family": spec.family, "product_type": spec.product_type, "terms": spec.terms,
            "description": f"{spec.terms['hedge_purpose']} hedge for {client.legal_name}.",
            "indicative_revenue": revenue.quantize(Decimal("1")), "indicative_revenue_currency": spec.ccy,
        }
        if not spec.incomplete:
            data |= {"notional": Decimal(spec.notional), "currency": spec.ccy, "effective_date": effective,
                     "maturity_date": effective + timedelta(days=spec.tenor_days)}
        with clock.frozen_at(at(0)):
            txn = deals.create(self.db, self.actor(spec.owner), data, is_synthetic=True)

        end = spec.end
        stage_target = "RISK_REVIEW" if end.startswith("RISK_REVIEW") else end
        if end in ("CANCELLED",):
            stage_target = "PRICING"
        if end in ("MATURED", "CLOSED", "TERMINATED"):
            stage_target = "LIVE"
        last = ORDER.index(stage_target)

        structurer, trader = "a.novak", DESK_TRADER[spec.desk]
        if last >= 1:
            txn = self._move(txn, "STRUCTURING", spec.owner, at(STEP_DAYS["STRUCTURING"]))
        if last >= 2:
            txn = self._move(txn, "PRICING", structurer, at(STEP_DAYS["PRICING"]))
        if end == "CANCELLED":
            self._move(txn, "CANCELLED", spec.owner, at(STEP_DAYS["PRICING"] + 3),
                       reason="Client postponed the hedge after board review.")
            return txn
        if last >= 3:
            txn = self._move(txn, "RISK_REVIEW", structurer, at(STEP_DAYS["RISK_REVIEW"]))
            if end == "RISK_REVIEW":
                return txn
            self._approve(txn, "RISK", "s.reyes", at(STEP_DAYS["RISK"], 2))
            if end == "RISK_REVIEW_PARTIAL":
                return txn
            if end == "RISK_REVIEW_REJECTED" or spec.rework:
                self._approve(txn, "CREDIT", "h.brandt", at(STEP_DAYS["CREDIT"], 1), approve=False,
                              comment="Unsecured exposure exceeds appetite for this rating. Restructure with a CSA "
                                      "or reduce notional.")
                if end == "RISK_REVIEW_REJECTED":
                    return txn
                txn = self._move(txn, "STRUCTURING", structurer, at(STEP_DAYS["CREDIT"], 4),
                                 reason="Credit requested collateralisation and lower notional.")
                with clock.frozen_at(at(STEP_DAYS["CREDIT"] + 1)):
                    txn = deals.amend_terms(self.db, self.actor(structurer), txn.id, {
                        "expected_row_version": txn.row_version,
                        "notional": (Decimal(spec.notional) * Decimal("0.75")).quantize(Decimal("1")),
                        "terms": {**spec.terms, "collateral": "Two-way CSA, daily VM, zero threshold"}})
                txn = self._move(txn, "PRICING", structurer, at(STEP_DAYS["CREDIT"] + 2))
                txn = self._move(txn, "RISK_REVIEW", structurer, at(STEP_DAYS["CREDIT"] + 3))
                self._approve(txn, "RISK", "s.reyes", at(STEP_DAYS["CREDIT"] + 4))
                self._approve(txn, "CREDIT", "h.brandt", at(STEP_DAYS["CREDIT"] + 4, 3),
                              comment="Approved on collateralised basis at reduced notional.")
                shift = 5
            else:
                self._approve(txn, "CREDIT", "h.brandt", at(STEP_DAYS["CREDIT"], 1))
                shift = 0
            txn = self._move(txn, "DOCUMENTATION", structurer, at(STEP_DAYS["DOCUMENTATION"] + shift))
            if end == "DOCUMENTATION":
                self._approve(txn, "LEGAL", "c.adeyemi", at(STEP_DAYS["LEGAL"] + shift))
                return txn
            self._approve(txn, "LEGAL", "c.adeyemi", at(STEP_DAYS["LEGAL"] + shift))
            self._approve(txn, "COMPLIANCE", "e.walsh", at(STEP_DAYS["COMPLIANCE"] + shift))
            txn = self._move(txn, "EXECUTION", "c.adeyemi", at(STEP_DAYS["EXECUTION"] + shift))
            if end == "EXECUTION":
                return txn
            trade_moment = at(STEP_DAYS["LIVE"] + shift)
            txn = self._move(txn, "LIVE", trader, trade_moment, trade_date=trade_moment.date())
            if end == "LIVE":
                return txn
            if end == "TERMINATED":
                txn = self._move(txn, "TERMINATED", "g.moreau", at(STEP_DAYS["LIVE"] + 60),
                                 reason="Client-requested early termination following fleet disposal.")
                return self._move(txn, "CLOSED", "g.moreau", at(STEP_DAYS["LIVE"] + 66))
            assert txn.maturity_date is not None
            matured_at = datetime.combine(txn.maturity_date + timedelta(days=1), datetime.min.time(), UTC) + timedelta(hours=8)
            txn = self._move(txn, "MATURED", "g.moreau", min(matured_at, at(10_000)))
            if end == "CLOSED":
                return self._move(txn, "CLOSED", "g.moreau", min(matured_at + timedelta(days=6), at(10_000)))
        return txn


def run(db: Session, *, password: str | None = None) -> SeedSummary:
    settings = get_settings()
    if not settings.is_dev_like:
        raise RuntimeError("Synthetic seeding is only permitted in development and test environments")
    password = password or os.environ.get("NEXUS_SEED_PASSWORD", DEFAULT_PASSWORD)
    if security.password_problems(password):
        raise ValueError("Seed password does not meet the password policy")

    bootstrap.run(db)
    if db.execute(select(User.id).where(User.is_synthetic.is_(True))).first():
        return SeedSummary(0, 0, 0, 0, audit.count_events(db), already_seeded=True)

    now = clock.now()
    seeder = _Seeder(db, password, now)
    origin = (now - timedelta(days=360)).replace(hour=8, minute=0, second=0, microsecond=0)
    seeder.users(origin)
    with clock.frozen_at(now - timedelta(days=2)):
        seeder.fx_rates(now - timedelta(days=2))
    seeder.clients_(origin + timedelta(days=1))
    db.commit()

    for spec in sorted(DEALS, key=lambda d: -d.days_ago):
        seeder.deal(spec)
        db.commit()
    seeder.expire_kyc()

    # History is not news: mark old notifications read and pre-dispatch historical outbox events.
    db.execute(update(Notification).where(Notification.created_at < now - timedelta(days=3)).values(read_at=now))
    db.execute(update(OutboxEvent).where(OutboxEvent.dispatched_at.is_(None)).values(dispatched_at=now))
    db.commit()

    count = lambda model: len(db.execute(select(model.id)).all())  # noqa: E731
    return SeedSummary(users=count(User), clients=count(LegalEntity), transactions=count(Transaction),
                       approvals=count(ApprovalRequest), audit_events=audit.count_events(db))


def today() -> date:  # convenience for tests
    return clock.today()
