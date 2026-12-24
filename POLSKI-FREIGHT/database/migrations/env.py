from alembic import context
from geoalchemy2 import alembic_helpers

from backend.core.db import engine
from backend.core.models import Base


def include_object(obj, name, kind, reflected, compare_to):
    # Tables installed by the PostGIS extension are not ours to manage.
    if kind == "table" and reflected and compare_to is None and name == "spatial_ref_sys":
        return False
    return alembic_helpers.include_object(obj, name, kind, reflected, compare_to)


with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_object=include_object,
        process_revision_directives=alembic_helpers.writer,
        render_item=alembic_helpers.render_item,
    )
    with context.begin_transaction():
        context.run_migrations()
