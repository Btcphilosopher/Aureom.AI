"""Import every module's models so SQLAlchemy metadata (and Alembic) sees all tables."""


def load_all_models() -> None:
    from nexus.modules.crm import models as _crm  # noqa: F401
    from nexus.modules.deal import models as _deal  # noqa: F401
    from nexus.platform.audit import models as _audit  # noqa: F401
    from nexus.platform.events import models as _events  # noqa: F401
    from nexus.platform.iam import models as _iam  # noqa: F401
    from nexus.platform.notifications import models as _notifications  # noqa: F401
    from nexus.platform.refdata import models as _refdata  # noqa: F401
    from nexus.platform.workflow import models as _workflow  # noqa: F401
