import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
FAKE_WORKER = Path(__file__).resolve().parent / "fake_worker.py"


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Each test gets its own user-data directory (settings, sessions, autosave)."""
    d = tmp_path / "userdata"
    d.mkdir()
    monkeypatch.setenv("AUREOM_DATA_DIR", str(d))
    return d


def fake_command(allow_debug=False):
    cmd = [sys.executable, "-I", str(FAKE_WORKER), "--src", str(SRC)]
    return cmd + (["--allow-debug-ops"] if allow_debug else [])


@pytest.fixture
def fake_client_factory():
    from aureom_cgi.engine.client import EngineClient
    from aureom_cgi.engine.config import EngineConfig
    made = []

    def make(**kw):
        allow = kw.pop("allow_debug", False)
        c = EngineClient(EngineConfig("bpy", sys.executable), command=fake_command(allow), **kw)
        made.append(c)
        return c
    yield make
    for c in made:
        c.stop()


def engine_config():
    from aureom_cgi.engine.config import EngineConfig, _guess_kind
    path = os.environ.get("AUREOM_ENGINE")
    if not path:
        return None
    return EngineConfig(os.environ.get("AUREOM_ENGINE_KIND") or _guess_kind(path), path)


@pytest.fixture(scope="session")
def engine_cfg():
    cfg = engine_config()
    if cfg is None:
        pytest.skip("set AUREOM_ENGINE to a Blender executable or bpy interpreter to run engine tests")
    return cfg


@pytest.fixture
def doc_editor():
    from aureom_cgi.core.editor import Editor
    from aureom_cgi.core.scene import Document
    doc = Document(name="Test")
    return doc, Editor(doc)
