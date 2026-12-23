"""Generate the GENII-CONTINUAL sample datasets (deterministic; re-running produces identical files).

    python samples/generate_samples.py

Writes ``samples/arrivals/cycle_1 .. cycle_3``: what arrives in the inbox before each learning cycle of the sample
experiment. Together they cover every built-in loader and exercise every stage:

* physics observations (JSONL): hundreds of paraphrased descriptions of a few processes, with exceptions -> semantic
  compression, concept extraction
* phase-change notes (Markdown, then an edited second version) -> text extraction, incremental versions, chunk dedup
* materials in SI units (CSV) and in other units with US spellings and one disagreement (XLSX) -> unit alignment,
  entity resolution, corroboration and a contested claim
* plant sensors (CSV, extended in cycle 2) -> temporal regularities, correlations, Granger hypotheses verified later
* chemical elements (XML), constants (JSONL), theorems (JSON), beam tests (Parquet), alloys (DOCX), a reader (PDF),
  spectra (HDF5), lab inventory (SQLite), embeddings (NPY), images (PNG) and tones (WAV)
"""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
import wave
import zlib
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent / "arrivals"
RNG = np.random.default_rng(20261223)

# name, category, density kg/m3, melting point K, thermal conductivity W/(m K), Young's modulus GPa
MATERIALS = [
    ("Aluminium", "metal", 2700, 933.47, 237, 70), ("Copper", "metal", 8960, 1357.77, 401, 117),
    ("Iron", "metal", 7874, 1811, 80.4, 211), ("Carbon steel", "alloy", 7850, 1700, 50, 200),
    ("Stainless steel", "alloy", 8000, 1673, 16.2, 193), ("Titanium", "metal", 4506, 1941, 21.9, 116),
    ("Gold", "metal", 19300, 1337.33, 318, 79), ("Silver", "metal", 10490, 1234.93, 429, 83),
    ("Lead", "metal", 11340, 600.61, 35.3, 16), ("Zinc", "metal", 7140, 692.68, 116, 108),
    ("Nickel", "metal", 8908, 1728, 90.9, 200), ("Tin", "metal", 7265, 505.08, 66.8, 50),
    ("Tungsten", "metal", 19250, 3695, 173, 411), ("Magnesium", "metal", 1738, 923, 156, 45),
    ("Brass", "alloy", 8530, 1200, 109, 100), ("Bronze", "alloy", 8800, 1223, 50, 110),
    ("Alumina", "ceramic", 3950, 2345, 30, 370), ("Silicon carbide", "ceramic", 3210, 3003, 120, 410),
    ("Silicon", "semiconductor", 2329, 1687, 149, 130), ("Polyethylene", "polymer", 950, 403, 0.48, 1.0),
    ("Nylon", "polymer", 1140, 493, 0.25, 2.7), ("PTFE", "polymer", 2200, 600, 0.25, 0.5),
    ("Polystyrene", "polymer", 1050, 513, 0.15, 3.2), ("Ice", "solid", 917, 273.15, 2.22, 9),
    ("Platinum", "metal", 21450, 2041.4, 71.6, 168), ("Cobalt", "metal", 8900, 1768, 100, 209),
    ("Chromium", "metal", 7190, 2180, 93.9, 279), ("Molybdenum", "metal", 10280, 2896, 138, 329),
]

