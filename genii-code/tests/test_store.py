"""The same store on SQLite and, where a server is given, on PostgreSQL."""

import os
import threading

import pytest

from genii_code.core.models import Event, Job
from genii_code.project.store import Store


@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=pytest.mark.postgres)])
def store(request, tmp_path):
    url = f"sqlite:///{tmp_path / 'x.db'}"
    if request.param == "postgresql":
        url = os.environ.get("GENII_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("GENII_TEST_POSTGRES_URL is not set")
    made = Store(url)
    yield made
    for project in made.projects():
        made.remove_project(project["slug"])
    made.close()


def test_projects_jobs_and_events(store):
    store.add_project("p", "Project é")
    store.set_policy("p", {"commit": "deny"})
    assert store.projects()[0]["title"] == "Project é" and store.policy("p") == {"commit": "deny"}
    job = Job(instruction="x", project="p", mode="assisted")
    store.save_job(job)
    job.summary = "done"
    store.save_job(job)
    assert store.job(job.id).summary == "done" and [j.id for j in store.jobs("p")] == [job.id] and store.job("none") is None
    first = store.last_event()
    store.add_event(Event(project="p", job_id=job.id, type="a", message="m", data={"n": [1, {"k": None}]}))
    assert store.last_event() > first and store.events(job_id=job.id)[0].data == {"n": [1, {"k": None}]}


def test_records_from_several_threads(store):
    store.add_project("p", "P")
    threads = [threading.Thread(target=lambda n=n: [store.add_record("benchmark", "p", {"id": f"b{n}_{i}", "n": n}, component="c") for i in range(20)]) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(store.records("benchmark", "p", limit=1000)) == 80 and store.records("benchmark", "p", component="other") == []
    assert store.record("b2_7")["n"] == 2
