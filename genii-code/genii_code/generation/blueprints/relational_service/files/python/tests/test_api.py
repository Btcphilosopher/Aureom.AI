import pytest
from fastapi.testclient import TestClient

from @{pkg}.api import create_app
from @{pkg}.cli import main
from @{pkg}.models import TABLES
from @{pkg}.seed import create_with_parents, example

FIRST = next(iter(TABLES))


@pytest.fixture
def client(database):
    with TestClient(create_app(database)) as client:
        yield client


@pytest.mark.parametrize("table", TABLES)
def test_every_table_is_served(client, database, table):
    row = create_with_parents(database, table, 1)
    listed = client.get(f"/{table}").json()
    assert [r["id"] for r in listed] == [row["id"]]
    assert client.get(f"/{table}/{row['id']}").json() == listed[0]


def test_life_of_a_row(client):
    created = client.post(f"/{FIRST}", json=example(FIRST, 1).model_dump(mode="json"))
    assert created.status_code == 201
    url = f"/{FIRST}/{created.json()['id']}"
    assert client.put(url, json=example(FIRST, 2).model_dump(mode="json")).status_code == 200
    assert client.delete(url).status_code == 204
    assert client.get(url).status_code == 404


def test_problems_are_explained(client):
    assert client.post(f"/{FIRST}", json={"no_such_column": 1}).status_code == 422
    assert client.get(f"/{FIRST}", params={"no_such_column": 1}).status_code == 422
    assert client.get(f"/{FIRST}/12345").status_code == 404


def test_command_line_migrates(tmp_path, capsys):
    url = f"sqlite:///{tmp_path / 'cli.db'}"
    assert main(["--database", url, "migrate"]) == 0
    assert "0001_initial.sql" in capsys.readouterr().out
    assert main(["--database", "mysql://x", "migrate"]) == 1
