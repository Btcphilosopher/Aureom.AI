"""Fictional demonstration data.

EVERY school, child, adult, address, telephone number and email address created here is
invented. Postcodes use the non-geographic "ZZ" area, telephone numbers use Ofcom's
drama ranges (07700 900xxx) and emails use the reserved example.com / .example domains.
All rows are flagged is_demo so they can be identified and removed.

The data is generated through the same service layer the API uses, so the demo also
exercises the real workflows: admissions, progression runs, transfers, leaving and alumni.

Featured children
-----------------
* Amara Lindqvist: Reception to Year 3 at Northgate Primary, transfers to Riverside Primary
  mid-Year 3, completes primary there, and is admitted to Philosopher's College Academy for
  Year 7 through the admissions workflow (duplicate check links her existing record). One
  Child ID throughout.
* Theo Abernathy: Year 7 to Year 13 at the Academy, GCSE and A level results from the PCL
  examination system, leaves to the alumni register.
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app import models as m
from app.security import catalogue
from app.security.access import build_principal
from app.security.passwords import hash_password
from app.services import (
    academic,
    academic_years,
    admissions,
    audit,
    governance,
    guardians,
    identity,
    leaving,
    students,
    transfers,
)
from app.services import attendance as att

DEMO_PASSWORD = "Demo-Register-2026"
DOMAIN = "pcl-demo.example"
RNG = random.Random(20260901)

FIRST_NAMES = [
    "Aaliyah", "Adam", "Aiden", "Alfie", "Alice", "Amelia", "Anaya", "Archie", "Arlo", "Aria", "Ava", "Axel",
    "Beatrix", "Benjamin", "Bodhi", "Callum", "Chloe", "Daisy", "Dylan", "Edith", "Eleanor", "Elijah", "Elsie",
    "Emil", "Erin", "Ezra", "Felix", "Florence", "Freya", "Gabriel", "Grace", "Hamza", "Harper", "Harrison",
    "Hazel", "Henry", "Ibrahim", "Ida", "Imogen", "Isaac", "Ivy", "Jacob", "Jasper", "Jude", "Kai", "Kian",
    "Layla", "Leo", "Lila", "Louis", "Luca", "Lyra", "Maeve", "Malik", "Matilda", "Maya", "Mila", "Milo",
    "Nadia", "Niamh", "Noah", "Nora", "Olive", "Omar", "Oscar", "Otis", "Penelope", "Phoebe", "Priya", "Quinn",
    "Ravi", "Reuben", "Rosa", "Rowan", "Ruby", "Sami", "Sienna", "Sofia", "Stanley", "Tara", "Toby", "Una",
    "Vera", "Wilfred", "Willow", "Xander", "Yara", "Yusuf", "Zara", "Zain",
]
SURNAMES = [
    "Achterberg", "Adebayo", "Ashworth", "Balogun", "Barraclough", "Bellamy", "Bhatt", "Blackwood", "Calloway",
    "Castellano", "Chaudhry", "Coleridge", "Dalloway", "Delacroix", "Desai", "Drummond", "Eastwood", "Ellison",
    "Fairbairn", "Farrow", "Fenwick", "Fitzgerald", "Galloway", "Garside", "Greenhalgh", "Hargreaves",
    "Hawthorne", "Holloway", "Ingram", "Iqbal", "Jarrow", "Kaminski", "Kendrick", "Kowalczyk", "Langley",
    "Lockwood", "Lombardi", "Macaulay", "Mahmood", "Marchetti", "Mensah", "Merriweather", "Nakamura",
    "Northcott", "Novak", "Okafor", "Oyelaran", "Pemberton", "Petrakis", "Quigley", "Radcliffe", "Rahman",
    "Ravensworth", "Rossiter", "Saddler", "Sandoval", "Sherwood", "Silvestri", "Somerville", "Szabo",
    "Thackeray", "Thornbury", "Underhill", "Varga", "Vasquez", "Wainwright", "Westbrook", "Whitlock",
    "Winterbourne", "Yildiz", "Zielinski",
]
LANGUAGES = ["English"] * 14 + ["Polish", "Urdu", "Bengali", "Yoruba", "Portuguese", "Arabic", "Spanish", "Italian"]
STREETS = ["Lantern Row", "Quill Street", "Orchard Mews", "Beacon Lane", "Foundry Close", "Willow Walk",
           "Larkspur Road", "Meridian Way", "Cobble Yard", "Heron Crescent"]


# ----------------------------------------------------------------------------------------
# Small generators
# ----------------------------------------------------------------------------------------
def _postcode() -> str:
    return f"ZZ{RNG.randint(1, 9)} {RNG.randint(1, 9)}{RNG.choice('ABDEFGHJLNPQRSTUWXY')}{RNG.choice('ABDEFGHJLNPQRSTUWXY')}"


def _phone() -> str:
    return f"07700 900{RNG.randint(0, 999):03d}"


def _dob_for(code: str, academic_start_year: int) -> date:
    """A date of birth giving the usual age on 31 August for the year group."""
    age = admissions.EXPECTED_AGE[code]
    start = date(academic_start_year - age - 1, 9, 1)
    return start + timedelta(days=RNG.randint(0, 364))


def _address() -> dict[str, str]:
    return {"address_line1": f"{RNG.randint(1, 140)} {RNG.choice(STREETS)}", "town": "London", "postcode": _postcode()}


_email_counter = 0


def _guardian_payload(surname: str, address: dict[str, str], primary: bool) -> dict[str, Any]:
    global _email_counter
    _email_counter += 1
    first = RNG.choice(["Alex", "Sam", "Jordan", "Morgan", "Robin", "Casey", "Jamie", "Taylor", "Avery", "Charlie",
                        "Leslie", "Kerry", "Dana", "Francis", "Hilary", "Lee"])
    return {
        "title": RNG.choice(["Mx", "Ms", "Mr", "Mrs", "Dr"]), "first_name": first, "surname": surname,
        "email": f"{first.lower()}.{surname.lower()}.{_email_counter}@example.com", "phone_primary": _phone(),
        "preferred_contact_method": RNG.choice(["EMAIL", "EMAIL", "PHONE", "SMS", "APP"]),
        "relationship_type": RNG.choice(["Mother", "Father", "Parent"]) if primary else RNG.choice(
            ["Mother", "Father", "Parent", "Grandparent", "Step-parent"]),
        "has_parental_responsibility": primary or RNG.random() < 0.7, "is_emergency_contact": True,
        "contact_priority": 1 if primary else 2, "can_collect": True, "lives_with_child": primary,
        **address,
    }


# ----------------------------------------------------------------------------------------
# Seeder
# ----------------------------------------------------------------------------------------
class DemoSeeder:
    def __init__(self, db: Session, verbose: bool = True, small: bool = False):
        """`small` builds the same scenarios with fewer pupils (used by the automated tests)."""
        self.db = db
        self.small = small
        if small:
            self.PER_CLASS = {"NGP": 3, "RSP": 3, "PCA": 4, "EEY": 4}
        self.verbose = verbose
        today = date.today()
        self.today = today
        self.S = today.year if today.month >= 9 else today.year - 1  # start year of the current academic year
        self.years = list(range(self.S - 7, self.S + 1))
        self.inst: dict[str, m.Institution] = {}
        self.yg: dict[tuple[str, str], m.YearGroup] = {}
        self.ay: dict[tuple[str, int], m.AcademicYear] = {}
        self.teachers: dict[tuple[str, str, str], m.User] = {}  # (school, yg code, class name) -> user
        self.subjects: dict[tuple[str, str], m.AcademicSubject] = {}
        self.users: dict[str, m.User] = {}
        self.featured: dict[str, m.Student] = {}
        self.p = None  # principal used for all service calls

    def log(self, msg: str) -> None:
        if self.verbose:
            print(f"  · {msg}", flush=True)

    # -- reference data ------------------------------------------------------------------
    def reference_data(self) -> None:
        db = self.db
        perms = {}
        for code, (desc, sensitive) in catalogue.PERMISSIONS.items():
            perms[code] = m.Permission(code=code, description=desc, is_sensitive=sensitive)
            db.add(perms[code])
        db.flush()
        self.roles = {}
        for code, (name, desc, plist) in catalogue.ROLES.items():
            r = m.Role(code=code, name=name, description=desc)
            r.permissions = [perms[p] for p in plist]
            db.add(r)
            self.roles[code] = r
        db.add(m.IdScheme(name="Philosopher's College London Child ID", prefix="PCL", digits=8, separator="-",
                          check_digit=False, allocation="SEQUENTIAL", is_default=True))
        db.flush()
        att.ensure_codes(db)
        governance.ensure_retention_defaults(db)

    def hierarchy(self) -> None:
        db = self.db
        net = m.InstitutionGroup(name="Philosopher's College London Schools Network", code="PCL-NET", level="NETWORK",
                                 is_demo=True)
        db.add(net)
        db.flush()
        auth = m.InstitutionGroup(name="London Area (Demo Authority)", code="PCL-LDN", level="AUTHORITY",
                                  parent_id=net.id, is_demo=True)
        db.add(auth)
        db.flush()
        north = m.InstitutionGroup(name="Northbank Learning Trust", code="NLT", level="GROUP", parent_id=auth.id,
                                   is_demo=True)
        thames = m.InstitutionGroup(name="Thameside Schools Partnership", code="TSP", level="GROUP", parent_id=auth.id,
                                    is_demo=True)
        db.add_all([north, thames])
        db.flush()
        self.groups = {"NET": net, "LDN": auth, "NLT": north, "TSP": thames}
        spec = [
            ("NGP", "Northgate Primary School", "PRIMARY", north, "Dr R. Okonjo"),
            ("RSP", "Riverside Primary School", "PRIMARY", thames, "Mr D. Achterberg"),
            ("PCA", "Philosopher's College Academy", "SECONDARY", north, "Ms L. Ferreira"),
            ("EEY", "Elmfield Early Years Centre", "NURSERY", thames, "Mrs P. Ingram"),
        ]
        for code, name, itype, group, head in spec:
            i = m.Institution(
                name=name, code=code, institution_type=itype, group_id=group.id,
                address=f"{RNG.randint(1, 60)} {RNG.choice(STREETS)}, London {_postcode()}",
                phone=f"020 7946 0{RNG.randint(100, 999)}", email=f"office@{code.lower()}.{DOMAIN}",
                headteacher=head, is_demo=True, settings={"admission_number_prefix": code},
            )
            db.add(i)
            self.inst[code] = i
        db.flush()
        main = m.Campus(institution_id=self.inst["PCA"].id, name="Main Campus", address="Quill Street site")
        sixth = m.Campus(institution_id=self.inst["PCA"].id, name="Sixth Form Centre", address="Beacon Lane site")
        db.add_all([main, sixth])
        db.flush()
        for dept, campus in [("Mathematics", main), ("English", main), ("Science", main), ("Humanities", main),
                             ("Sixth Form Studies", sixth)]:
            db.add(m.Department(institution_id=self.inst["PCA"].id, campus_id=campus.id, name=dept))
        db.add(m.Campus(institution_id=self.inst["NGP"].id, name="Northgate Main Site"))
        db.flush()
        for code, codes in [("NGP", ["R", "Y1", "Y2", "Y3", "Y4", "Y5", "Y6"]),
                            ("RSP", ["R", "Y1", "Y2", "Y3", "Y4", "Y5", "Y6"]),
                            ("PCA", ["Y7", "Y8", "Y9", "Y10", "Y11", "Y12", "Y13"]),
                            ("EEY", ["N"])]:
            for yg in academic_years.create_year_groups(db, self.inst[code], codes):
                self.yg[(code, yg.code)] = yg
        subj = {
            "NGP": [("ENG", "English", "CORE"), ("MAT", "Mathematics", "CORE"), ("SCI", "Science", "CORE"),
                    ("RDG", "Reading", "CORE"), ("ART", "Art & Design", "FOUNDATION")],
            "RSP": [("ENG", "English", "CORE"), ("MAT", "Mathematics", "CORE"), ("SCI", "Science", "CORE"),
                    ("RDG", "Reading", "CORE"), ("MUS", "Music", "FOUNDATION")],
            "PCA": [("ENG", "English Language", "CORE"), ("ENL", "English Literature", "CORE"),
                    ("MAT", "Mathematics", "CORE"), ("SCI", "Combined Science", "CORE"), ("HIS", "History", "HUMANITIES"),
                    ("GEO", "Geography", "HUMANITIES"), ("FRE", "French", "LANGUAGES"), ("PHI", "Philosophy", "HUMANITIES"),
                    ("CMP", "Computing", "TECHNOLOGY"), ("BIO", "Biology", "SCIENCE"), ("CHE", "Chemistry", "SCIENCE")],
            "EEY": [("CLL", "Communication & Language", "EYFS"), ("PSE", "Personal, Social & Emotional", "EYFS")],
        }
        for code, rows in subj.items():
            for scode, name, area in rows:
                s = m.AcademicSubject(institution_id=self.inst[code].id, code=scode, name=name, area=area)
                db.add(s)
                self.subjects[(code, scode)] = s
        db.flush()

    def _user(self, key: str, email: str, name: str, title: str, role: str, scope: str,
              target: m.Institution | m.InstitutionGroup | None = None) -> m.User:
        u = m.User(email=email, full_name=name, job_title=title, password_hash=self._pw, is_demo=True)
        self.db.add(u)
        self.db.flush()
        a = m.UserRoleAssignment(user_id=u.id, role_id=self.roles[role].id, scope_type=scope)
        if scope == "INSTITUTION":
            a.institution_id = target.id
        elif scope == "GROUP":
            a.group_id = target.id
        self.db.add(a)
        self.db.flush()
        self.users[key] = u
        return u

    def staff(self) -> None:
        self._pw = hash_password(DEMO_PASSWORD)
        inst, G = self.inst, self.groups
        self._user("admin", f"admin@{DOMAIN}", "Morgan Ashdown", "Network Systems Administrator", "SYSTEM_ADMIN", "GLOBAL")
        self._user("network", f"network.admin@{DOMAIN}", "Priya Fenwick", "Director of Network Operations",
                   "NETWORK_ADMIN", "GROUP", G["NET"])
        self._user("trust", f"trust.admin@{DOMAIN}", "Callum Rossiter", "Trust Data Manager", "NETWORK_ADMIN", "GROUP",
                   G["NLT"])
        self._user("head_ngp", f"head@ngp.{DOMAIN}", "Dr Rosa Okonjo", "Headteacher, Northgate Primary",
                   "SCHOOL_ADMIN", "INSTITUTION", inst["NGP"])
        self._user("reg_ngp", f"registrar@ngp.{DOMAIN}", "Jamie Thornbury", "Registrar, Northgate Primary",
                   "REGISTRAR", "INSTITUTION", inst["NGP"])
        self._user("reg_rsp", f"registrar@rsp.{DOMAIN}", "Avery Mensah", "Registrar, Riverside Primary",
                   "REGISTRAR", "INSTITUTION", inst["RSP"])
        self._user("reg_pca", f"registrar@pca.{DOMAIN}", "Leslie Kowalczyk", "Admissions Officer, the Academy",
                   "REGISTRAR", "INSTITUTION", inst["PCA"])
        self._user("head_pca", f"head@pca.{DOMAIN}", "Lucia Ferreira", "Principal, Philosopher's College Academy",
                   "SCHOOL_ADMIN", "INSTITUTION", inst["PCA"])
        self._user("senco_ngp", f"senco@ngp.{DOMAIN}", "Hilary Greenhalgh", "SENCO, Northgate Primary", "SENCO",
                   "INSTITUTION", inst["NGP"])
        self._user("dsl_ngp", f"dsl@ngp.{DOMAIN}", "Francis Underhill", "Designated Safeguarding Lead, Northgate",
                   "DSL", "INSTITUTION", inst["NGP"])
        self._user("dpo", f"dpo@{DOMAIN}", "Dana Whitlock", "Data Protection Officer", "DPO", "GLOBAL")
        self._user("auditor", f"auditor@{DOMAIN}", "Kerry Saddler", "Internal Auditor", "AUDITOR", "GLOBAL")
        self.p = build_principal(self.db, self.users["admin"])

        # One class teacher per class (class names repeat every year, so assignments are stable).
        n = 0
        for school, classes in [("NGP", ["Oak", "Ash"]), ("RSP", ["Kingfisher", "Heron"])]:
            for code in ["R", "Y1", "Y2", "Y3", "Y4", "Y5", "Y6"]:
                for cname in classes:
                    if school == "NGP" and code == "Y3" and cname == "Oak":
                        u = self._user("teacher_ngp", f"teacher@ngp.{DOMAIN}", "Hannah Rowe",
                                       "Class Teacher, Year 3 Oak", "TEACHER", "INSTITUTION", self.inst[school])
                    else:
                        n += 1
                        name = f"{RNG.choice(FIRST_NAMES)} {RNG.choice(SURNAMES)}"
                        u = self._user(f"t{n}", f"staff{n:03d}@{school.lower()}.{DOMAIN}", name,
                                       f"Class Teacher, {self.yg[(school, code)].name} {cname}", "TEACHER",
                                       "INSTITUTION", self.inst[school])
                    self.teachers[(school, code, cname)] = u
        for code in ["Y7", "Y8", "Y9", "Y10", "Y11", "Y12", "Y13"]:
            for suffix in ["N", "S"]:
                n += 1
                name = f"{RNG.choice(FIRST_NAMES)} {RNG.choice(SURNAMES)}"
                cname = f"{code[1:]}{suffix}"
                u = self._user(f"t{n}", f"staff{n:03d}@pca.{DOMAIN}", name, f"Form Tutor, {cname}", "TEACHER",
                               "INSTITUTION", self.inst["PCA"])
                self.teachers[("PCA", code, cname)] = u
        u = self._user("teacher_eey", f"keyworker@eey.{DOMAIN}", "Robin Sherwood", "Nursery Key Worker", "TEACHER",
                       "INSTITUTION", self.inst["EEY"])
        self.teachers[("EEY", "N", "Bluebells")] = u

    # -- academic structure ---------------------------------------------------------------
    CLASS_NAMES = {"NGP": ["Oak", "Ash"], "RSP": ["Kingfisher", "Heron"]}
    PER_CLASS = {"NGP": 8, "RSP": 8, "PCA": 10, "EEY": 12}

    def _class_names(self, school: str, code: str) -> list[str]:
        if school == "PCA":
            return [f"{code[1:]}N", f"{code[1:]}S"]
        if school == "EEY":
            return ["Bluebells"]
        return self.CLASS_NAMES[school]

    def _classes(self, school: str, year: m.AcademicYear) -> dict[tuple[str, str], m.SchoolClass]:
        rows = self.db.scalars(select(m.SchoolClass).where(m.SchoolClass.academic_year_id == year.id)).all()
        return {(c.year_group.code, c.name): c for c in rows}

    def _create_year(self, school: str, y: int, first: bool) -> m.AcademicYear:
        label = f"{y}/{(y + 1) % 100:02d}"
        prev = self.ay.get((school, y - 1))
        year = academic_years.create_academic_year(
            self.db, self.p, self.inst[school].id, label, date(y, 9, 1), date(y + 1, 7, 31),
            copy_classes_from=prev.id if prev else None, make_current=first,
        )
        if not prev:
            for code in [k[1] for k in self.yg if k[0] == school]:
                for cname in self._class_names(school, code):
                    cap = {"PCA": 14, "EEY": 16}.get(school, 12)
                    self.db.add(m.SchoolClass(institution_id=self.inst[school].id, academic_year_id=year.id,
                                              year_group_id=self.yg[(school, code)].id, name=cname, capacity=cap,
                                              room=f"{code}-{cname[:2].upper()}"))
            self.db.flush()
        for (code, cname), c in self._classes(school, year).items():
            t = self.teachers.get((school, code, cname))
            if t:
                self.db.add(m.TeacherAssignment(class_id=c.id, user_id=t.id, role="CLASS_TEACHER",
                                                start_date=year.start_date, end_date=year.end_date))
        self.db.flush()
        self.ay[(school, y)] = year
        return year

    def _new_child(self, school: str, code: str, y: int, cls: m.SchoolClass, start: date, route: str = "ADMISSION",
                   **identity_overrides) -> m.Student:
        surname = identity_overrides.pop("legal_surname", None) or RNG.choice(SURNAMES)
        data = {
            "legal_first_name": RNG.choice(FIRST_NAMES), "legal_surname": surname,
            "middle_names": RNG.choice([None, None, RNG.choice(FIRST_NAMES)]),
            "date_of_birth": _dob_for(code, y), "preferred_language": RNG.choice(LANGUAGES),
            "country": "United Kingdom", **_address(),
        }
        data.update(identity_overrides)
        st = students.create_student(self.db, self.p, self.inst[school], data, registration_date=start, is_demo=True)
        year = self.ay[(school, y)]
        students.enrol(self.db, self.p, st, self.inst[school], start, year, self.yg[(school, code)], cls,
                       entry_route=route, placement_reason=route if route != "MIGRATION" else "MIGRATION")
        addr = {k: data[k] for k in ("address_line1", "town", "postcode")}
        guardians.link_from_application(self.db, self.p, st, _guardian_payload(surname, addr, True), start, is_demo=True)
        if RNG.random() < 0.55:
            guardians.link_from_application(self.db, self.p, st, _guardian_payload(
                RNG.choice([surname, surname, RNG.choice(SURNAMES)]), addr, False), start, is_demo=True)
        return st

    def initial_population(self, y: int) -> None:
        for school in ["NGP", "RSP", "PCA"]:
            year = self._create_year(school, y, first=True)
            classes = self._classes(school, year)
            for (code, cname), cls in sorted(classes.items(), key=lambda kv: kv[1].year_group.ordinal):
                route = "ADMISSION" if code in {"R", "Y7"} else "MIGRATION"
                for _ in range(self.PER_CLASS[school]):
                    self._new_child(school, code, y, cls, date(y, 9, 1), route=route)
                if school == "NGP" and code == "R" and cname == "Oak":
                    self.featured["amara"] = self._new_child(
                        "NGP", "R", y, cls, date(y, 9, 1), legal_first_name="Amara", middle_names="Elise",
                        legal_surname="Lindqvist", preferred_language="English", date_of_birth=date(y - 4, 3, 14),
                        address_line1="14 Lantern Row", postcode="ZZ4 7LQ")
                if school == "PCA" and code == "Y7" and cname == "7N":
                    self.featured["theo"] = self._new_child(
                        "PCA", "Y7", y, cls, date(y, 9, 1), legal_first_name="Theo", middle_names="Rhys",
                        legal_surname="Abernathy", date_of_birth=date(y - 11, 1, 22), address_line1="3 Heron Crescent",
                        postcode="ZZ2 5HT")
        self.log(f"{y}/{(y + 1) % 100:02d}: initial register created for three schools")

    def progress(self, y: int) -> None:
        """Create academic year y for each school and run the end-of-year progression from y-1."""
        self.primary_leavers: list[m.Student] = []
        for school in ["NGP", "RSP", "PCA"]:
            prev = self.ay[(school, y - 1)]
            new = self._create_year(school, y, first=False)
            run = academic_years.create_progression_run(self.db, self.p, prev, new)
            decisions = self.db.scalars(select(m.ProgressionDecision).where(m.ProgressionDecision.run_id == run.id)).all()
            for d in decisions:
                mem = self.db.get(m.ClassMembership, d.from_membership_id)
                featured = d.student_id in {s.id for s in self.featured.values()}
                if school == "PCA" and mem.year_group.code == "Y11" and not featured and RNG.random() < 0.4:
                    academic_years.update_decision(self.db, self.p, d, "LEAVE", None,
                                                   "Leaving after GCSEs for college or apprenticeship")
            if y == self.S - 3 and school == "RSP":
                # One pupil repeats a year, agreed with the family.
                cand = [d for d in decisions if self.db.get(m.ClassMembership, d.from_membership_id).year_group.code == "Y2"
                        and d.student_id not in {s.id for s in self.featured.values()}]
                if cand:
                    academic_years.update_decision(self.db, self.p, cand[0], "REPEAT", None,
                                                   "Repeat agreed with parents after extended medical absence")
            academic_years.approve_run(self.db, self.p, run)
            academic_years.apply_run(self.db, self.p, run, make_target_current=True)
            if school in {"NGP", "RSP"}:
                leavers = self.db.scalars(
                    select(m.Student).join(m.LeavingRecord, m.LeavingRecord.student_id == m.Student.id).where(
                        m.LeavingRecord.institution_id == self.inst[school].id,
                        m.LeavingRecord.leaving_date == prev.end_date,
                        m.LeavingRecord.leaving_reason == "COMPLETED_PRIMARY")
                ).all()
                self.primary_leavers.extend(leavers)
        self.log(f"{y}/{(y + 1) % 100:02d}: progression applied")

    def intake(self, y: int) -> None:
        start = date(y, 9, 3)
        for school in ["NGP", "RSP"]:
            year = self.ay[(school, y)]
            for (code, _cname), cls in self._classes(school, year).items():
                if code == "R":
                    for _ in range(self.PER_CLASS[school]):
                        self._new_child(school, code, y, cls, start)
        # Academy Year 7: most places go to pupils completing primary within the network (same Child ID).
        year = self.ay[("PCA", y)]
        y7 = [c for (code, _), c in self._classes("PCA", year).items() if code == "Y7"]
        amara = self.featured.get("amara")
        pool = [s for s in self.primary_leavers if s.id != (amara.id if amara else None)]
        RNG.shuffle(pool)
        take = 4 if self.small else 12
        internal, slots = pool[:take], 0
        for st in internal:
            cls = y7[slots % 2]
            students.enrol(self.db, self.p, st, self.inst["PCA"], start, year, self.yg[("PCA", "Y7")], cls,
                           entry_route="ADMISSION")
            slots += 1
        for st in pool[take:]:
            lr = self.db.scalar(select(m.LeavingRecord).where(m.LeavingRecord.student_id == st.id).order_by(
                m.LeavingRecord.leaving_date.desc()))
            lr.destination_name = RNG.choice(["Kingsmead Secondary School (outside network)",
                                              "St Aldhelm's High School (outside network)"])
        while slots < 2 * self.PER_CLASS["PCA"]:
            self._new_child("PCA", "Y7", y, y7[slots % 2], start)
            slots += 1
        if amara and y == self.S:
            self._amara_secondary_admission(year)
        self.db.flush()

    def _amara_secondary_admission(self, year: m.AcademicYear) -> None:
        """Year 7 application to the Academy; the duplicate check finds her existing record and it is linked."""
        a = self.featured["amara"]
        reg = build_principal(self.db, self.users["reg_pca"])
        rel = self.db.scalars(select(m.StudentGuardianRelationship).where(
            m.StudentGuardianRelationship.student_id == a.id)).first()
        g = self.db.get(m.ParentGuardian, rel.guardian_id)
        adm = admissions.create(self.db, reg, self.inst["PCA"].id, {
            "legal_first_name": "Amara", "middle_names": "Elise", "legal_surname": "Lindqvist",
            "date_of_birth": a.date_of_birth, "preferred_language": "English", "address_line1": a.address_line1,
            "town": "London", "postcode": a.postcode, "previous_school": "Riverside Primary School",
            "proposed_year_group_id": self.yg[("PCA", "Y7")].id,
            "proposed_class_id": next(c.id for (code, n), c in self._classes("PCA", year).items() if n == "7N"),
            "proposed_admission_date": year.start_date + timedelta(days=2), "academic_year_id": year.id,
            "guardians": [{"first_name": g.first_name, "surname": g.surname, "email": g.email,
                           "phone_primary": g.phone_primary, "relationship_type": rel.relationship_type,
                           "is_emergency_contact": True, "has_parental_responsibility": True}],
        }, is_demo=True)
        admissions.submit(self.db, reg, adm)
        assert adm.status == "DUPLICATE_REVIEW", adm.status
        admissions.resolve_duplicate(self.db, reg, adm, "LINK_EXISTING", a.id,
                                     "Same child: completed Year 6 at Riverside Primary (network school). "
                                     "Existing Child ID retained.")
        admissions.approve(self.db, reg, adm)

    # -- in-year events ---------------------------------------------------------------------
    def _active_in(self, school: str, y: int, code: str) -> list[m.ClassMembership]:
        return self.db.scalars(select(m.ClassMembership).where(
            m.ClassMembership.academic_year_id == self.ay[(school, y)].id, m.ClassMembership.status == "ACTIVE",
            m.ClassMembership.year_group_id == self.yg[(school, code)].id)).all()

    def _transfer(self, student: m.Student, to: str, ttype: str, effective: date, code: str, reason: str,
                  categories: list[str], complete: bool = True) -> m.SchoolTransfer:
        y = effective.year if effective.month >= 9 else effective.year - 1
        target = [c for (yc, _), c in self._classes(to, self.ay[(to, y)]).items() if yc == code]
        target.sort(key=lambda c: students.class_occupancy(self.db, c.id))
        t = transfers.initiate(self.db, self.p, student, {
            "transfer_type": ttype, "to_institution_id": self.inst[to].id, "effective_date": effective,
            "reason": reason, "purpose": "Continuity of education at the receiving school",
            "record_categories": categories, "proposed_year_group_id": self.yg[(to, code)].id,
            "proposed_class_id": target[0].id,
        })
        transfers.submit(self.db, self.p, t)
        if complete:
            transfers.review(self.db, self.p, t, "START_REVIEW", None, None, None)
            transfers.review(self.db, self.p, t, "APPROVE", "Place confirmed", None, None)
            transfers.complete(self.db, self.p, t)
        return t

    def in_year_events(self, y: int) -> None:
        featured_ids = {s.id for s in self.featured.values()}
        # A routine within-network move between the two primaries each year.
        src, dst = ("NGP", "RSP") if y % 2 else ("RSP", "NGP")
        if date(y + 1, 1, 12) <= self.today:
            pool = [mm for mm in self._active_in(src, y, RNG.choice(["Y2", "Y4", "Y5"])) if mm.student_id not in featured_ids]
            if pool:
                mm = RNG.choice(pool)
                self._transfer(self.db.get(m.Student, mm.student_id), dst, "BETWEEN_GROUPS", date(y + 1, 1, 12),
                               mm.year_group.code, "Family relocated closer to the receiving school",
                               ["IDENTITY", "CONTACTS", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC", "REPORTS"])
        # Amara moves from Northgate to Riverside part-way through Year 3.
        if y == self.S - 4:
            self._transfer(self.featured["amara"], "RSP", "BETWEEN_GROUPS", date(y + 1, 2, 23), "Y3",
                           "Family moved house within London",
                           ["IDENTITY", "CONTACTS", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC", "REPORTS", "SUPPORT"])
        # A pupil moves abroad (out-of-network transfer with a secure package) and later re-applies.
        if y == self.S - 1:
            mm = [x for x in self._active_in("RSP", y, "Y3") if x.student_id not in featured_ids][0]
            st = self.db.get(m.Student, mm.student_id)
            t = transfers.initiate(self.db, self.p, st, {
                "transfer_type": "INTERNATIONAL", "effective_date": date(y + 1, 3, 20),
                "external_institution_name": "Escola Atlântico (fictional)", "external_institution_country": "Portugal",
                "external_contact": "secretaria@escola-atlantico.example", "reason": "Family relocating abroad",
                "purpose": "Continuity of education at the receiving school abroad",
                "record_categories": ["IDENTITY", "ENROLMENT_HISTORY", "ATTENDANCE", "REPORTS"],
            })
            transfers.submit(self.db, self.p, t)
            transfers.complete(self.db, self.p, t)
            self.returning_child = st
        # Mid-year departure for elective home education.
        if y == self.S - 2:
            mm = [x for x in self._active_in("NGP", y, "Y5") if x.student_id not in featured_ids][0]
            leaving.record_leaving(self.db, self.p, self.db.get(m.Enrolment, mm.enrolment_id), date(y + 1, 5, 15),
                                   "ELECTIVE_HOME_EDUCATION", note="Parents notified the school in writing.")

    # -- current-year scenarios -------------------------------------------------------------
    def current_year_scenarios(self) -> None:
        db, S = self.db, self.S
        featured_ids = {s.id for s in self.featured.values()}
        # Class change within Year 3 at Northgate.
        oak = self._classes("NGP", self.ay[("NGP", S)])[("Y3", "Ash")]
        mover = next(x for x in self._active_in("NGP", S, "Y3") if x.school_class.name == "Oak")
        students.change_placement(db, self.p, db.get(m.Enrolment, mover.enrolment_id),
                                  min(date(S, 11, 3), self.today), self.yg[("NGP", "Y3")], oak,
                                  "Rebalancing class sizes after mid-year admissions")
        # Legal name change with history retained.
        nc = next(x for x in self._active_in("NGP", S, "Y5") if x.student_id not in featured_ids)
        st = db.get(m.Student, nc.student_id)
        students.update_identity(db, self.p, st, {"legal_surname": "Merriweather"},
                                 "Change of name by deed poll; certified copy seen by the registrar.",
                                 change_type="NAME_CHANGE", evidence="Deed poll (certified copy)")
        # Pending transfer awaiting the receiving school.
        cand = next(x for x in self._active_in("NGP", S, "Y4") if x.student_id not in featured_ids)
        effective = self.today + timedelta(days=24)
        effective = effective if effective <= self.ay[("RSP", S)].end_date else self.today
        self._transfer(db.get(m.Student, cand.student_id), "RSP", "BETWEEN_GROUPS", effective, "Y4",
                       "Parents request a move to be nearer a sibling's school",
                       ["IDENTITY", "CONTACTS", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC"], complete=False)

        # Admissions in progress.
        year_ngp, year_rsp, year_pca = self.ay[("NGP", S)], self.ay[("RSP", S)], self.ay[("PCA", S)]
        adm_date = max(self.today + timedelta(days=7), year_ngp.start_date)

        def app(school, year, code, **kw):
            data = {"legal_first_name": RNG.choice(FIRST_NAMES), "legal_surname": RNG.choice(SURNAMES),
                    "date_of_birth": _dob_for(code, S), "preferred_language": "English", **_address(),
                    "proposed_year_group_id": self.yg[(school, code)].id, "academic_year_id": year.id,
                    "proposed_admission_date": adm_date, "guardians": []}
            data.update(kw)
            if not data["guardians"]:
                data["guardians"] = [{k: v for k, v in _guardian_payload(data["legal_surname"], _address(), True).items()
                                      if k in {"first_name", "surname", "email", "phone_primary", "relationship_type",
                                               "is_emergency_contact", "has_parental_responsibility"}}]
            principal = build_principal(db, self.users[{"NGP": "reg_ngp", "RSP": "reg_rsp", "PCA": "reg_pca"}[school]])
            a = admissions.create(db, principal, self.inst[school].id, data, is_demo=True)
            return a, principal

        a, pr = app("NGP", year_ngp, "R", notes="Family moved into the area in November.")
        admissions.submit(db, pr, a)  # VALIDATED (or DUPLICATE_REVIEW if a namesake exists)
        a, pr = app("RSP", year_rsp, "Y2")
        admissions.submit(db, pr, a)
        if a.status == "VALIDATED":
            admissions.decide(db, pr, a, "WAITING_LIST", "Year 2 is at capacity")
        a, pr = app("PCA", year_pca, "Y9", guardians=[{"first_name": "Charlie", "surname": "Bellamy",
                                                      "phone_primary": _phone(), "relationship_type": "Parent"}],
                    legal_surname="Bellamy")
        admissions.submit(db, pr, a)  # stays SUBMITTED: no emergency contact identified
        app("RSP", year_rsp, "Y1", notes="Draft: awaiting proof of address.")
        # A child who moved abroad last year re-applies with a new address: the check flags the earlier record.
        rc = self.returning_child
        a, pr = app("NGP", year_ngp, "Y4", legal_first_name=rc.legal_first_name, legal_surname=rc.legal_surname,
                    date_of_birth=rc.date_of_birth, previous_school="Escola Atlântico (fictional), Portugal",
                    notes="Returning from Portugal.")
        admissions.submit(db, pr, a)

        # A duplicate identity created by mistake (nickname, same date of birth) for the reconciliation queue.
        orig = db.get(m.Student, next(x for x in self._active_in("RSP", S, "Y2")
                                      if x.student_id not in featured_ids).student_id)
        students.create_student(db, self.p, self.inst["RSP"], {
            "legal_first_name": orig.legal_first_name[:3] if len(orig.legal_first_name) > 4 else orig.legal_first_name,
            "legal_surname": orig.legal_surname, "date_of_birth": orig.date_of_birth, "postcode": orig.postcode,
            "address_line1": orig.address_line1, "town": "London",
        }, registration_date=self.today - timedelta(days=20), is_demo=True)
        identity.scan_for_duplicates(db, self.p, None)

        # Nursery (current year only).
        year = self._create_year("EEY", S, first=True)
        cls = self._classes("EEY", year)[("N", "Bluebells")]
        for _ in range(self.PER_CLASS["EEY"]):
            self._new_child("EEY", "N", S, cls, date(S, 9, 7))

        # Data subject request.
        governance.create_dsr(db, build_principal(db, self.users["dpo"]), {
            "request_type": "ACCESS", "requester_name": "Parent of a Year 6 pupil (demo)",
            "requester_relationship": "Parent with parental responsibility", "student_id": self.featured["amara"].id,
            "received_on": self.today - timedelta(days=6), "description": "Copy of educational record requested.",
        })
        self.log("current-year scenarios: admissions, pending transfer, duplicate case, nursery, DSR")

    # -- attendance --------------------------------------------------------------------------
    def attendance(self) -> None:
        db = self.db
        codes = {c.code: c.id for c in db.scalars(select(m.AttendanceCode).where(m.AttendanceCode.institution_id.is_(None)))}
        detailed_years = {self.S} if self.small else {self.S, self.S - 1}
        featured_ids = {s.id for s in self.featured.values()}
        terms_by_year: dict[Any, list[m.Term]] = {}
        teacher_class = self._classes("NGP", self.ay[("NGP", self.S)])[("Y3", "Oak")].id
        # Newest placement first, so a boundary day belongs to the placement that starts on it.
        memberships = db.scalars(select(m.ClassMembership).order_by(m.ClassMembership.start_date.desc())).all()
        seen: set[tuple[Any, date, str]] = set()
        profile: dict[Any, tuple[float, bool]] = {}
        batch: list[dict[str, Any]] = []
        total = 0
        admin_id = self.users["admin"].id
        for mem in memberships:
            year = mem.academic_year
            if year.start_date.year not in detailed_years and mem.student_id not in featured_ids:
                continue
            if mem.student_id not in profile:
                r = RNG.random()
                rate = RNG.uniform(0.08, 0.16) if r < 0.12 else RNG.uniform(0.005, 0.05)
                profile[mem.student_id] = (rate, RNG.random() < 0.25)
            rate, mon_fri = profile[mem.student_id]
            if mem.student_id in featured_ids:
                rate, mon_fri = 0.025, False
            terms = terms_by_year.get(year.id)
            if terms is None:
                terms = db.scalars(select(m.Term).where(m.Term.academic_year_id == year.id)).all()
                terms_by_year[year.id] = terms
            term_lookup = [(t.start_date, t.end_date, t.id) for t in terms if t.term_type == "TERM"]
            end = min(mem.end_date or year.end_date, year.end_date, self.today)
            for d in academic_years.school_days(mem.start_date, end, terms):
                term_id = next((tid for a, b, tid in term_lookup if a <= d <= b), None)
                for session in ("AM", "PM"):
                    if d == self.today and (session == "PM" or mem.class_id == teacher_class):
                        continue  # today's register still to be taken
                    if (mem.enrolment_id, d, session) in seen:
                        continue
                    seen.add((mem.enrolment_id, d, session))
                    p_abs = rate * (1.8 if mon_fri and d.weekday() in (0, 4) else 1.0)
                    x = RNG.random()
                    if x < p_abs:
                        code = RNG.choices(["I", "I", "I", "M", "C", "O", "G", "N", "U", "R"],
                                           k=1)[0] if session == "AM" else "I"
                    elif x < p_abs + 0.02:
                        code = "L" if session == "AM" else "/"
                    elif x < p_abs + 0.025:
                        code = RNG.choice(["V", "P", "B"])
                    else:
                        code = "/"
                    batch.append({
                        "student_id": mem.student_id, "enrolment_id": mem.enrolment_id, "institution_id": mem.institution_id,
                        "academic_year_id": year.id, "class_id": mem.class_id, "term_id": term_id, "date": d,
                        "session": session, "code_id": codes[code],
                        "minutes_late": RNG.randint(3, 20) if code == "L" else None, "recorded_by_id": admin_id,
                    })
            if len(batch) > 20000:
                db.execute(insert(m.AttendanceRecord), batch)
                total += len(batch)
                batch = []
        if batch:
            db.execute(insert(m.AttendanceRecord), batch)
            total += len(batch)
        # Snapshot fields taken at leaving time are recomputed now that the marks exist.
        for lr in db.scalars(select(m.LeavingRecord)):
            lr.final_attendance = att.summary(db, m.AttendanceRecord.enrolment_id == lr.enrolment_id)
        audit.record(db, self.p, "seed.attendance_import", "attendance_record", None,
                     details={"marks": total, "note": "Fictional demonstration attendance"})
        self.log(f"attendance: {total:,} session marks")

    # -- academic records ----------------------------------------------------------------------
    def academic_records(self) -> None:
        db, S = self.db, self.S
        rows = []
        admin_id = self.users["admin"].id
        grades = ["Working towards", "Expected", "Expected", "Expected", "Greater depth"]
        for school, subs in [("NGP", ["ENG", "MAT", "RDG"]), ("RSP", ["ENG", "MAT", "RDG"]),
                             ("PCA", ["ENG", "MAT", "SCI", "HIS"])]:
            year = self.ay[(school, S)]
            for mem in db.scalars(select(m.ClassMembership).where(
                    m.ClassMembership.academic_year_id == year.id, m.ClassMembership.status == "ACTIVE")):
                for sc in subs:
                    on = min(date(S, 11, 20), self.today)
                    score = RNG.randint(18, 50)
                    rows.append({
                        "student_id": mem.student_id, "enrolment_id": mem.enrolment_id, "institution_id": year.institution_id,
                        "academic_year_id": year.id, "subject_id": self.subjects[(school, sc)].id,
                        "assessment_type": "SUMMATIVE", "title": "Autumn assessment", "assessed_on": on,
                        "score": score, "max_score": 50,
                        "grade": None if school == "PCA" else RNG.choice(grades),
                        "attainment": f"{RNG.randint(3, 8)}" if school == "PCA" else None, "recorded_by_id": admin_id,
                    })
        db.execute(insert(m.AssessmentRecord), rows)
        audit.record(db, self.p, "seed.assessment_import", "assessment_record", None, details={"records": len(rows)})

        # Examination results from the PCL examination system for the last three Year 11 / 13 cohorts.
        gcse = ["ENG", "ENL", "MAT", "SCI", "HIS", "GEO", "FRE", "CMP"]
        exam_count = 0
        for y in range(S - 3, S):
            year = self.ay[("PCA", y)]
            for code, qual, subs in [("Y11", "GCSE", gcse), ("Y13", "A Level", ["MAT", "PHI", "BIO", "CHE", "HIS"])]:
                mems = db.scalars(select(m.ClassMembership).where(
                    m.ClassMembership.academic_year_id == year.id,
                    m.ClassMembership.year_group_id == self.yg[("PCA", code)].id)).all()
                for mem in mems:
                    st = db.get(m.Student, mem.student_id)
                    chosen = subs if qual == "GCSE" else RNG.sample(subs, 3)
                    if st.id == self.featured["theo"].id and qual == "A Level":
                        chosen = ["MAT", "PHI", "HIS"]
                    for sc in chosen:
                        subj = self.subjects[("PCA", sc)]
                        grade = (RNG.choice(["9", "8", "7", "7", "6", "6", "5", "5", "4", "4", "3"]) if qual == "GCSE"
                                 else RNG.choice(["A*", "A", "A", "B", "B", "C", "C", "D"]))
                        if st.id == self.featured["theo"].id:
                            grade = {"GCSE": "8", "A Level": "A"}[qual] if sc != "PHI" else ("9" if qual == "GCSE" else "A*")
                        academic.add_exam_result(db, self.p, st, self.inst["PCA"].id, {
                            "subject_id": subj.id, "qualification": qual, "awarding_body": "Demo Awarding Body",
                            "series": f"Summer {y + 1}", "subject_title": subj.name, "grade": grade,
                            "awarded_on": date(y + 1, 8, 20 if qual == "GCSE" else 13),
                            "external_reference": f"PCLX-{y + 1}-{st.child_id}-{qual[:1]}{sc}",
                        }, source="PCL_EXAM_SYSTEM")
                        exam_count += 1
        self.log(f"academic: {len(rows)} assessments, {exam_count} examination results")

        # Featured children: annual reports every year, assessments and achievements.
        for key in ("amara", "theo"):
            st = self.featured[key]
            for mem in db.scalars(select(m.ClassMembership).where(m.ClassMembership.student_id == st.id).order_by(
                    m.ClassMembership.start_date)):
                year = mem.academic_year
                if year.end_date > self.today:
                    continue
                inst_code = next(c for c, i in self.inst.items() if i.id == mem.institution_id)
                teacher = self.teachers.get((inst_code, mem.year_group.code, mem.school_class.name if mem.school_class else ""))
                existing = db.scalar(select(m.AcademicReport.id).where(
                    m.AcademicReport.student_id == st.id, m.AcademicReport.academic_year_id == year.id))
                if existing:
                    continue
                rep = academic.create_report(db, self.p, st, mem.institution_id, {
                    "academic_year_id": year.id, "report_type": "ANNUAL",
                    "title": f"{mem.year_group.name} annual report {year.label}",
                    "class_teacher_comment": (f"{st.preferred_name or st.legal_first_name} has had a positive year in "
                                              f"{mem.year_group.name}, contributing thoughtfully in class discussions."
                                              + (f" — {teacher.full_name}" if teacher else "")),
                    "headteacher_comment": "A well-deserved report. Keep up the excellent effort.",
                    "subject_comments": [{"subject": "English", "comment": "Secure progress; reads widely."},
                                         {"subject": "Mathematics", "comment": "Confident with number and reasoning."}],
                })
                academic.publish_report(db, self.p, rep)
                subj_code = "MAT"
                d = min(year.end_date - timedelta(days=60), self.today)
                if mem.end_date and d > mem.end_date:
                    d = mem.end_date - timedelta(days=10)
                if d >= mem.start_date:
                    academic.add_assessment(db, self.p, st, mem.institution_id, {
                        "subject_id": self.subjects[(inst_code, subj_code)].id, "assessment_type": "SUMMATIVE",
                        "title": f"{mem.year_group.name} summer mathematics", "assessed_on": d,
                        "score": RNG.randint(38, 48), "max_score": 50,
                        "grade": "Greater depth" if inst_code != "PCA" else None,
                        "attainment": "8" if inst_code == "PCA" else None,
                    })
        a = self.featured["amara"]
        academic.add_achievement(db, self.p, a, self.inst["RSP"].id, {
            "category": "AWARD", "title": "Year 5 Reading Champion", "issuer": "Riverside Primary School",
            "awarded_on": date(self.S - 2, 6, 30)})
        academic.add_achievement(db, self.p, a, self.inst["NGP"].id, {
            "category": "CERTIFICATE", "title": "25 metres swimming certificate", "issuer": "Northgate Primary School",
            "awarded_on": date(self.S - 5, 7, 1)})
        t = self.featured["theo"]
        academic.add_achievement(db, self.p, t, self.inst["PCA"].id, {
            "category": "COMPETITION", "title": "Regional Young Philosophers' Debate — finalist",
            "issuer": "Demo Philosophy Society", "awarded_on": date(self.S - 2, 3, 12)})
        academic.add_achievement(db, self.p, t, self.inst["PCA"].id, {
            "category": "AWARD", "title": "Head Student", "issuer": "Philosopher's College Academy",
            "awarded_on": date(self.S - 1, 9, 10)})

        # Draft term reports for the demo teacher's class (to show the report workflow).
        teacher = build_principal(db, self.users["teacher_ngp"])
        oak = self._classes("NGP", self.ay[("NGP", S)])[("Y3", "Oak")]
        for mem in db.scalars(select(m.ClassMembership).where(m.ClassMembership.class_id == oak.id,
                                                              m.ClassMembership.status == "ACTIVE")).all()[:3]:
            st = db.get(m.Student, mem.student_id)
            academic.create_report(db, teacher, st, mem.institution_id, {
                "academic_year_id": oak.academic_year_id, "report_type": "TERM", "title": f"Autumn term report {S}",
                "class_teacher_comment": f"{st.legal_first_name} has settled well into Year 3.",
            })

    # -- support, consent, sensitive contacts ---------------------------------------------------
    def support_and_consent(self) -> None:
        db, S = self.db, self.S
        senco = self.users["senco_ngp"]
        ngp = self.inst["NGP"]
        pupils = db.scalars(select(m.ClassMembership).where(
            m.ClassMembership.academic_year_id == self.ay[("NGP", S)].id, m.ClassMembership.status == "ACTIVE")).all()
        RNG.shuffle(pupils)
        cats = [("LEARNING_SUPPORT", "Small-group phonics support", "Three sessions a week with a teaching assistant."),
                ("ACCOMMODATION", "Seating near the front of class", "Agreed with family; reviewed termly."),
                ("INTERVENTION", "Number sense intervention", "Six-week programme; baseline and exit assessment."),
                ("ADDITIONAL_TEACHING", "Pre-teaching of topic vocabulary", "Weekly, before new science units."),
                ("PASTORAL", "Lunchtime nurture group", "Friendship and confidence building."),
                ("LEARNING_SUPPORT", "Coloured overlays for reading", "Recommended after a visual stress screening.")]
        for (cat, title, details), mem in zip(cats, pupils[:6], strict=False):
            db.add(m.EducationalSupportRecord(
                student_id=mem.student_id, institution_id=ngp.id, category=cat, sensitivity="SUPPORT", title=title,
                details=details, professional_decision="Agreed at the termly support review (professional decision).",
                start_date=date(S, 9, 15), review_date=date(S + 1, 2, 1), recorded_by_id=senco.id))
        db.add(m.SupportPlan(student_id=pupils[0].student_id, institution_id=ngp.id, plan_type="INDIVIDUAL_LEARNING_PLAN",
                             title="Individual learning plan — literacy", objectives="Blend CVC words independently.",
                             provisions="Daily 10-minute phonics practice; decodable reading books.", owner_id=senco.id,
                             start_date=date(S, 9, 20), next_review_date=date(S + 1, 1, 20)))
        db.add(m.EducationalSupportRecord(
            student_id=pupils[7].student_id, institution_id=ngp.id, category="SAFEGUARDING_ADMIN",
            sensitivity="SAFEGUARDING", title="Safeguarding file held by the DSL",
            details="Administrative marker only. Case details are held in the secure safeguarding system.",
            start_date=date(S, 10, 2), recorded_by_id=self.users["dsl_ngp"].id))
        # Amara: reading intervention at Northgate (shared with Riverside on transfer).
        amara = self.featured["amara"]
        db.add(m.EducationalSupportRecord(
            student_id=amara.id, institution_id=ngp.id, category="INTERVENTION", sensitivity="SUPPORT",
            title="Reading fluency intervention", details="Paired reading, 15 minutes daily. Completed successfully.",
            professional_decision="Exit criteria met.", start_date=date(S - 5, 1, 10), end_date=date(S - 5, 4, 1),
            status="CLOSED", recorded_by_id=senco.id))
        # Sensitive contact restriction (visible only with guardian.read_sensitive).
        rel = db.scalars(select(m.StudentGuardianRelationship).where(
            m.StudentGuardianRelationship.student_id == pupils[8].student_id)).first()
        rel.contact_restrictions = "Not to collect the child. Refer any contact attempt to the headteacher."
        rel.legal_order_note = "Court order on file (fictional demo record)."
        rel.can_collect = False
        # Consents.
        consent_rows = []
        for mem in pupils:
            g = db.scalar(select(m.StudentGuardianRelationship.guardian_id).where(
                m.StudentGuardianRelationship.student_id == mem.student_id))
            for ctype in ["PHOTOGRAPH_ADMIN", "EDUCATIONAL_VISITS", "PHOTOGRAPH_PUBLICITY"]:
                consent_rows.append({"student_id": mem.student_id, "consent_type": ctype,
                                     "granted": ctype != "PHOTOGRAPH_PUBLICITY" or RNG.random() < 0.7,
                                     "given_by_guardian_id": g, "recorded_by_id": self.users["reg_ngp"].id,
                                     "effective_from": date(S, 9, 1)})
        db.execute(insert(m.ConsentRecord), consent_rows)
        theo = self.featured["theo"]
        alum = db.scalar(select(m.AlumniRecord).where(m.AlumniRecord.student_id == theo.id))
        if alum:
            alum.contact_consent = True
            alum.alumni_email = "theo.abernathy.alumni@example.com"
            alum.notes = "Reading Philosophy at university (self-reported)."
        db.add(m.ConsentRecord(student_id=theo.id, consent_type="ALUMNI_CONTACT", granted=True,
                               recorded_by_id=self.users["reg_pca"].id, effective_from=date(S, 7, 15)))
        db.flush()
        self.log("support records, consents and sensitive contact restrictions")

    # -- run --------------------------------------------------------------------------------------
    def run(self) -> dict[str, Any]:
        self.reference_data()
        self.hierarchy()
        self.staff()
        self.log("reference data, hierarchy and staff accounts")
        for i, y in enumerate(self.years):
            if i == 0:
                self.initial_population(y)
            else:
                self.progress(y)
                self.intake(y)
            self.in_year_events(y)
        self.current_year_scenarios()
        self.attendance()
        self.academic_records()
        self.support_and_consent()
        self.db.flush()
        summary = {
            "students": self.db.scalar(select(func.count()).select_from(m.Student)),
            "active_enrolments": self.db.scalar(select(func.count()).select_from(m.Enrolment).where(
                m.Enrolment.status == "ACTIVE")),
            "alumni": self.db.scalar(select(func.count()).select_from(m.AlumniRecord)),
            "attendance_marks": self.db.scalar(select(func.count()).select_from(m.AttendanceRecord)),
            "audit_entries": self.db.scalar(select(func.count()).select_from(m.AuditLog)),
            "featured": {k: v.child_id for k, v in self.featured.items()},
        }
        return summary


def already_seeded(db: Session) -> bool:
    return db.scalar(select(func.count()).select_from(m.IdScheme)) > 0


def seed(db: Session, verbose: bool = True, small: bool = False) -> dict[str, Any]:
    if already_seeded(db):
        raise RuntimeError("Database already contains data; demo seed only runs on an empty database.")
    summary = DemoSeeder(db, verbose=verbose, small=small).run()
    db.commit()
    return summary


def seed_reference_only(db: Session, admin_email: str, admin_password: str, admin_name: str = "System Administrator"):
    """Production bootstrap: permissions, roles, the default ID scheme, codes and one administrator."""
    if already_seeded(db):
        raise RuntimeError("Database already initialised.")
    s = DemoSeeder(db, verbose=False)
    s.reference_data()
    u = m.User(email=admin_email.lower(), full_name=admin_name, job_title="System Administrator",
               password_hash=hash_password(admin_password))
    db.add(u)
    db.flush()
    db.add(m.UserRoleAssignment(user_id=u.id, role_id=s.roles["SYSTEM_ADMIN"].id, scope_type="GLOBAL"))
    audit.record(db, None, "system.bootstrap", "user", u.id, details={"admin": admin_email.lower()})
    db.commit()
    return u