PROCESSES = {
    "boiling": [
        "Water boils at 100 °C at sea level.", "At sea level, water boils at 100 °C.",
        "Water boils at 212 °F under standard atmospheric pressure.",
        "The boiling point of water is 100 °C at standard pressure.",
        "When heated to 100 °C at sea level, water boils and turns into steam.",
        "Water boils at 100 °C; the liquid turns into water vapour.",
    ],
    "boiling_altitude": [
        "At high altitude water boils at about 90 °C because the air pressure is lower.",
        "On a high mountain, water boils at roughly 90 °C since atmospheric pressure is reduced.",
    ],
    "melting": [
        "Ice melts at 0 °C.", "Ice melts at 32 °F at normal pressure.", "The melting point of ice is 0 °C.",
        "At 0 °C ice melts into liquid water.", "Ice melts at 273.15 K under atmospheric pressure.",
    ],
    "friction": [
        "Friction causes heat.", "Rubbing two surfaces together produces heat because friction causes heat.",
        "Friction converts kinetic energy into heat.", "Friction produces heat at the contact surface.",
        "Heat is caused by friction when brakes are applied.",
    ],
    "conduction": [
        "Copper has a thermal conductivity of 401 W/(m·K).",
        "The thermal conductivity of copper is 401 W/(m·K), which makes it a good conductor.",
        "Copper conducts heat well; its thermal conductivity is 401 W/(m·K).",
        "Silver has a thermal conductivity of 429 W/(m·K).",
        "The thermal conductivity of silver is 429 W/(m·K).",
    ],
    "expansion": [
        "Heating increases the length of a metal rod.", "Heating a steel beam increases its length.",
        "Temperature increases the volume of most liquids.", "Heating increases the volume of a gas at constant pressure.",
    ],
    "boyle": [
        "Pressure is inversely proportional to volume.", "For a fixed amount of gas at constant temperature, pressure is inversely proportional to volume.",
        "Gas pressure is inversely proportional to volume at constant temperature.",
    ],
    "density": [
        "The density of aluminium is 2.70 g/cm3.", "Aluminium has a density of 2700 kg/m3.",
        "The density of water is 1000 kg/m3.", "Water has a density of 1.0 g/cm3 at 4 °C.",
        "The density of gold is 19.3 g/cm3.", "Gold has a density of 19300 kg/m3.",
    ],
    "classification": [
        "Copper is a metal.", "Aluminium is a lightweight metal.", "Steel is an alloy of iron and carbon.",
        "Brass is an alloy of copper and zinc.", "Bronze is an alloy of copper and tin.", "Silicon is a semiconductor.",
        "Alumina is a ceramic.", "Polyethylene is a polymer.",
    ],
    "uses": [
        "Titanium is used in aerospace engineering.", "Copper is used in electrical wiring.",
        "Tungsten is used in light bulb filaments.", "Silicon is used in solar cells.", "PTFE is used in non-stick coatings.",
    ],
}
PREFIXES = ["", "Lab note: ", "Observation: ", "Recorded today: ", "As expected, ", "Measured result: "]
SUFFIXES = ["", " This was confirmed again.", " The reading was stable.", " Repeated three times.", ""]


def physics_observations(n: int, start_id: int, seed_offset: int = 0) -> list[dict]:
    rng = np.random.default_rng(1000 + seed_offset)
    labs = ["Sheffield", "Leeds", "Cambridge", "Oxford", "Bristol"]
    rows = []
    keys = list(PROCESSES)
    weights = np.array([6, 1, 5, 5, 4, 3, 3, 4, 4, 3], dtype=float)
    weights /= weights.sum()
    base = datetime(2026, 11, 1)
    for i in range(n):
        process = keys[rng.choice(len(keys), p=weights)]
        sentence = PROCESSES[process][rng.integers(len(PROCESSES[process]))]
        text = PREFIXES[rng.integers(len(PREFIXES))] + sentence + SUFFIXES[rng.integers(len(SUFFIXES))]
        if text.startswith("As expected, "):
            text = "As expected, " + sentence[0].lower() + sentence[1:]
        rows.append({"observation_id": f"OBS-{start_id + i:05d}", "lab": labs[rng.integers(len(labs))],
                     "date": (base + timedelta(hours=int(rng.integers(0, 24 * 40)))).strftime("%Y-%m-%d"),
                     "process": process, "description": text})
    return rows


PHASE_NOTES_V1 = """# Phase changes and heat

Matter changes phase when energy is added or removed. Water boils at 100 °C at sea level. Ice melts at 0 °C.
Water freezes at 0 °C as well, and the freezing point of water is 0 °C at standard pressure.

Latent heat is absorbed during melting and boiling. The latent heat of vaporisation of water is 2260 kJ.
Nitrogen boils at 77 K. Oxygen boils at 90.19 K. Ethanol boils at 78.37 °C. Mercury melts at 234.32 K.

Evaporation causes cooling. Sweating reduces body temperature because evaporation causes cooling.
Pressure cookers raise the boiling point of water. Salt lowers the freezing point of water.

Sublimation is a phase change from solid directly to gas. Dry ice is solid carbon dioxide. Dry ice sublimes at -78.5 °C.
"""

