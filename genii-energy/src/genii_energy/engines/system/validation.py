"""The engines against published and hand-calculated values, as a study anybody can repeat."""

from __future__ import annotations

from typing import Literal

from genii_energy.fields import P
from genii_energy.studies.core import Checks, Context, Kpi, StudyInput, StudyResult, Table, cols, count, engine, study


class BenchmarkInput(StudyInput):
    case: Literal["all"] | str = P("all", "Case, or all of them")


@study("system.benchmarks", "Engine benchmarks", agent="validation", input=BenchmarkInput, long=True,
       patterns=(r"\bbenchmarks?\b", r"(validate|verify|test) (the |your )?(engines?|solvers?|calculations?)", r"ieee (14|30|39|57|118)"),
       examples=("Run the engine benchmarks", "Validate the solvers against the IEEE test networks"))  # fmt: skip
def benchmarks(ctx: Context, p: BenchmarkInput) -> StudyResult:
    """Published test networks and hand-calculated examples run through the installed engines, with the difference and the tolerance of each value."""
    from genii_energy.benchmarks import BENCHMARKS, run_all
    from genii_energy.studies.core import StudyError

    if p.case != "all" and p.case not in BENCHMARKS:
        raise StudyError(f"There is no case '{p.case}'. Known: {', '.join(BENCHMARKS)}")
    found, seconds = run_all(None if p.case == "all" else [p.case])
    checks = Checks()
    for case in dict.fromkeys(x.case for x in found):
        rows = [x for x in found if x.case == case]
        bad = [x for x in rows if not x.passed]
        checks.add(case, case, not bad, f"{count(len(rows), 'value')} within tolerance" if not bad else "; ".join(f"{x.quantity}: {x.computed:.6g} instead of {x.reference:.6g} {x.unit}" for x in bad[:3]))
    good = sum(x.passed for x in found)
    return StudyResult(
        engine=engine("GENII benchmarks", "Reference values from the literature, written down before the comparison"),
        summary=f"{good} of {len(found)} reference values from {count(len(checks.items), 'case')} are met within their tolerance, in {sum(seconds.values()):.0f} s.",
        kpis=[Kpi(key="passed", label="Values within tolerance", value=good), Kpi(key="total", label="Values compared", value=len(found))],
        tables=[Table(key="values", title="Values", columns=cols(("case", "Case"), ("quantity", "Quantity"), ("unit", "Unit"), ("reference", "Reference"), ("computed", "Computed"), ("difference", "Difference"), ("tolerance", "Tolerance"), ("ok", "Within"), ("engine", "Engine"), ("source", "Source")),
                      rows=[{"case": x.case, "quantity": x.quantity, "unit": x.unit, "reference": x.reference, "computed": x.computed, "difference": x.difference, "tolerance": x.tolerance, "ok": x.passed, "engine": x.engine, "source": x.source} for x in found])],
        checks=checks.items, limitations=["Agreement on these cases shows that the engines are set up correctly. It says nothing about the data of another model"],
    )  # fmt: skip
