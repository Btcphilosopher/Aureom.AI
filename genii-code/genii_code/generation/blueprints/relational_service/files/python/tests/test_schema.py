"""The migrations, and the rules the database itself enforces."""

import pytest

from @{pkg}.database import MigrationError
from @{pkg}.models import LINKS, TABLES
from @{pkg}.repository import Conflict, Repository
from @{pkg}.seed import create_with_parents, example


def test_migrations_apply_once(empty_database):
    assert empty_database.migrate()
    assert empty_database.migrate() == []


def test_a_changed_migration_is_refused(database):
    with database.transaction() as connection:
        connection.execute("UPDATE schema_migrations SET checksum = 'other'")
    with pytest.raises(MigrationError):
        database.migrate()


def test_a_failed_change_leaves_nothing_behind(database):
    table = next(iter(TABLES))
    row = create_with_parents(database, table, 1)
    with pytest.raises(RuntimeError), database.transaction() as connection:
        connection.execute(f"DELETE FROM {table}")
        raise RuntimeError
    assert Repository(database, table).get(row["id"])["id"] == row["id"]


@pytest.mark.parametrize("table,column", [(t, c) for t, links in LINKS.items() for c in links])
def test_links_must_point_to_existing_rows(database, table, column):
    links = {c: create_with_parents(database, parent, 5 + i)["id"] for i, (c, parent) in enumerate(LINKS[table].items())}
    with pytest.raises(Conflict):
        Repository(database, table).create(example(table, 1, {**links, column: 999_999}))