PHASE_NOTES_V2 = PHASE_NOTES_V1 + """
Supercooled water can stay liquid below 0 °C until it is disturbed. Helium boils at 4.22 K.
Tungsten melts at 3422 °C, the highest melting point of any metal. Iron melts at 1538 °C.
Heat flows from hotter objects to colder objects. Insulation reduces heat loss.
"""


def sensor_rows(start: datetime, hours: int, seed: int, offset_hours: int = 0) -> list[dict]:
    rng = np.random.default_rng(seed)
    rows = []
    heater = 40.0
    boiler_history = [60.0, 60.0, 60.0]
    power_history = [40.0, 40.0, 40.0]
    for h in range(hours):
        t = offset_hours + h
        ambient = 12 + 6 * math.sin(2 * math.pi * (t % 24) / 24 - math.pi / 2) + rng.normal(0, 0.4)
        heater = float(np.clip(heater + rng.normal(0, 3.0) + 0.05 * (40 - heater), 5, 90))
        power_history.append(heater)
        # boiler temperature follows heater power with a two-hour lag (Granger-causal structure)
        boiler = 0.55 * boiler_history[-1] + 0.6 * power_history[-3] + 0.15 * ambient + rng.normal(0, 0.8)
        boiler_history.append(boiler)
        pressure = 101.3 + 0.9 * (boiler - 60) + rng.normal(0, 0.6)
        rows.append({
            "timestamp": (start + timedelta(hours=t)).strftime("%Y-%m-%dT%H:%M:%S"),
            "ambient_temp_c": round(ambient, 3), "heater_power_kw": round(heater, 3), "boiler_temp_c": round(boiler, 3),
            "pressure_kpa": round(pressure, 3), "flow_rate_l_min": round(20 + rng.normal(0, 1.5), 3),
            "vibration_mm_s": round(abs(rng.normal(2.0, 0.6)), 3),
        })
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    import csv

    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_pdf(path: Path, title: str, paragraphs: list[str]) -> None:
    """A minimal, valid single-font PDF with real text objects (extractable by any PDF reader)."""
    lines: list[str] = [title, ""]
    for p in paragraphs:
        words, current = p.split(), ""
        for w in words:
            if len(current) + len(w) + 1 > 85:
                lines.append(current)
                current = w
            else:
                current = f"{current} {w}".strip()
        lines.extend([current, ""])
    pages = [lines[i:i + 46] for i in range(0, len(lines), 46)]

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1", "replace").decode("latin-1")

    objects: list[bytes] = []
    kids = []
    font_obj = 3
    for page_lines in pages:
        content = "BT /F1 11 Tf 56 790 Td 15 TL " + " ".join(f"({esc(line)}) Tj T*" for line in page_lines) + " ET"
        stream = zlib.compress(content.encode("latin-1"))
        objects.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream")
        objects.append(None)  # page placeholder, filled below
        kids.append(len(objects))
    body_objects = [b"<< /Type /Catalog /Pages 2 0 R >>", None, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    offset = len(body_objects)
    page_refs = []
    final = list(body_objects)
    for i in range(len(pages)):
        content_num = offset + 2 * i + 1
        page_num = offset + 2 * i + 2
        final.append(objects[2 * i])
        final.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 %d 0 R >> >> "
                     b"/Contents %d 0 R >>" % (font_obj, content_num))
        page_refs.append(page_num)
    final[1] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % r for r in page_refs) + b"] /Count %d >>" % len(page_refs)
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    xref = []
    for num, obj in enumerate(final, start=1):
        xref.append(len(out))
        out += b"%d 0 obj\n" % num + obj + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(final) + 1)
    for pos in xref:
        out += b"%010d 00000 n \n" % pos
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info << /Title (%s) /Producer (GENII-CONTINUAL samples) >> >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(final) + 1, esc(title).encode("latin-1"), start)
    path.write_bytes(bytes(out))


