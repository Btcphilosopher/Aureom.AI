"""Monitoring of electricity network frequency: Python engine, Rust kernel, Kotlin dashboard, R statistics."""

from __future__ import annotations

import re
from pathlib import Path

from genii_code.core.models import Intent, Manifest, Specification
from genii_code.generation.blueprints.base import Amendment, Blueprint, Feature, base_specification, component, component_specs, gap, next_number, overlay, requirements_from
from genii_code.nlp.parser import Parsed

FEATURES = [
    Feature("csv", "Read frequency recordings from CSV files and keep them in a history", r"\bcsv\b|ingest(?!.*(?:live|real))|import", ("engine:test_ingest", "engine:test_store")),
    Feature("filtering", "Remove measurement errors and smooth the signal", r"filter|clean|smooth|denois", ("engine:test_filtering",)),
    Feature("fft", "Spectral analysis with FFT, and detection of oscillations", r"\bfft\b|fourier|spectr|oscillation", ("engine:test_spectrum",)),
    Feature("anomaly", "Detect limit excursions, fast changes, oscillations, spikes and gaps", r"anomal|event|disturbance|alarm|detect|threshold", ("engine:test_anomaly",)),
    Feature("dashboard", "Desktop dashboard with charts of the history", r"chart|dashboard|desktop|plot|graph|visuali|histor", ("dashboard:RenderTest", "dashboard:ScaleTest", "dashboard:DashboardTest")),
    Feature("reporting", "Reports as Markdown, HTML and JSON", r"report", ("engine:test_report",)),
    Feature("api", "HTTP interface between the engine and the dashboard, with a tested contract", r"\bapi\b|\bhttp\b|interface between", ("engine:test_api", "dashboard:ContractTest")),
    Feature("native", "Rust kernel for the numerical work, equivalent to the NumPy reference", r"high.performance|performance.critical", ("kernel:", "engine:test_kernels")),
    Feature("realtime", "Accept readings in real time, raise alarms as they happen and stream them to the dashboard", r"real.?time|\blive\b|stream|as they (?:arrive|happen)", ("engine:test_realtime", "dashboard:LiveTest")),
    Feature("r_statistics", "Statistics of the deviations in R: tail risk, persistence, normality", r"statistic", ("statistics:", "engine:test_statistics_r")),
    Feature("fft_plan", "Faster spectra: planned FFT, two segments per transform, several cores", r"faster (?:fft|spectr)", ("kernel:kernel", "kernel:threads")),
]  # fmt: skip
BY_ID = {f.id: f for f in FEATURES}
LAYERS = ["native", "dashboard", "realtime", "fft_plan", "r_statistics"]
FLAGS = [*LAYERS, "reporting", "filtering", "fft", "anomaly"]
#: Which language carries which part. A request for another language in that role is a gap, not a silent substitution.
LANGUAGES = {"python": "computational engine", "rust": "numerical kernel", "kotlin": "dashboard", "r": "statistics"}


