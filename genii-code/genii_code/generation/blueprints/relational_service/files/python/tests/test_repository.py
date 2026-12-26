import pytest

from @{pkg}.models import LINKS, TABLES
from @{pkg}.repository import Conflict, Invalid, NotFound, Repository
from @{pkg}.seed import create_with_parents, example, seed


@pytest.mark.parametrize("table", TABLES)
def test_rows_can_be_created_read_changed_and_deleted(database, table):
    repository = Repository(database, table)
    created = create_with_parents(database, table, 1)
    assert repository.get(created["id"]) == created
    links = {c: created[c] for c in LINKS[table]}
    changed = repository.update(created["id"], example(table, 2, links))
    assert {**changed, "created_at": None} == {"id": created["id"], **example(table, 2, links).model_dump(), "created_at": None}
    repository.delete(created["id"])
    with pytest.raises(NotFound):
        repository.get(created["id"])


def test_filters_and_pages(database):
    table = next(iter(TABLES))
    repository = Repository(database, table)
    ids = [create_with_parents(database, table, n)["id"] for n in range(1, 6)]
    assert [r["id"] for r in repository.list(limit=2, offset=1)] == ids[1:3]
    with pytest.raises(Invalid):
        repository.list({"id; DROP TABLE x": 1})


@pytest.mark.parametrize("table", [parent for links in LINKS.values() for parent in links.values()][:1])
def test_a_row_in_use_cannot_be_deleted(database, table):
    child, column = next((t, c) for t, links in LINKS.items() for c, parent in links.items() if parent == table)
    row = create_with_parents(database, child, 1)
    if "RESTRICT" not in _rule(database, child, column):
        pytest.skip("this link is optional and is cleared instead")
    with pytest.raises(Conflict):
        Repository(database, table).delete(row[column])


def _rule(database, table, column):
    from importlib import resources

    folder = resources.files("@{pkg}") / "migrations" / database.dialect
    text = "\n".join(f.read_text() for f in folder.iterdir() if f.name.endswith(".sql"))
    body = text.split(f"CREATE TABLE {table} (", 1)[1].split("\n)", 1)[0]
    return next(line for line in body.splitlines() if line.strip().startswith(f"{column} "))


def test_seed_fills_every_table_once(database):
    assert seed(database) == dict.fromkeys(TABLES, 3)
    assert seed(database) == {}