def write_png(path: Path, width: int, height: int, kind: int) -> None:
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), (10 + kind * 30, 20, 60))
    draw = ImageDraw.Draw(img)
    for i in range(0, width, 8):
        draw.line([(i, 0), (i, height)], fill=(i % 255, 80 + kind * 40, 200 - i % 150))
    draw.ellipse([width // 4, height // 4, 3 * width // 4, 3 * height // 4], outline=(255, 200, 40), width=3)
    img.save(path, format="PNG", optimize=True)


def write_wav(path: Path, freq: float, seconds: float = 3.0, rate: int = 8000) -> None:
    t = np.arange(int(seconds * rate)) / rate
    signal = 0.5 * np.sin(2 * np.pi * freq * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((signal * 32767).astype("<i2").tobytes())


def main(root: Path | str | None = None) -> Path:
    root = Path(root) if root else ROOT
    if root.exists():
        shutil.rmtree(root)
    c1, c2, c3 = (root / f"cycle_{i}" for i in (1, 2, 3))

    # ---------------------------------------------------------------- cycle 1
    (c1 / "physics").mkdir(parents=True)
    with open(c1 / "physics" / "observations.jsonl", "w", encoding="utf-8") as handle:
        for row in physics_observations(360, 1):
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (c1 / "physics" / "phase_changes.md").write_text(PHASE_NOTES_V1, encoding="utf-8")

    (c1 / "materials").mkdir()
    write_csv(c1 / "materials" / "materials_si.csv", [
        {"material": m, "category": c, "density_kg_m3": d, "melting_point_k": mp, "thermal_conductivity_w_mk": k,
         "youngs_modulus_gpa": e} for m, c, d, mp, k, e in MATERIALS])

    (c1 / "sensors").mkdir()
    start = datetime(2026, 11, 1)
    write_csv(c1 / "sensors" / "plant_sensors.csv", sensor_rows(start, 1200, 7))

    (c1 / "mathematics").mkdir()
    constants = [
        ("speed of light", "c", 299792458, "m/s", "The speed of light in vacuum is exactly 299792458 m/s."),
        ("Planck constant", "h", 6.62607015e-34, "J s", "The Planck constant relates photon energy to frequency."),
        ("gravitational acceleration", "g", 9.80665, "m/s2", "Standard gravity is 9.80665 m/s2."),
        ("Avogadro constant", "NA", 6.02214076e23, "1/mol", "The Avogadro constant counts entities per mole."),
        ("Boltzmann constant", "k", 1.380649e-23, "J/K", "The Boltzmann constant links temperature and energy."),
        ("elementary charge", "e", 1.602176634e-19, "C", "The elementary charge is the charge of a proton."),
        ("pi", "π", 3.141592653589793, "1", "Pi is the ratio of a circle's circumference to its diameter."),
        ("Euler number", "e", 2.718281828459045, "1", "Euler's number is the base of the natural logarithm."),
        ("golden ratio", "φ", 1.618033988749895, "1", "The golden ratio equals (1 + sqrt 5) / 2."),
        ("gas constant", "R", 8.314462618, "J/(mol K)", "The molar gas constant appears in the ideal gas law."),
        ("standard atmosphere", "atm", 101325, "Pa", "One standard atmosphere is 101325 Pa."),
        ("absolute zero", "T0", 0, "K", "Absolute zero is 0 K, the lowest possible temperature."),
    ]
    with open(c1 / "mathematics" / "constants.jsonl", "w", encoding="utf-8") as handle:
        for name, symbol, value, unit, desc in constants:
            handle.write(json.dumps({"name": name, "symbol": symbol, "value": value, "unit": unit, "note": desc},
                                    ensure_ascii=False) + "\n")
    theorems = {"collection": "Elementary results", "statements": [
        "The Pythagorean theorem is a statement about right triangles.",
        "The square of the hypotenuse equals the sum of the squares of the other two sides.",
        "Euclid proved that there are infinitely many prime numbers.",
        "A prime number is a natural number greater than 1 with no divisors other than 1 and itself.",
        "The derivative of a constant is zero.", "The integral is the inverse of the derivative.",
        "The sum of the angles of a triangle is 180 degrees in Euclidean geometry.",
        "The area of a circle is proportional to the square of its radius.",
        "Exponential growth causes doubling at a fixed interval.",
        "The number e is the limit of (1 + 1/n)^n as n grows.",
    ]}
    (c1 / "mathematics" / "theorems.json").write_text(json.dumps(theorems["statements"], indent=1), encoding="utf-8")

    (c1 / "chemistry").mkdir()
    elements = [("Hydrogen", "H", 1, 0.00008988, 13.99, "nonmetal"), ("Helium", "He", 2, 0.0001785, 0.95, "noble gas"),
                ("Carbon", "C", 6, 2.267, 3823, "nonmetal"), ("Nitrogen", "N", 7, 0.0012506, 63.15, "nonmetal"),
                ("Oxygen", "O", 8, 0.001429, 54.36, "nonmetal"), ("Aluminium", "Al", 13, 2.70, 933.47, "metal"),
                ("Silicon", "Si", 14, 2.329, 1687, "metalloid"), ("Iron", "Fe", 26, 7.874, 1811, "metal"),
                ("Copper", "Cu", 29, 8.96, 1357.77, "metal"), ("Zinc", "Zn", 30, 7.14, 692.68, "metal"),
                ("Silver", "Ag", 47, 10.49, 1234.93, "metal"), ("Tin", "Sn", 50, 7.265, 505.08, "metal"),
                ("Tungsten", "W", 74, 19.25, 3695, "metal"), ("Platinum", "Pt", 78, 21.45, 2041.4, "metal"),
                ("Gold", "Au", 79, 19.30, 1337.33, "metal"), ("Mercury", "Hg", 80, 13.534, 234.32, "metal"),
                ("Lead", "Pb", 82, 11.34, 600.61, "metal"), ("Uranium", "U", 92, 19.1, 1405.3, "metal")]
    xml = ['<?xml version="1.0" encoding="UTF-8"?>', '<periodic_table source="sample">']
    for name, sym, z, rho, mp, cat in elements:
        xml.append(f'  <element symbol="{sym}"><name>{name}</name><atomic_number>{z}</atomic_number>'
                   f'<density_g_cm3>{rho}</density_g_cm3><melting_point_k>{mp}</melting_point_k>'
                   f'<category>{cat}</category></element>')
    xml.append("</periodic_table>")
    (c1 / "chemistry" / "elements.xml").write_text("\n".join(xml), encoding="utf-8")

    # ---------------------------------------------------------------- cycle 2
    (c2 / "materials").mkdir(parents=True)
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "properties"
    ws.append(["Material", "Class", "Density (g/cm3)", "Melting point (°F)", "Thermal conductivity (W/mK)"])
    for m, c, d, mp, k, _ in MATERIALS[:20]:
        name = {"Aluminium": "Aluminum", "Carbon steel": "Carbon Steel"}.get(m, m)
        melting_f = (mp - 273.15) * 9 / 5 + 32
        if m == "Lead":
            melting_f = 650.0  # disagrees with the SI table (621.4 °F): becomes a contested claim
        ws.append([name, c, round(d / 1000, 4), round(melting_f, 2), k])
    wb.save(c2 / "materials" / "materials_imperial.xlsx")

    import docx

    doc = docx.Document()
    doc.core_properties.title = "Common engineering alloys"
    doc.core_properties.author = "AUREOM.AI materials group"
    doc.add_heading("Common engineering alloys", 1)
    for p in ["Brass is an alloy of copper and zinc. Brass is used in musical instruments.",
              "Bronze is an alloy of copper and tin. Bronze has a density of 8.8 g/cm3.",
              "Stainless steel contains chromium and nickel. Stainless steel is used in kitchen equipment.",
              "Duralumin is an alloy of aluminium and copper. Duralumin is used in aircraft structures.",
              "Solder is an alloy of tin and lead. Solder melts at 183 °C."]:
        doc.add_paragraph(p)
    table = doc.add_table(rows=1, cols=3)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text, table.rows[0].cells[2].text = "Alloy", "Base metal", "Density (g/cm3)"
    for alloy, base, rho in [("Brass", "Copper", 8.53), ("Bronze", "Copper", 8.8), ("Duralumin", "Aluminium", 2.78),
                             ("Solder", "Tin", 8.4), ("Stainless steel", "Iron", 8.0)]:
        cells = table.add_row().cells
        cells[0].text, cells[1].text, cells[2].text = alloy, base, str(rho)
    doc.save(c2 / "materials" / "alloys.docx")

    (c2 / "sensors").mkdir()
    write_csv(c2 / "sensors" / "plant_sensors.csv", sensor_rows(start, 1200, 7) + sensor_rows(start, 600, 8, 1200))

    (c2 / "physics").mkdir()
    write_pdf(c2 / "physics" / "thermodynamics_reader.pdf", "Thermodynamics reader", [
        "Heat flows from hotter objects to colder objects. Temperature is measured in kelvin.",
        "The first law states that energy is conserved. Friction causes heat in moving machinery.",
        "Water boils at 100 °C at sea level. Nitrogen boils at 77 K. Ice melts at 0 °C.",
        "Pressure is inversely proportional to volume for an ideal gas at constant temperature.",
        "Copper has a thermal conductivity of 401 W/(m·K). Gold has a density of 19.3 g/cm3.",
        "Lead melts at 327.5 °C. Tin melts at 231.9 °C. Aluminium melts at 660.3 °C.",
    ])
    with open(c2 / "physics" / "observations_batch2.jsonl", "w", encoding="utf-8") as handle:
        for row in physics_observations(160, 1001, seed_offset=1):
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    (c2 / "engineering").mkdir()
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = []
    rng = np.random.default_rng(5)
    for i in range(400):
        m, _, _, _, _, e = MATERIALS[rng.integers(0, 16)]
        length = float(rng.uniform(0.5, 3.0))
        load = float(rng.uniform(1, 20))
        inertia = 8.33e-6
        deflection = load * 1e3 * length ** 3 / (48 * e * 1e9 * inertia) * 1e3 * float(rng.normal(1, 0.03))
        rows.append({"test_id": i + 1, "material": m, "length_m": round(length, 3), "load_kn": round(load, 3),
                     "deflection_mm": round(deflection, 4), "temperature_c": round(float(rng.normal(21, 2)), 2)})
    pq.write_table(pa.Table.from_pylist(rows), c2 / "engineering" / "beam_tests.parquet", compression="zstd")

    # ---------------------------------------------------------------- cycle 3
    (c3 / "physics").mkdir(parents=True)
    (c3 / "physics" / "phase_changes.md").write_text(PHASE_NOTES_V2, encoding="utf-8")
    (c3 / "scientific").mkdir()
    import h5py

    wavelengths = np.linspace(400, 700, 64)
    with h5py.File(c3 / "scientific" / "spectra.h5", "w") as handle:
        handle.attrs["instrument"] = "sample spectrometer"
        handle.attrs["units"] = "absorbance"
        spectra = np.stack([np.exp(-((wavelengths - c) / 25) ** 2) + RNG.normal(0, 0.01, 64)
                            for c in RNG.uniform(450, 650, 120)])
        handle.create_dataset("absorbance", data=spectra.astype(np.float32))
        handle.create_dataset("wavelength_nm", data=wavelengths)
    (c3 / "media").mkdir()
    for i in range(4):
        write_png(c3 / "media" / f"micrograph_{i + 1}.png", 64, 48, i)
    for i, f in enumerate([220.0, 440.0, 880.0]):
        write_wav(c3 / "media" / f"tone_{i + 1}.wav", f)
    (c3 / "laboratory").mkdir()
    connection = sqlite3.connect(c3 / "laboratory" / "lab_inventory.db")
    connection.execute("CREATE TABLE samples (sample_id TEXT PRIMARY KEY, material TEXT, mass_g REAL, received TEXT)")
    for i in range(60):
        m = MATERIALS[i % len(MATERIALS)][0]
        connection.execute("INSERT INTO samples VALUES (?, ?, ?, ?)",
                           (f"S{i + 1:04d}", m, round(float(RNG.uniform(5, 500)), 2), f"2026-12-{1 + i % 20:02d}"))
    connection.commit()
    connection.close()
    (c3 / "vectors").mkdir()
    np.save(c3 / "vectors" / "material_embeddings.npy", RNG.normal(size=(80, 96)).astype(np.float32))
    with open(c3 / "physics" / "observations_batch3.jsonl", "w", encoding="utf-8") as handle:
        for row in physics_observations(120, 2001, seed_offset=2):
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    total = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
    print(f"wrote {sum(1 for f in root.rglob('*') if f.is_file())} files, {total / 1024:.0f} KiB, under {root}")
    return root


if __name__ == "__main__":
    import sys

    main(sys.argv[1] if len(sys.argv) > 1 else None)