class SignalMonitor(Blueprint):
    id = "signal_monitor"
    title = "Network frequency monitor"
    root = Path(__file__).parent

    def score(self, parsed: Parsed) -> float:
        frequency = parsed.mentions(r"\bfrequency\b")
        network = parsed.mentions(r"\b(?:electric\w*|power|mains|utility|transmission)\b.{0,40}\b(?:network|grid|system|frequency)\b|\bgrid\b|\b(?:network|mains) frequency\b|\b[56]0 ?hz\b")
        return 0.95 if frequency and network else 0.0

    def specify(self, parsed: Parsed) -> Specification:
        spec = base_specification(parsed, self, "Electricity Network Frequency Monitor")
        chosen = ["csv", "filtering", "fft", "anomaly", "reporting", "api"]
        named = [language for language in parsed.languages if language in LANGUAGES]
        if "rust" in named:
            chosen.append("native")
        if "kotlin" in named or (not parsed.languages and parsed.mentions(BY_ID["dashboard"].pattern)):
            chosen.append("dashboard")
        if "r" in named:
            chosen.append("r_statistics")
        if parsed.mentions(BY_ID["realtime"].pattern):
            chosen.append("realtime")
        chosen = [c for c in chosen if c in ("csv", "api") or not parsed.excludes(BY_ID[c].pattern)]
        nominal = 60.0 if parsed.mentions(r"\b60 ?hz\b|north america|united states|\bus grid\b") else 50.0
        spec.parameters = {
            "nominal": f"{nominal:.1f}", "operational": "0.2" if nominal == 50 else "0.05", "statutory": "0.5",
            "rocof_warning": "0.125", "rocof_critical": "1.0",
        }  # fmt: skip
        spec.features = [f.id for f in FEATURES if f.id in chosen]
        spec.requirements, unmatched = requirements_from(FEATURES, chosen, parsed.items)
        number = next_number(spec)
        for item in unmatched:
            spec.requirements.append(gap(number, item, "The built-in frequency monitor has no such part."))
            number += 1
        for language in parsed.languages:
            if language not in LANGUAGES:
                role = parsed.role_phrases.get(language, "a part of the application")
                spec.requirements.append(gap(number, f"Use {language} for {role}", "The built-in frequency monitor is written in Python, Rust, Kotlin and R."))
                number += 1
        if not parsed.mentions(r"\b[56]0 ?hz\b"):
            spec.assumptions.append(f"The nominal frequency is {nominal:g} Hz.")
        spec.assumptions.append(f"Alarm limits start at ±{spec.parameters['operational']} Hz (operational) and ±0.5 Hz (statutory). Confirm them against the applicable grid code.")
        if not named:
            spec.assumptions.append("No language was named, so the engine is written in Python.")
        if "native" in chosen:
            spec.assumptions.append("Python calls the Rust kernel through a C interface, and falls back to NumPy when it is not built.")
        self._finish(spec)
        return spec

    def amend(self, spec: Specification, parsed: Parsed) -> Amendment | None:
        have, wanted = set(spec.features), []
        benchmark = None
        if parsed.intent is Intent.OPTIMISE:
            if "native" not in have or not parsed.mentions(r"\bfft\b|fourier|spectr|performance\.?$|\bkernel\b|\brust\b"):
                return None
            wanted, benchmark = ["fft_plan"], ("kernel", "welch_day_segment_8192")
        elif parsed.intent in {Intent.ADD_FEATURE, Intent.CREATE_PROJECT, Intent.UNKNOWN}:
            text = " ".join([parsed.subject, *parsed.items])
            for feature in FEATURES:
                if feature.id in ("fft_plan", "csv", "api"):
                    continue
                if re.search(feature.pattern, text, re.I) and not parsed.excludes(feature.pattern):
                    wanted.append(feature.id)
            if "r" in parsed.languages and "r_statistics" not in wanted:
                wanted.append("r_statistics")
            if "r_statistics" in wanted and parsed.languages and "r" not in parsed.languages:
                wanted.remove("r_statistics")  # statistics in another language is not what this offers
            if "kotlin" in parsed.languages and "dashboard" not in have:
                wanted.append("dashboard")
            if "rust" in parsed.languages and "native" not in have:
                wanted.append("native")
        new = [w for w in dict.fromkeys(wanted) if w not in have]
        if not new:
            return Amendment(spec, "", gaps=[]) if wanted else None
        changed = spec.model_copy(deep=True)
        changed.version += 1
        changed.features = [f.id for f in FEATURES if f.id in have | set(new)]
        added, _ = requirements_from(FEATURES, new, [], next_number(spec))
        changed.requirements += added
        if "r_statistics" in new:
            changed.assumptions.append("R runs as a separate process for each request, so the engine works without R when statistics are not used.")
        if "realtime" in new:
            changed.assumptions.append("Devices send readings over HTTP. An alarm closes after the signal has stayed inside its limit for two seconds.")
        self._finish(changed)
        return Amendment(changed, "; ".join(BY_ID[f].text for f in new), benchmark)

    def _finish(self, spec: Specification) -> None:
        manifest = self.manifest(spec)
        spec.components = component_specs(manifest)
        spec.languages = list(dict.fromkeys(c.language for c in manifest.components))

    def _params(self, spec: Specification) -> dict:
        return {"title": spec.title, "slug": spec.slug, **spec.parameters, **{flag: flag in spec.features for flag in FLAGS}}

    def render(self, spec: Specification) -> dict[str, str]:
        return overlay(self.root, self._params(spec), [layer for layer in LAYERS if layer in spec.features])

    def manifest(self, spec: Specification) -> Manifest:
        have = spec.features
        parts = []
        if "native" in have:
            parts.append(component("rust", "rust", "kernel", "Numerical kernel", bench=["cargo run --quiet --release --offline --manifest-path rust/Cargo.toml --bin bench"]))
        parts.append(
            component(
                "python", "python", "engine", "Computational engine and API", depends_on=("kernel",) if "native" in have else (),
                interface={"kernel": "C interface (ctypes)"}, verifies=("engine", "kernel") if "native" in have else ("engine",),
                generate=["python -m gridfreq.contract contract"], lint=["ruff check python"], verify=["python -m gridfreq.verification"],
            )
        )  # fmt: skip
        if "dashboard" in have:
            parts.append(component("kotlin", "kotlin", "dashboard", "Desktop dashboard", depends_on=("engine",), interface={"engine": "HTTP and JSON, examples in contract/"},
                                   preview=["gradle -p kotlin --console=plain --no-daemon --offline snapshot"]))  # fmt: skip
        if "r_statistics" in have:
            parts.insert(-1 if "dashboard" in have else len(parts), component("r", "r", "statistics", "Statistical analysis"))
            engine = next(c for c in parts if c.name == "engine")
            engine.depends_on.append("statistics")
            engine.interface["statistics"] = "Rscript process, JSON"
        return Manifest(name=spec.slug, title=spec.title, objective=spec.objective, components=parts, blueprint=self.describe())
