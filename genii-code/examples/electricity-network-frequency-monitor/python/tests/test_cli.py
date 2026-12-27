import json

from gridfreq.cli import main


def test_synthesise_analyse_and_store(tmp_path, capsys):
    csv, report, db = tmp_path / "r.csv", tmp_path / "report.json", tmp_path / "h.db"
    assert main(["synth", str(csv), "--hours", "0.5"]) == 0
    assert main(["analyse", str(csv), "--report", str(report)]) == 0
    assert {e["kind"] for e in json.loads(report.read_text())["events"]} >= {"limit_excursion", "oscillation", "spike", "gap"}
    assert main(["import", str(csv), "--db", str(db)]) == 0
    assert "readings stored" in capsys.readouterr().out


def test_errors_are_messages_not_tracebacks(tmp_path, capsys):
    bad = tmp_path / "bad.csv"
    bad.write_text("nothing useful\n")
    assert main(["analyse", str(bad)]) == 1
    assert capsys.readouterr().err.startswith("gridfreq: ")
