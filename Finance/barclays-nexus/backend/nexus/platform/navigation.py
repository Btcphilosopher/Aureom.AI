"""Navigation registry: the single source of truth for the application's workspaces.

The frontend renders the sidebar from ``GET /api/v1/navigation``, so access rules live on the server. Each
section declares the permission that grants access and the phase in which its functionality is delivered;
``status`` tells the UI whether to open the workspace or show its delivery plan (never mock data).
"""

from __future__ import annotations

from dataclasses import dataclass

from nexus.core.context import Actor


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    path: str
    group: str
    permission: str
    phase: int
    status: str  # "available" | "partial" | "planned"
    summary: str


SECTIONS: tuple[Section, ...] = (
    Section("executive-dashboard", "Executive Dashboard", "/", "Overview", "dashboard.view", 1, "available",
            "Pipeline, live notional, approvals, alerts and activity across the transaction lifecycle."),
    Section("client-intelligence", "Client Intelligence", "/clients", "Commercial", "client.read", 2, "partial",
            "Legal entities, onboarding and KYC status, coverage. UBO, documents and limits arrive in Phase 2."),
    Section("sales-origination", "Sales & Origination", "/origination", "Commercial", "sales.read", 2, "partial",
            "Origination pipeline on the Transaction Record. CRM, forecasting and proposals arrive in Phase 2."),
    Section("product-marketplace", "Product Marketplace", "/modules/product-marketplace", "Commercial", "product.read", 2,
            "planned", "Catalogue of FX, rates, commodity, equity, credit, inflation and structured products."),
    Section("derivative-structuring", "Derivative Structuring", "/modules/derivative-structuring", "Quantitative",
            "structuring.use", 3, "planned", "Multi-instrument package builder with scenario comparison."),
    Section("pricing-engine", "Pricing Engine", "/modules/pricing-engine", "Quantitative", "pricing.read", 3, "planned",
            "Model registry, valuations with full provenance, profitability and xVA."),
    Section("trading-execution", "Trading & Execution", "/modules/trading-execution", "Operations", "execution.read", 5,
            "planned", "Trade capture, booking, confirmations and venue adapters."),
    Section("contract-management", "Contract Management", "/modules/contract-management", "Legal", "contract.read", 4,
            "planned", "ISDA/CSA/confirmation generation, negotiation and e-signature."),
    Section("obligations-manager", "Obligations Manager", "/modules/obligations-manager", "Legal", "obligation.read", 4,
            "planned", "Structured register of contractual obligations and the contractual event engine."),
    Section("payments-settlement", "Payments & Settlement", "/modules/payments-settlement", "Operations",
            "settlement.read", 5, "planned", "Payment schedules, netting, settlement and reconciliation."),
    Section("collateral-management", "Collateral Management", "/modules/collateral-management", "Operations",
            "collateral.read", 5, "planned", "CSA terms, initial and variation margin, margin calls and disputes."),
    Section("portfolio-management", "Portfolio Management", "/modules/portfolio-management", "Analytics",
            "portfolio.read", 6, "planned", "Positions, P&L, exposures and maturity profiles."),
    Section("risk-analytics", "Risk Analytics", "/modules/risk-analytics", "Analytics", "risk.read", 3, "planned",
            "VaR, expected shortfall, greeks, stress tests and configurable limits."),
    Section("compliance-regulatory", "Compliance & Regulatory", "/modules/compliance-regulatory", "Governance",
            "compliance.read", 6, "planned", "Control framework, regulatory reporting adapters (EMIR, MiFID II)."),
    Section("ai-intelligence", "AI Intelligence", "/modules/ai-intelligence", "Analytics", "ai.use", 6, "planned",
            "Permission-aware assistants with cited sources; proposals only, never autonomous actions."),
    Section("reporting", "Reporting", "/modules/reporting", "Analytics", "report.read", 6, "planned",
            "Management and regulatory reporting."),
    Section("administration", "Administration", "/admin", "Governance", "admin.users.read", 1, "available",
            "Users, roles, segregation of duties and the audit log."),
)

# Cross-module records reachable from every workspace (not separate modules).
RECORDS: tuple[Section, ...] = (
    Section("transactions", "Transactions", "/transactions", "Records", "transaction.read", 1, "available",
            "Every Nexus Transaction Record you are entitled to see."),
    Section("approvals", "Approvals", "/approvals", "Records", "approval.read", 1, "available",
            "Maker-checker approval queue."),
    Section("audit", "Audit Log", "/admin/audit", "Records", "audit.read", 1, "available",
            "Tamper-evident audit trail with chain verification."),
)


def for_actor(actor: Actor) -> dict[str, list[dict]]:
    def render(sections: tuple[Section, ...]) -> list[dict]:
        return [s.__dict__ for s in sections if actor.has(s.permission)]

    return {"sections": render(SECTIONS), "records": render(RECORDS)}
