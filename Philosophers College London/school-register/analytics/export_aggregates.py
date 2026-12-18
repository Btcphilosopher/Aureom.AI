#!/usr/bin/env python3
"""Export the School Register's anonymised aggregate statistics as CSV files for analysis.

Only the aggregate report is requested (`/api/reports/summary?anonymise=true`): counts by school,
year group, academic year and category, with cells below the small-number threshold suppressed.
No names, dates of birth or Child IDs are retrieved or written. The request is made under the
signed-in user's own permissions and is recorded in the audit log like any other report.

    python3 analytics/export_aggregates.py --api http://localhost:8000 --email dpo@pcl-demo.example --out ./aggregates
    python3 analytics/export_aggregates.py ... --institution <uuid> --year <academic-year-uuid>

The password is read from PCL_PASSWORD or prompted for; an MFA code is prompted for when required.
Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Fields that would identify a child. Their presence in an aggregate export is treated as an error.
IDENTIFYING_KEYS = {"child_id", "student_id", "legal_name", "name", "date_of_birth", "upn", "legal_surname"}


def call(api: str, path: str, token: str | None = None, body: dict | None = None, params: dict | None = None):
    url = api.rstrip("/") + "/api" + path
    if params:
        url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        raise SystemExit(f"{e.code} from {path}: {detail}") from None


def sign_in(api: str, email: str) -> str:
    password = os.environ.get("PCL_PASSWORD") or getpass.getpass(f"Password for {email}: ")
    res = call(api, "/auth/login", body={"email": email, "password": password})
    if res.get("mfa_required"):
        code = input("Authenticator code: ").strip()
        res = call(api, "/auth/mfa/verify", body={"challenge": res["mfa_challenge"], "code": code})
    return res["access_token"]


def write_rows(path: Path, rows: list[dict]) -> int:
    if not rows:
        return 0
    leaked = IDENTIFYING_KEYS & {k for r in rows for k in r}
    if leaked:
        raise SystemExit(f"Refusing to write {path.name}: identifying fields present ({', '.join(sorted(leaked))})")
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default=os.environ.get("PCL_API", "http://localhost:8000"))
    ap.add_argument("--email", required=True)
    ap.add_argument("--institution", help="Limit to one institution (UUID); default: everything in your scope")
    ap.add_argument("--year", help="Academic year (UUID); default: current")
    ap.add_argument("--out", default="aggregates", help="Output directory")
    args = ap.parse_args()

    token = sign_in(args.api, args.email)
    try:
        summary = call(args.api, "/reports/summary", token,
                       params={"anonymise": "true", "institution_id": args.institution, "academic_year_id": args.year})
    finally:
        call(args.api, "/auth/logout", token, body={})

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    written["population"] = write_rows(out / "population.csv", summary["population"]["rows"])
    for section in ("year_groups", "progression", "examinations", "transfers", "alumni"):
        written[section] = write_rows(out / f"{section}.csv", summary.get(section) or [])
    att = summary.get("attendance") or {}
    for section in ("weekly_trend", "by_class", "by_code"):
        written[f"attendance_{section}"] = write_rows(out / f"attendance_{section}.csv", att.get(section) or [])
    if att.get("overall"):
        written["attendance_overall"] = write_rows(out / "attendance_overall.csv", [att["overall"]])

    threshold = summary["population"].get("small_cell_threshold")
    print(f"Wrote anonymised aggregates to {out}/ (cells below {threshold} suppressed):")
    for name, n in written.items():
        if n:
            print(f"  {name}.csv  {n} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
