"""Application factory. BP_SERVICE selects one service; without it all services run in one process.

    uvicorn bankpolski.app:app                        # everything
    BP_SERVICE=payments uvicorn bankpolski.app:app    # one microservice behind the gateway
"""
import logging
import os

from .services.accounting.router import router as accounting
from .services.accounts.router import router as accounts
from .services.compliance.router import router as compliance
from .services.core.router import router as core
from .services.corporate.router import router as corporate
from .services.customers.router import router as customers
from .services.fx.router import router as fx
from .services.identity.router import router as identity
from .services.investments.router import router as investments
from .services.lending.router import router as lending
from .services.organisation.router import router as organisation
from .services.payments.router import router as payments
from .services.portal.router import router as portal
from .services.reporting.router import router as reporting
from .services.risk.router import router as risk
from .services.treasury.router import router as treasury
from .shared.config import load_extensions
from .shared.web import create_app

# All modules are imported in every process because an approval may execute an operation that belongs to another service.
SERVICES = {
    "identity": ("Identity and Access Service", [identity]), "core": ("Core Banking Service", [core]), "accounts": ("Accounts Service", [accounts]),
    "payments": ("Payments Service", [payments]), "lending": ("Lending Service", [lending, corporate]), "treasury": ("Treasury Service", [treasury]), "fx": ("FX Service", [fx]),
    "investment": ("Investment Service", [investments]), "compliance": ("Compliance Service", [compliance]), "risk": ("Risk Service", [risk]), "accounting": ("Accounting Service", [accounting]),
    "customer": ("Customer Service", [customers, portal, organisation]), "reporting": ("Reporting Service", [reporting]),
}

logging.basicConfig(level=os.environ.get("BP_LOG_LEVEL", "INFO"), format='{"at":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}')
load_extensions()
_name = os.environ.get("BP_SERVICE", "all")
app = create_app("Enterprise Core Banking", [r for _, routers in SERVICES.values() for r in routers]) if _name == "all" else create_app(*SERVICES[_name])
