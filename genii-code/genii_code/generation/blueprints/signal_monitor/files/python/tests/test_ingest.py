import io

import numpy as np
import pytest

from gridfreq.ingest import IngestError, parse_time, read_csv, write_csv
from gridfreq.synthetic import generate


def read(text: str, **options):
    return read_csv(io.StringIO(text), **options)


def test_reads_named_columns_in_any_order():
    series, report = read("quality,freq_hz,timestamp\n1,@{nominal},2025-01-01T00:00:00Z\n1,@{nominal + '1'},2025-01-01T00:00:01Z\n")
    assert series.rate == 1.0
    assert series.values.tolist() == [@{nominal}, @{nominal + '1'}]
    assert (report.rows, report.accepted) == (2, 2)


def test_reads_files_without_a_header():
    series, report = read("0,@{nominal}\n0.1,@{nominal}\n0.2,@{nominal}\n")
    assert series.rate == 10.0
    assert report.accepted == 3


def test_reads_semicolons_and_decimal_commas():
    series, _ = read("time;frequency\n0;@{nominal.replace('.', ',') + '2'}\n1;@{nominal.replace('.', ',') + '3'}\n")
    np.testing.assert_allclose(series.values, [@{nominal + '2'}, @{nominal + '3'}])


@pytest.mark.parametrize(
    "text",
    ["1735689600", "1735689600.0", "1735689600000", "1735689600000000000", "2025-01-01T00:00:00Z", "2025-01-01 01:00:00+01:00"],
)
def test_time_formats_mean_the_same_instant(text):
    assert parse_time(text) == 1_735_689_600_000_000_000


def test_every_unused_row_is_accounted_for():
    text = "timestamp,frequency\n0,@{nominal}\n1,abc\n2,@{nominal}\n3,0\n4,@{nominal}\n,@{nominal}\n6,@{nominal}\n"
    series, report = read(text, rate=1.0)
    assert (report.rows, report.accepted, report.malformed, report.implausible) == (7, 4, 2, 1)
    assert [p["line"] for p in report.problems] == [3, 5, 7]
    assert np.isnan(series.values[[1, 3, 5]]).all(), "unusable readings leave gaps"
    assert report.missing_samples == 3


def test_unsorted_and_repeated_rows_are_reported():
    series, report = read("t,f\n2,@{nominal}\n0,@{nominal}\n1,@{nominal}\n1,@{nominal + '2'}\n")
    assert (report.out_of_order, report.duplicates) == (1, 1)
    assert series.values[1] == pytest.approx(@{nominal} + float("@{nominal + '2'}") - (@{nominal} + float("@{nominal + '2'}")) / 2)


@pytest.mark.parametrize("text", ["", "a,b\n1,2\n", "timestamp,frequency\n", "timestamp,frequency\n0,@{nominal}\n", "single\n1\n"])
def test_unusable_files_are_refused(text):
    with pytest.raises(IngestError):
        read(text)


def test_written_files_read_back_unchanged(tmp_path):
    original, _ = generate(1800, 10.0, seed=3)
    path = tmp_path / "readings.csv"
    write_csv(original, path)
    series, _ = read_csv(path)
    assert (series.start_ns, series.rate, len(series)) == (original.start_ns, original.rate, len(original))
    np.testing.assert_array_equal(series.values, original.values)
