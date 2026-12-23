"""Synthetic data for development, demonstrations and tests.

Nothing is copied from real people or companies: names are random combinations, identifiers are random numbers with valid
check digits, banks and issuers are invented. The history is produced by running the real engine day by day - the same
functions, approvals and end-of-day steps as in production - so every balance has a journal behind it.
"""
import base64
import hashlib
import logging
import random
from datetime import date, timedelta
from decimal import Decimal

import psycopg

from . import app as _app  # noqa: F401 - registers approval executors
from .services.accounting import service as accounting
from .services.accounts import service as accounts
from .services.compliance import regulatory
from .services.compliance import service as compliance
from .services.core import eod, market
from .services.corporate import service as corporate
from .services.customers import service as customers
from .services.fx import service as fx
from .services.identity import service as identity
from .services.investments import service as invest
from .services.lending import service as lending
from .services.payments import service as payments
from .services.payments.router import add_standing_order
from .services.treasury import service as treasury
from .shared import approvals
from .shared.auth import load_principal
from .shared.calendar import is_business_day, next_business_day
from .shared.config import settings
from .shared.db import Db, transaction
from .shared.errors import DomainError
from .shared.ledger import balance, cr, dr, gl, post
from .shared.money import rnd
from .shared.validators import isin_check_digit, make_iban, make_pesel, sort_code

log = logging.getLogger("bankpolski.seed")
D = Decimal
PASSWORD = "BankPolski2026"

PROFILES = {
    "demo": {"days": 128, "individuals": 420, "companies": 62, "mortgages": 135, "personal": 130, "corporate_loans": 62, "retail_payments": 22, "company_payments": 16, "cards": 45},
    "test": {"days": 3, "individuals": 14, "companies": 6, "mortgages": 3, "personal": 3, "corporate_loans": 3, "retail_payments": 4, "company_payments": 3, "cards": 4},
}

STAFF = [  # username, name, roles, job role, branch code
    ("ceo", "Helena Wrzosek", ["CEO"], "PRESIDENT"), ("cfo", "Marek Zawilski", ["CFO"], "CFO"), ("cro", "Irena Dąbrówka", ["CRO"], "CRO"), ("head.treasury", "Paweł Jantar", ["HEAD_TREASURY"], "HEAD_TREASURY"),
    ("head.retail", "Beata Kalina", ["HEAD_RETAIL"], "HEAD_RETAIL"), ("head.corporate", "Robert Granit", ["HEAD_CORPORATE"], "HEAD_CORPORATE"), ("head.compliance", "Danuta Modrzew", ["HEAD_COMPLIANCE"], "MLRO"),
    ("deputy.compliance", "Olaf Jesionek", ["HEAD_COMPLIANCE"], "MLRO"), ("advisor", "Kinga Poranek", ["ADVISOR"], "ADVISOR"), ("corporate.advisor", "Tomasz Kruszyna", ["CORPORATE_ADVISOR"], "CORP_RM"),
    ("credit.analyst", "Ewelina Szafir", ["CREDIT_ANALYST"], "CREDIT_ANALYST"), ("credit.officer", "Grzegorz Topola", ["CREDIT_OFFICER"], "CREDIT_OFFICER"), ("payments.operator", "Iga Wierzba", ["PAYMENTS_OPERATOR"], "PAY_OPERATOR"),
    ("payments.supervisor", "Leon Bursztyn", ["PAYMENTS_SUPERVISOR"], "PAY_SUPERVISOR"), ("dealer", "Natalia Czereśnia", ["DEALER"], "DEALER"), ("invest.analyst", "Wiktor Lazur", ["INVESTMENT_ANALYST"], "INV_ANALYST"),
    ("risk.analyst", "Jagoda Kwarc", ["RISK_ANALYST"], "RISK_ANALYST"), ("aml.analyst", "Szymon Klon", ["AML_ANALYST"], "AML_ANALYST"), ("accountant", "Lidia Marmur", ["ACCOUNTANT"], "ACCOUNTANT"),
    ("chief.accountant", "Zofia Cedr", ["CHIEF_ACCOUNTANT"], "CHIEF_ACCOUNTANT"), ("it.admin", "Adam Krzemień", ["IT_ADMIN"], "IT_ADMIN"), ("security.officer", "Roma Świerk", ["SECURITY_OFFICER"], "CISO"), ("auditor", "Bogdan Opal", ["AUDITOR"], "AUDITOR"),
]
BRANCHES = [  # code, name, kind, voivodeship, city, address, postcode, lat, lon
    ("WAW-HQ", "Centrala", "HEAD_OFFICE", "mazowieckie", "Warszawa", "ul. Skarbcowa 1", "00-001", 52.2319, 21.0067), ("WAW-01", "Oddział Warszawa Wola", "BRANCH", "mazowieckie", "Warszawa", "ul. Monetowa 14", "01-002", 52.2365, 20.9549),
    ("WAW-K1", "Centrum Korporacyjne Warszawa", "CORPORATE_CENTRE", "mazowieckie", "Warszawa", "ul. Kapitałowa 8", "00-003", 52.2297, 20.9845), ("KRK-R1", "Oddział Regionalny Kraków", "REGIONAL", "małopolskie", "Kraków", "ul. Złotnicza 22", "30-004", 50.0614, 19.9366),
    ("KRK-01", "Oddział Kraków Podgórze", "BRANCH", "małopolskie", "Kraków", "ul. Lokacyjna 5", "30-005", 50.0389, 19.9520), ("WRO-R1", "Oddział Regionalny Wrocław", "REGIONAL", "dolnośląskie", "Wrocław", "ul. Denarowa 11", "50-006", 51.1079, 17.0385),
    ("POZ-R1", "Oddział Regionalny Poznań", "REGIONAL", "wielkopolskie", "Poznań", "ul. Groszowa 3", "60-007", 52.4064, 16.9252), ("GDA-R1", "Oddział Regionalny Gdańsk", "REGIONAL", "pomorskie", "Gdańsk", "ul. Bursztynowa 40", "80-008", 54.3520, 18.6466),
    ("GDY-01", "Oddział Gdynia", "BRANCH", "pomorskie", "Gdynia", "ul. Portowa Nowa 7", "81-009", 54.5189, 18.5305), ("LOD-R1", "Oddział Regionalny Łódź", "REGIONAL", "łódzkie", "Łódź", "ul. Tkalnia 19", "90-010", 51.7592, 19.4560),
    ("KAT-R1", "Oddział Regionalny Katowice", "REGIONAL", "śląskie", "Katowice", "ul. Węglowa Nowa 2", "40-011", 50.2649, 19.0238), ("KAT-K1", "Centrum Korporacyjne Katowice", "CORPORATE_CENTRE", "śląskie", "Katowice", "ul. Przemysłowa 60", "40-012", 50.2580, 19.0060),
    ("LUB-R1", "Oddział Regionalny Lublin", "REGIONAL", "lubelskie", "Lublin", "ul. Kupiecka 9", "20-013", 51.2465, 22.5684), ("SZC-R1", "Oddział Regionalny Szczecin", "REGIONAL", "zachodniopomorskie", "Szczecin", "ul. Żaglowa 16", "70-014", 53.4285, 14.5528),
    ("BYD-01", "Oddział Bydgoszcz", "BRANCH", "kujawsko-pomorskie", "Bydgoszcz", "ul. Spichrzowa 12", "85-015", 53.1235, 18.0084), ("TOR-01", "Oddział Toruń", "BRANCH", "kujawsko-pomorskie", "Toruń", "ul. Astronomiczna 4", "87-016", 53.0138, 18.5984),
    ("BIA-01", "Oddział Białystok", "BRANCH", "podlaskie", "Białystok", "ul. Leśna 21", "15-017", 53.1325, 23.1688), ("RZE-01", "Oddział Rzeszów", "BRANCH", "podkarpackie", "Rzeszów", "ul. Lotnicza 6", "35-018", 50.0412, 21.9991),
    ("KIE-01", "Oddział Kielce", "BRANCH", "świętokrzyskie", "Kielce", "ul. Marmurowa 13", "25-019", 50.8661, 20.6286), ("OLS-01", "Oddział Olsztyn", "BRANCH", "warmińsko-mazurskie", "Olsztyn", "ul. Jeziorna 18", "10-020", 53.7784, 20.4801),
    ("OPO-01", "Oddział Opole", "BRANCH", "opolskie", "Opole", "ul. Odrzańska Nowa 10", "45-021", 50.6751, 17.9213), ("ZGO-01", "Oddział Zielona Góra", "BRANCH", "lubuskie", "Zielona Góra", "ul. Winna 15", "65-022", 51.9356, 15.5062),
    ("CZE-01", "Oddział Częstochowa", "BRANCH", "śląskie", "Częstochowa", "ul. Jurajska 8", "42-023", 50.8118, 19.1203), ("RAD-01", "Oddział Radom", "BRANCH", "mazowieckie", "Radom", "ul. Zegarowa 17", "26-024", 51.4027, 21.1471),
]
FEMALE = "Anna Maria Katarzyna Agnieszka Barbara Ewa Krystyna Magdalena Joanna Aleksandra Monika Zuzanna Natalia Julia Karolina Marta Alicja Dorota Emilia Hanna Oliwia Patrycja Justyna Weronika".split()
MALE = "Jan Andrzej Piotr Krzysztof Stanisław Tomasz Paweł Michał Marcin Jakub Adam Łukasz Zbigniew Mateusz Dawid Kamil Filip Szymon Maciej Rafał Bartosz Wojciech Hubert Igor".split()
SURNAMES = "Borsuk Jarzębina Kasztan Sokół Wydra Żubr Mazurek Ostrowicz Kłos Dębina Rybitwa Czapla Sasanka Krokus Lisek Zawieja Brzask Miodek Zagroda Skowronek Pszczoła Jaskier Wichura Łąka Perkoz Bławat Drozd Kamyk Jarmuż Pagórek Potok Szpak Trzmiel Wilga Zięba Głóg Jemioła Szuwar Tarnina Jaśmin".split()
COMPANY_A = "Nordwia Karpadex Bursztex Lechmar Wislan Tatrion Mazurex Polkraft Odrane Jurajex Sudetia Baltivo Podlasia Kujawix Orlenda Zagłębie+ Pomorin Roztoczex Beskidia Lubusk".split()
INDUSTRIES = [("LOGISTICS", "Logistyka", "49.41.Z"), ("CONSTRUCTION", "Budownictwo", "41.20.Z"), ("FOOD", "Spożywcza", "10.89.Z"), ("MANUFACTURING", "Przemysł", "25.62.Z"), ("IT_SERVICES", "Software", "62.01.Z"), ("RETAIL_TRADE", "Handel", "47.11.Z"),
              ("REAL_ESTATE", "Nieruchomości", "68.20.Z"), ("ENERGY", "Energia", "35.11.Z"), ("FURNITURE", "Meble", "31.09.Z"), ("HEALTHCARE", "Medyczna", "86.10.Z"), ("AGRICULTURE", "Rolna", "01.11.Z"), ("AUTOMOTIVE", "Motoryzacja", "29.32.Z")]
BANKS = [("NBPLPLPWXXX", "Narodowy Bank Polski", "PL", "1010", False, False), ("ALFTPLPWXXX", "Bank Alfa (sandbox)", "PL", "9991", True, True), ("BETTPLPWXXX", "Bank Beta (sandbox)", "PL", "9992", True, True), ("GAMTPLPWXXX", "Bank Gamma Spółdzielczy (sandbox)", "PL", "9993", True, False),
         ("TSTADEFFXXX", "Musterbank Frankfurt (sandbox)", "DE", None, True, False), ("TSTBFRPPXXX", "Banque Exemple (sandbox)", "FR", None, True, False), ("TSTCCZPPXXX", "Ukázková banka (sandbox)", "CZ", None, True, False), ("TSTDUS33XXX", "Example Bank N.A. (sandbox)", "US", None, False, False), ("TSTEGB2LXXX", "Sample Bank plc (sandbox)", "GB", None, True, False)]
FOREIGN = [("DE", "TSTADEFFXXX", "EUR"), ("FR", "TSTBFRPPXXX", "EUR"), ("CZ", "TSTCCZPPXXX", "EUR"), ("GB", "TSTEGB2LXXX", "GBP"), ("US", "TSTDUS33XXX", "USD")]
MERCHANTS = [("Piekarnia Rogalik", "5462"), ("Sklep Pod Kasztanem", "5411"), ("Apteka Rumianek", "5912"), ("Stacja Paliw Trasa", "5541"), ("Księgarnia Litera", "5942"), ("Kino Projektor", "7832"), ("Restauracja Chochla", "5812"), ("Elektro Świat Demo", "5732"), ("Kolej Demo", "4112"), ("Butik Nitka", "5651")]


def totp_secret(username: str) -> str:
    return base64.b32encode(hashlib.sha256(f"bank-polski-dev:{username}".encode()).digest()[:20]).decode()


class Seeder:
    def __init__(self, profile: str, end: date, seed: int = 2026):
        self.cfg, self.rng, self.end = PROFILES[profile], random.Random(seed), end
        self.profile, self.users, self.people, self.firms, self.serial = profile, {}, [], [], 0

    # ── helpers ──
    def as_(self, db: Db, username: str) -> Db:
        db.user = self.users[username]
        return db

    def approve(self, db: Db, entity_type: str, entity_id, *voters: str, reject: str | None = None):
        r = db.need("SELECT id FROM iam.approval_requests WHERE entity_type=%s AND entity_id=%s AND status='PENDING' ORDER BY id DESC", (entity_type, str(entity_id)))
        for v in voters:
            if approvals.vote(self.as_(db, v), r["id"], "REJECT" if reject else "APPROVE", reject or "Zgodne z polityką")["status"] != "PENDING":
                return
        raise RuntimeError(f"{entity_type} {entity_id} needs more approvals")

    def amount(self, low: float, high: float) -> Decimal:
        """Skewed towards small amounts, like real payments."""
        return D(f"{low * (high / low) ** (self.rng.random() ** 1.6):.2f}")

    def nip(self) -> str:
        while True:
            body = [self.rng.randint(1, 9)] + [self.rng.randint(0, 9) for _ in range(8)]
            c = sum(a * b for a, b in zip(body, (6, 5, 7, 2, 3, 4, 5, 6, 7), strict=True)) % 11
            if c < 10:
                return "".join(map(str, body)) + str(c)

    def regon(self) -> str:
        body = [self.rng.randint(0, 9) for _ in range(8)]
        return "".join(map(str, body)) + str(sum(a * b for a, b in zip(body, (8, 9, 2, 3, 4, 5, 6, 7), strict=True)) % 11 % 10)

    def external_iban(self, tail: str = "") -> str:
        prefix = self.rng.choice(["9991", "9992", "9993"])
        while True:
            iban = make_iban(sort_code(prefix + f"{self.rng.randint(1, 200):03d}"), f"{self.rng.randint(10**11, 10**12 - 1):012d}{tail or self.rng.randint(1000, 9999)}")
            if tail or iban[-4:] not in ("0404", "0101", "0909", "0606"):
                return iban

    def foreign_iban(self, country: str) -> str:
        size = {"DE": 18, "FR": 23, "CZ": 20, "GB": 18}[country]
        bban = ("TSTE" if country == "GB" else "") + "".join(str(self.rng.randint(0, 9)) for _ in range(size - (4 if country == "GB" else 0)))
        check = 98 - int("".join(str(int(c, 36)) for c in bban + country + "00")) % 97
        return f"{country}{check:02d}{bban}"

    def person_name(self) -> tuple[str, str]:
        return self.rng.choice(FEMALE + MALE), self.rng.choice(SURNAMES)

    # ── reference and organisation ──
    def foundation(self):
        start = self.end
        for _ in range(self.cfg["days"] - 1):
            start -= timedelta(1)
            while not is_business_day(start):
                start -= timedelta(1)
        self.start = start
        with transaction(service="seed") as db:
            if db.val("SELECT 1 FROM core.system_state"):
                raise RuntimeError("the database is not empty; run `bankpolski reset` first")
            db.exec("INSERT INTO core.system_state(business_date) VALUES (%s)", (start,))
            db.many("INSERT INTO org.branches(code,name,kind,voivodeship,city,address,postcode,lat,lon,phone,opened_on) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    [(*b, f"+48 22 000 {i:02d} 00", date(2004 + i % 18, 1 + i % 12, 1)) for i, b in enumerate(BRANCHES)])
            self.branches = {r["code"]: r["id"] for r in db.all("SELECT id, code FROM org.branches")}
            sys_user = identity.create_user(db, "system", "Proces systemowy", "SYSTEM", None)
            identity.assign_roles(db, sys_user["id"], ["SYSTEM"])
            for i, (username, name, roles, job) in enumerate(STAFF, 1):
                u = identity.create_user(db, username, name, "STAFF", PASSWORD, mfa_secret=totp_secret(username))
                identity.assign_roles(db, u["id"], roles)
                first, last = name.split(" ")
                db.insert("org.employees", number=f"P{i:05d}", first_name=first, last_name=last, email=f"{username}@bankpolski.example", branch_id=self.branches["WAW-HQ"], job_role_code=job, user_id=u["id"], hired_on=date(2015 + i % 9, 1 + i % 12, 1 + i % 27))
                self.users[username] = load_principal(db, u["id"])
            self.users["system"] = load_principal(db, sys_user["id"])
            jobs, n = ["ADVISOR"] * 6 + ["BRANCH_MANAGER"], len(STAFF)
            self.advisers, self.rms = {}, []
            for code, branch in self.branches.items():
                corporate_centre = code.endswith("K1")
                for k in range(9 if corporate_centre else 14 if code == "WAW-HQ" else 6 if "R1" in code else 4):
                    n += 1
                    job = "CORP_RM" if corporate_centre else "BRANCH_MANAGER" if k == 0 and code != "WAW-HQ" else self.rng.choice(jobs if code != "WAW-HQ" else ["ACCOUNTANT", "PAY_OPERATOR", "RISK_ANALYST", "AML_ANALYST", "CREDIT_ANALYST", "IT_ADMIN", "DEALER"])
                    first, last = self.person_name()
                    e = db.insert("org.employees", number=f"P{n:05d}", first_name=first, last_name=last, email=f"p{n:05d}@bankpolski.example", branch_id=branch, job_role_code=job, hired_on=self.start - timedelta(self.rng.randint(200, 5000)),
                                  status="ON_LEAVE" if self.rng.random() < .04 else "ACTIVE")
                    (self.rms if job == "CORP_RM" else self.advisers.setdefault(branch, [])).append(e["id"])
            db.many("INSERT INTO payments.banks(bic,name,country,sort_prefix,sepa,express_elixir) VALUES (%s,%s,%s,%s,%s,%s)", BANKS)
            db.many("INSERT INTO compliance.watchlist(list_code, full_name, aliases, country, listed_on) VALUES (%s,%s,%s,%s,%s)", [
                ("EU", "Wasilij Testowski", ["Vasily Testovsky"], "RU", date(2022, 3, 15)), ("UN", "Fikcyjny Podmiot Handlowy LLC", ["Fictional Trading Entity"], "KP", date(2017, 8, 5)), ("OFAC", "Przykładowa Spółka Wydmuszka", ["Shell Example Ltd"], "IR", date(2019, 11, 4)),
                ("MSWIA", "Demonstracja Export Import", [], "BY", date(2023, 2, 24)), ("PEP", "Kasztelan Zmyślony", [], "PL", date(2023, 11, 13)), ("PEP", "Wojewoda Fikcyjna", [], "PL", date(2024, 5, 7))])
            db.many("INSERT INTO treasury.counterparties(name,bic,country,rating,risk_weight,limit_pln) VALUES (%s,%s,%s,%s,%s,%s)", [
                ("Narodowy Bank Polski", "NBPLPLPWXXX", "PL", "A", 0, 2_000_000_000), ("Bank Alfa (sandbox)", "ALFTPLPWXXX", "PL", "A-", .5, 60_000_000), ("Bank Beta (sandbox)", "BETTPLPWXXX", "PL", "BBB+", .5, 45_000_000),
                ("Musterbank Frankfurt (sandbox)", "TSTADEFFXXX", "DE", "A+", .2, 80_000_000), ("Banque Exemple (sandbox)", "TSTBFRPPXXX", "FR", "AA-", .2, 80_000_000)])
            self._securities(db)
            d = start - timedelta(400 if self.profile == "demo" else 40)
            accounting.ensure_period(db, start)
            while d < start:  # market history needed for value at risk and charts
                if is_business_day(d):
                    fx.load_rates(db, d)
                    market.simulate(db, d)
                d += timedelta(1)
        eod.open_day(self.users["system"])

    def _securities(self, db: Db):
        y, rows = self.start.year, []

        def isin(country, body):
            body = f"{country}SYN{body:06d}"
            return body + isin_check_digit(body)
        for i, (years, coupon) in enumerate([(2, .0425), (3, .0475), (5, .0500), (7, .0525), (9, .0550)], 1):
            rows.append((isin("PL", i), f"OSD{4:02d}{(y + years) % 100:02d}", f"Obligacja skarbowa {y + years} (dane syntetyczne)", "GOVERNMENT_BOND", "Skarb Państwa (model)", "PL", "PLN", "GOVERNMENT", "A-", 0, "L1", 1000, coupon, 1, date(y - 1, 4, 25), date(y + years, 4, 25)))
        rows.append((isin("PL", 10), f"BSD{(y + 1) % 100:02d}", "Bon skarbowy 12M (dane syntetyczne)", "TREASURY_BILL", "Skarb Państwa (model)", "PL", "PLN", "GOVERNMENT", "A-", 0, "L1", 10000, 0, 0, date(y, 5, 4), date(y + 1, 5, 4)))
        rows.append((isin("DE", 11), "EUG32", "Euro government bond 2032 (synthetic)", "GOVERNMENT_BOND", "Euro sovereign (model)", "DE", "EUR", "GOVERNMENT", "AAA", 0, "L1", 1000, .025, 1, date(y - 2, 2, 15), date(y + 6, 2, 15)))
        for i, (name, sector, rating, coupon, years) in enumerate([("Tatrion Energia", "ENERGY", "BBB", .0650, 4), ("Baltivo Logistyka", "LOGISTICS", "BBB-", .0690, 3), ("Lechmar Nieruchomości", "REAL_ESTATE", "BB+", .0780, 5), ("Odrane Przemysł", "MANUFACTURING", "BBB", .0640, 6)], 20):
            rows.append((isin("PL", i), name[:3].upper() + f"{(y + years) % 100:02d}", f"{name} {y + years}", "CORPORATE_BOND", name, "PL", "PLN", sector, rating, 1, None, 1000, coupon, 2, date(y - 1, 9, 15), date(y + years, 9, 15)))
        for i, (ticker, name, sector) in enumerate([("NRW", "Nordwia S.A.", "LOGISTICS"), ("SUD", "Sudetia Software S.A.", "IT_SERVICES"), ("KRP", "Karpadex S.A.", "MANUFACTURING"), ("BLT", "Baltivo Energia S.A.", "ENERGY"), ("MZR", "Mazurex Foods S.A.", "FOOD")], 40):
            rows.append((isin("PL", i), ticker, name, "EQUITY", name, "PL", "PLN", sector, None, 2.5, None, 1, None, None, None, None))
        db.many("INSERT INTO invest.securities(isin,ticker,name,kind,issuer,country,currency,sector,rating,risk_weight,hqla_level,face_value,coupon,frequency,issue_date,maturity) VALUES (" + ",".join(["%s"] * 16) + ")", rows)

    def capital(self):
        """Opening balance sheet of the bank itself."""
        k = 1 if self.profile == "demo" else D("0.2")
        with transaction(self.users["system"], "seed") as db:
            nbp = gl(db, "1020", "PLN")
            m = 1_000_000
            for key, desc, entries in [
                ("capital", "Kapitały własne - bilans otwarcia", [dr(nbp, 150 * m * k, "PLN"), cr(gl(db, "3010", "PLN"), 96 * m * k, "PLN"), cr(gl(db, "3020", "PLN"), 38 * m * k, "PLN"), cr(gl(db, "3030", "PLN"), 16 * m * k, "PLN")]),
                ("bonds", "Emisja obligacji własnych", [dr(nbp, 90 * m * k, "PLN"), cr(gl(db, "2410", "PLN"), 90 * m * k, "PLN")]),
                ("property", "Nieruchomości i wyposażenie", [dr(gl(db, "1510", "PLN"), 36 * m * k, "PLN"), cr(gl(db, "1520", "PLN"), 11 * m * k, "PLN"), cr(nbp, 25 * m * k, "PLN")]),
                ("vault", "Zasilenie kas oddziałów", [dr(gl(db, "1010", "PLN"), 9 * m * k, "PLN"), cr(nbp, 9 * m * k, "PLN")])]:
                post(db, "OPENING_BALANCE", desc, entries, f"opening:{key}")
            self.as_(db, "dealer")
            for ccy, amount in (("EUR", 6 * m), ("USD", 3 * m), ("GBP", 500_000), ("CHF", 400_000), ("JPY", 30 * m), ("SEK", 900_000), ("NOK", 900_000), ("DKK", 900_000), ("CZK", 2 * m)):
                fx.interbank_deal(db, "PLN", ccy, D(amount) * k, f"opening:nostro:{ccy}")

    # ── customers ──
    def verify(self, db: Db, customer: dict, risk: str | None = None):
        level, _ = compliance.minimum_risk(db, customer["id"])
        risk = risk or (level if level != "LOW" else self.rng.choice(["LOW", "LOW", "LOW", "MEDIUM"]))
        r = compliance.submit_review(self.as_(db, "aml.analyst"), customer["id"], {k: True for k in compliance.CHECKLIST[customer["kind"]]}, risk, "Dokumenty zweryfikowane (dane syntetyczne)")
        self.approve(db, "kyc_review", r["id"], "head.compliance", "deputy.compliance")

    def individual(self, db: Db, name=None, verify=True, income=None, **extra) -> dict:
        self.serial += 1
        first, last = name or self.person_name()
        birth = date(self.rng.randint(1948, 2004), self.rng.randint(1, 12), self.rng.randint(1, 28))
        retail = [i for c, i in self.branches.items() if not c.endswith("K1") and c != "WAW-HQ"]
        branch = extra.pop("branch_id", None) or self.rng.choice(retail)
        city = next(b[4] for b in BRANCHES if self.branches[b[0]] == branch)
        income = income or D(int(4300 * (1 + self.rng.expovariate(1.5))))
        c = customers.create_individual(self.as_(db, "advisor"), {"first_name": first, "last_name": last, "birth_date": birth, "pesel": make_pesel(birth, self.serial * 7 % 10000), "id_doc_type": "ID_CARD", "id_doc_number": f"ZZZ{self.serial:06d}", "id_doc_expires": self.end + timedelta(900),
              "occupation": self.rng.choice(["inżynier", "nauczyciel", "pielęgniarka", "kierowca", "analityk", "emeryt", "sprzedawca", "lekarz", "programista"]), "monthly_income": income, "monthly_obligations": 0, "email": f"klient{self.serial:04d}@example.com", "phone": f"+48 500 {self.serial // 1000:03d} {self.serial % 1000:03d}",
              "street": f"ul. Przykładowa {self.serial % 90 + 1}", "city": city, "postcode": "00-000", "branch_id": branch, "manager_id": self.rng.choice(self.advisers[branch]), **extra})
        p = {"id": c["id"], "name": c["display_name"], "income": income, "kind": "INDIVIDUAL", "employer": None, "bad": False, "accounts": {}}
        if verify:
            self.verify(db, c)
            self.as_(db, "advisor")
            a = accounts.open_account(db, c["id"], "KONTO_PREMIUM" if income > 12000 else "KONTO")
            p["account"], p["iban"] = a["id"], a["number"]
            self.fund(db, a["id"], rnd(income * D(str(self.rng.uniform(1.0, 5)))), "PLN")
            self.people.append(p)
        return p

    def fund(self, db: Db, account: int, amount: Decimal, ccy: str):
        user, db.user = db.user, self.users["system"]
        post(db, "OPENING_BALANCE", "Bilans otwarcia - migracja salda", [dr(gl(db, "1020" if ccy == "PLN" else "1110", ccy), amount, ccy), cr(account, amount, ccy)], f"opening:acc:{account}")
        db.user = user

    def company(self, db: Db, name=None, industry=None, scale=None) -> dict:
        self.serial += 1
        ind = industry or INDUSTRIES[len(self.firms) % len(INDUSTRIES)]
        legal = name or f"{COMPANY_A[len(self.firms) % len(COMPANY_A)]} {ind[1]} {['sp. z o.o.', 'S.A.'][self.serial % 2]}"
        revenue = scale or D(int(12_000_000 * (1 + self.rng.expovariate(0.35))))
        first, last = self.person_name()
        centre = self.branches[self.rng.choice(["WAW-K1", "KAT-K1"])]
        c = customers.create_company(self.as_(db, "corporate.advisor"), {"legal_name": legal, "legal_form": "S.A." if "S.A." in legal else "SP_ZOO", "krs": f"9{self.serial:09d}", "nip": self.nip(), "regon": self.regon(), "pkd": ind[2], "industry": ind[0], "incorporated_on": date(self.rng.randint(1992, 2020), 3, 1),
              "employees": int(revenue / 400_000) + 3, "annual_revenue": revenue, "email": f"biuro{self.serial:04d}@example.com", "phone": f"+48 22 {self.serial:03d} 00 00", "street": f"ul. Fabryczna {self.serial % 80 + 1}", "city": "Warszawa", "postcode": "00-000", "branch_id": centre,
              "manager_id": self.rng.choice(self.rms), "beneficial_owners": [{"full_name": f"{first} {last}", "nationality": "PL", "share_pct": D(self.rng.choice([51, 60, 75, 100]))}]})
        for y in (3, 2, 1):
            r = rnd(revenue * D(str(1 - 0.06 * y + self.rng.uniform(-.03, .03))))
            ebitda = rnd(r * D(str(self.rng.uniform(.09, .19))))
            assets = rnd(r * D(str(self.rng.uniform(.6, 1.0))))
            debt = rnd(ebitda * D(str(self.rng.uniform(.3, 1.6))))
            db.insert("crm.financial_statements", customer_id=c["id"], fiscal_year=self.start.year - y, revenue=r, ebitda=ebitda, net_profit=rnd(ebitda * D("0.5")), total_assets=assets, total_debt=debt, equity=rnd(assets * D(str(self.rng.uniform(.3, .55)))), debt_service=rnd(debt * D("0.2")))
        self.verify(db, c)
        self.as_(db, "corporate.advisor")
        a = accounts.open_account(db, c["id"], "BIZNES")
        f = {"id": c["id"], "name": legal, "kind": "COMPANY", "revenue": revenue, "ebitda": ebitda, "account": a["id"], "iban": a["number"], "industry": ind[0], "accounts": {}, "bad": False}
        self.fund(db, a["id"], rnd(revenue * D(str(self.rng.uniform(.05, .13)))), "PLN")
        self.firms.append(f)
        return f

    def population(self):
        n = 0
        while n < self.cfg["individuals"]:
            with transaction(self.users["advisor"], "seed") as db:
                for _ in range(min(50, self.cfg["individuals"] - n)):
                    n += 1
                    p = self.individual(db, ("Klara", "Jaskółka") if n == 1 else None, income=D(14800) if n == 1 else None)
                    if n == 1:
                        self.klara = p
                    r = self.rng.random()
                    if n == 1 or r < .55:
                        s = accounts.open_account(db, p["id"], "OSZCZEDNOSCIOWE")
                        self.fund(db, s["id"], D(86_400) if n == 1 else self.amount(2_000, 400_000), "PLN")
                        p["accounts"]["savings"] = s["id"]
                    if n == 1 or r < .35:
                        amount = D(self.rng.choice([5_000, 10_000, 20_000, 50_000]))
                        have = balance(db, p["account"])["available"]
                        if have > amount:
                            accounts.open_account(db, p["id"], self.rng.choice(["LOKATA_3M", "LOKATA_6M", "LOKATA_12M"]), amount=amount, funding_account_id=p["account"], maturity_action=self.rng.choice(["PAY_OUT", "ROLL_OVER"]))
                    if n == 1 or r > .86:
                        ccy = "EUR" if n == 1 else self.rng.choice(["EUR", "EUR", "USD", "GBP", "CHF"])
                        a = accounts.open_account(db, p["id"], "KONTO_WALUTOWE", ccy)
                        self.fund(db, a["id"], self.amount(200, 20_000), ccy)
                        p["accounts"][ccy] = a["id"]
                    if n == 1 or r < .8:
                        card = accounts.order_card(db, p["account"], p["id"])
                        accounts.move_card(db, card["id"], "activate")
                        p["card"] = card["id"]
                    if .1 < r < .18 and len(self.people) > 3:  # joint account with another customer
                        a = accounts.open_account(db, p["id"], "KONTO", name="Rachunek wspólny", co_holders=[self.people[-2]["id"]])
                        self.fund(db, a["id"], self.amount(500, 20_000), "PLN")
            log.info("individuals %s", n)
        with transaction(self.users["corporate.advisor"], "seed") as db:
            for i in range(self.cfg["companies"]):
                f = self.company(db, "Bursztynowa Flota S.A.", INDUSTRIES[0], D(96_000_000)) if i == 0 else self.company(db)
                if i == 0:
                    self.flota = f
                if i % 2 == 0:
                    for ccy in ("EUR", "USD") if i % 4 == 0 else ("EUR",):
                        a = accounts.open_account(db, f["id"], "BIZNES_WALUTOWY", ccy)
                        self.fund(db, a["id"], self.amount(20_000, 900_000), ccy)
                        f["accounts"][ccy] = a["id"]
                if i % 3 == 0:
                    amount = D(self.rng.choice([1_000_000, 2_000_000, 3_000_000]))
                    if balance(db, f["account"])["available"] > amount * 2:
                        accounts.open_account(db, f["id"], self.rng.choice(["LOKATA_FIRMOWA_1M", "LOKATA_FIRMOWA_6M"]), amount=amount, funding_account_id=f["account"], maturity_action="ROLL_OVER")
            # Portal users: one individual and a company with two signatories.
            admin = self.users["it.admin"].user_id
            for username, name, who, roles in (("klient", "Klara Jaskółka", self.klara, ["CUSTOMER"]), ("firma", "Oskar Limba", self.flota, ["CUSTOMER"]), ("firma.prezes", "Maja Dukat", self.flota, ["CUSTOMER", "CUSTOMER_APPROVER"]), ("firma.finanse", "Iwo Cis", self.flota, ["CUSTOMER", "CUSTOMER_APPROVER"])):
                u = identity.create_user(db, username, name, "CUSTOMER", PASSWORD, who["id"], mfa_secret=totp_secret(username))
                identity.assign_roles(db, u["id"], roles, admin)
                self.users[username] = load_principal(db, u["id"])
            db.many("INSERT INTO payments.approval_policies(customer_id, from_amount_pln, approvals) VALUES (%s,%s,%s)", [(self.flota["id"], 0, 0), (self.flota["id"], 50_000, 1), (self.flota["id"], 500_000, 2)])
            db.exec("INSERT INTO payments.blik_aliases(phone, account_id) VALUES ('+48500100200', %s)", (self.people[1]["account"],))
            for i, p in enumerate(self.people):
                p["employer"] = self.rng.choice(self.firms[1:6]) if i % 9 == 0 else None
        # Customers who are not verified yet, and one possible sanctions match. They have no accounts.
        with transaction(self.users["advisor"], "seed") as db:
            for _ in range(5 if self.profile == "demo" else 2):
                self.individual(db, verify=False)
            self.individual(db, ("Wasilij", "Testowski"), verify=False, nationality="RU")
            waiting = db.one("SELECT id, kind FROM crm.customers WHERE kyc_status='UNVERIFIED' ORDER BY id LIMIT 1")
            compliance.submit_review(self.as_(db, "aml.analyst"), waiting["id"], {k: True for k in compliance.CHECKLIST["INDIVIDUAL"]}, "MEDIUM", "Oczekuje na decyzję")

    # ── lending ──
    def loan(self, db: Db, who: dict, product: str, amount: Decimal, term: int, *, collateral=None, stop: str | None = None, repayment="ANNUITY") -> int | None:
        company = who["kind"] == "COMPANY"
        d = {"customer_id": who["id"], "product_code": product, "amount": amount, "term_months": term, "repayment_type": repayment, "settlement_account_id": who["account"], "purpose": {"MORTGAGE": "Zakup mieszkania", "PERSONAL": "Remont i wyposażenie"}.get(product, "Rozwój działalności")}
        if company:
            d["annual_cash_flow"] = who["ebitda"]
        else:
            d["monthly_income"] = who["income"]
        if collateral:
            d.update(collateral_type=collateral[0], collateral_value=collateral[1], collateral_ref=f"DM1T/{self.rng.randint(1, 99999999):08d}/{self.rng.randint(0, 9)}" if collateral[0] != "EQUIPMENT" else None)
        app = lending.apply(self.as_(db, "corporate.advisor" if company else "advisor"), d)
        if stop == "SUBMITTED":
            return None
        a = lending.assess(self.as_(db, "credit.analyst"), app["id"])
        if stop == "ASSESSED":
            return None
        lending.submit_for_decision(db, app["id"])
        if stop == "IN_APPROVAL":
            return None
        if a["recommendation"] == "DECLINE":
            self.approve(db, "application", app["id"], "credit.officer", reject="Zdolność kredytowa poniżej wymogów polityki")
            return None
        self.approve(db, "application", app["id"], *(("credit.officer",) if amount <= 1_000_000 else ()), "head.corporate" if company else "head.retail", "cro", "ceo")
        if stop == "APPROVED":
            return None
        r = lending.disburse(self.as_(db, "credit.officer"), app["id"])
        return r["id"]

    def new_loans(self, db: Db, share: float):
        """Grant a part of the planned loans."""
        for key, kind in (("mortgages", "MORTGAGE"), ("personal", "PERSONAL"), ("corporate_loans", "CORPORATE")):
            for _ in range(self._due(key, share)):
                if kind == "MORTGAGE":
                    p = next((x for x in self._shuffled(self.people) if "mortgage" not in x and x["income"] > 6000), None)
                    if p:
                        p["mortgage"] = True
                        amount = min(D(int(p["income"] * 55 / 1000) * 1000), D(1_900_000))
                        self.loan(db, p, "MORTGAGE", amount, self.rng.choice([240, 300, 360]), collateral=("RESIDENTIAL", rnd(amount / D(str(self.rng.uniform(.45, .79))))), repayment=self.rng.choice(["ANNUITY", "ANNUITY", "ANNUITY", "DECREASING"]))
                        # The developer is paid from the loan.
                        self.pay(db, p["account"], "Deweloper Demo sp. z o.o.", self.external_iban(), rnd(amount * D("0.99")), "Zakup lokalu - akt notarialny", f"seed:house:{p['id']}")
                elif kind == "PERSONAL":
                    p = next((x for x in self._shuffled(self.people) if "personal" not in x), None)
                    if p:
                        p["personal"] = True
                        self.loan(db, p, "PERSONAL", D(int(p["income"] * D(str(self.rng.uniform(2, 7))) / 100) * 100), self.rng.choice([24, 36, 48, 60, 84]))
                else:
                    f = next((x for x in self._shuffled(self.firms) if x.get("loans", 0) < 1), None) or self.rng.choice(self.firms)
                    f["loans"] = f.get("loans", 0) + 1
                    product = self.rng.choice(["BUSINESS", "WORKING_CAPITAL", "COMMERCIAL_PROPERTY", "EQUIPMENT", "REVOLVING", "REVOLVING", "CONSTRUCTION"])
                    amount = D(int(min(f["ebitda"] * D(str(self.rng.uniform(1.2, 2.6))), 26_000_000) / 100_000 + 1) * 100_000)
                    secured = {"COMMERCIAL_PROPERTY": ("COMMERCIAL_PROPERTY", .6), "EQUIPMENT": ("EQUIPMENT", .75), "CONSTRUCTION": ("LAND", .55)}.get(product)
                    loan = self.loan(db, f, product, amount, {"WORKING_CAPITAL": 36, "REVOLVING": 36, "EQUIPMENT": 72, "CONSTRUCTION": 84, "BUSINESS": 96}.get(product, 180), collateral=(secured[0], rnd(amount / D(str(secured[1])))) if secured else None)
                    if loan and product == "REVOLVING":
                        lending.draw(self.as_(db, "credit.officer"), loan, rnd(amount * D(str(self.rng.uniform(.35, .75)))), f"seed:draw:{loan}")

    def _due(self, key: str, share: float) -> int:
        self.done = getattr(self, "done", {})
        target, have = round(self.cfg[key] * share), self.done.get(key, 0)
        self.done[key] = max(target, have)
        return max(target - have, 0)

    def _shuffled(self, items: list) -> list:
        return self.rng.sample(items, len(items))

    # ── daily activity ──
    def pay(self, db: Db, account: int, name: str, iban: str, amount: Decimal, title: str, key: str, user="payments.operator", **kw) -> dict | None:
        try:
            p = payments.create(self.as_(db, user), debtor_account_id=account, creditor_name=name, creditor_iban=iban, amount=amount, title=title, key=key, soft=True, **kw)
        except DomainError as err:
            log.debug("payment refused: %s", err)
            return None
        if p["status"] == "PENDING_APPROVAL":
            r = db.one("SELECT id, scope FROM iam.approval_requests WHERE entity_type='payment' AND entity_id=%s AND status='PENDING'", (str(p["id"]),))
            voters = ("firma.prezes", "firma.finanse") if r["scope"] == "CUSTOMER" else ("payments.supervisor", "head.corporate")
            self.approve(db, "payment", p["id"], *voters)
            p = db.one("SELECT * FROM payments.payments WHERE id=%s", (p["id"],))
            if p["status"] == "PENDING_APPROVAL":
                self.approve(db, "payment", p["id"], "payments.supervisor", "head.corporate")
        return p

    def receive(self, db: Db, iban: str, name: str, amount: Decimal, title: str, key: str, rail="ELIXIR", currency="PLN"):
        payments.receive(self.as_(db, "system"), creditor_iban=iban, debtor_name=name, debtor_iban=self.external_iban() if currency == "PLN" else None, amount=amount, currency=currency, title=title, rail=rail, key=key)

    def day(self, n: int):
        rng, last = self.rng, n == self.cfg["days"]
        with transaction(self.users["system"], "seed") as db:
            db.exec("SET LOCAL synchronous_commit = off")
            today = db.today
            tag = f"{today:%y%m%d}"
            dom = today.day
            if n <= 8:
                self.new_loans(db, 0.7 * n / 8)
            else:
                self.new_loans(db, 0.7 + 0.3 * min(n / (self.cfg["days"] - 5), 1))
            # income
            for i, p in enumerate(self.people):
                if p["employer"] or not self._payday(today, 10 if i % 2 else 27):
                    continue
                if not self._defaulting(p, n):
                    self.receive(db, p["iban"], rng.choice(["Zakład Demonstracyjny S.A.", "Urząd Przykładowy", "Fabryka Wzorcowa sp. z o.o."]), rnd(p["income"] * D(str(rng.uniform(.97, 1.05)))), f"Wynagrodzenie {today:%m/%Y}", f"seed:sal:{tag}:{p['id']}")
            if self._payday(today, 10):
                self._payroll(db, today)
            # retail payments
            for i in range(rng.randint(self.cfg["retail_payments"] // 2, self.cfg["retail_payments"])):
                p = rng.choice(self.people)
                amount, have = self.amount(12, 2600), balance(db, p["account"])["available"]
                if have < amount * 2:
                    continue
                key, r = f"seed:r:{tag}:{i}", rng.random()
                if r < .30:
                    q = rng.choice(self.people)
                    if q is not p:
                        self.pay(db, p["account"], q["name"], q["iban"], amount, rng.choice(["Zwrot za bilety", "Za obiad", "Prezent", "Rozliczenie"]), key)
                elif r < .45:
                    self.pay(db, p["account"], rng.choice(self.people)["name"], self.external_iban(), min(amount, D(900)), "Przelew ekspresowy", key, instant=True)
                else:
                    self.pay(db, p["account"], rng.choice(["Energia Demo S.A.", "Wodociągi Przykładowe", "Najem mieszkania - Kamienica", "Internet Demo", "Szkoła Językowa Lingua"]), self.external_iban("0404" if rng.random() < .015 else ""), amount, rng.choice(["Faktura", "Czynsz", "Opłata miesięczna", "Rachunek"]) + f" {rng.randint(100, 9999)}/{today:%Y}", key)
            for i in range(rng.randint(self.cfg["cards"] // 2, self.cfg["cards"])):
                p = rng.choice(self.people)
                if "card" in p:
                    m = rng.choice(MERCHANTS)
                    accounts.authorise_card(self.as_(db, "system"), p["card"], m[0], m[1], self.amount(6, 900), rng.choice(["CONTACTLESS", "CONTACTLESS", "ONLINE", "POS"]), f"seed:c:{tag}:{i}")
            for i in range(3):
                p = rng.choice(self.people)
                amount = D(rng.choice([100, 200, 500, 1000, 2000]))
                if i == 0 or balance(db, p["account"])["available"] > amount:
                    accounts.cash(self.as_(db, "advisor"), p["account"], "DEPOSIT" if i == 0 else "WITHDRAWAL", amount, "Wpłata gotówkowa" if i == 0 else "Wypłata gotówkowa", f"seed:cash:{tag}:{i}")
            # companies
            for i in range(rng.randint(self.cfg["company_payments"] // 2, self.cfg["company_payments"])):
                f = rng.choice(self.firms)
                if self._defaulting(f, n):
                    continue
                scale = float(f["revenue"]) / 250
                self.receive(db, f["iban"], f"{rng.choice(COMPANY_A)} Odbiorca sp. z o.o.", self.amount(scale * .1, scale * 1.5), f"FV/{rng.randint(1, 999)}/{today:%m/%Y}", f"seed:ci:{tag}:{i}")
                f = rng.choice(self.firms)
                amount = self.amount(float(f["revenue"]) / 250 * .1, float(f["revenue"]) / 250 * 1.4)
                if balance(db, f["account"])["available"] > amount * 3 and not self._defaulting(f, n):
                    q = rng.choice(self.firms)
                    internal = rng.random() < .25 and q is not f
                    self.pay(db, f["account"], q["name"] if internal else f"{rng.choice(COMPANY_A)} Dostawca S.A.", q["iban"] if internal else self.external_iban(), amount, f"Zapłata FV/{rng.randint(1, 999)}/{today:%m/%Y}", f"seed:co:{tag}:{i}", user="firma" if f is self.flota else "payments.operator", customer_id=f["id"])
            for i in range(rng.randint(1, 4)):
                f, (country, bic, ccy) = rng.choice(self.firms), rng.choice(FOREIGN)
                amount = self.amount(800, 60_000)
                if balance(db, f["account"])["available"] > amount * 20:
                    self.pay(db, f["account"], rng.choice(["Musterhandel GmbH", "Exemple SARL", "Sample Supplies Ltd", "Ukázka s.r.o."]), f"{rng.randint(10**9, 10**10 - 1)}" if country == "US" else self.foreign_iban(country), amount, f"Invoice {rng.randint(1000, 9999)}", f"seed:x:{tag}:{i}", currency=ccy, creditor_bic=bic, creditor_country=country)
                eur = next((x for x in self._shuffled(self.firms) if "EUR" in x["accounts"]), None)
                if eur and rng.random() < .5:
                    number = db.val("SELECT number FROM core.accounts WHERE id=%s", (eur["accounts"]["EUR"],))
                    self.receive(db, number, rng.choice(["Musterhandel GmbH", "Exemple SARL"]), self.amount(900, 70_000), f"Export invoice {rng.randint(100, 999)}", f"seed:xi:{tag}:{i}", "SEPA", "EUR")
            if self.profile == "demo":
                self._trouble(db, n)
            self._treasury(db, n, tag)
            if dom <= 25 and dom >= 20 and not getattr(self, "tax_month", None) == today.month:
                self.tax_month = today.month
                for f in self.firms[: max(len(self.firms) // 2, 2)]:
                    nip = db.val("SELECT nip FROM crm.companies WHERE customer_id=%s", (f["id"],))
                    amount = rnd(f["revenue"] / 12 * D("0.02"))
                    if balance(db, f["account"])["available"] > amount * 2:
                        self.pay(db, f["account"], "Urząd Skarbowy", payments.tax_account(nip), amount, f"/TI/{nip}/OKR/{today:%y}M{today.month:02d}/SFP/VAT-7", f"seed:tax:{tag}:{f['id']}", kind="TAX", rail="ELIXIR", extra={"form": "VAT-7"})
            self._bank_costs(db, today)
            if n == 3:
                self._events(db)
            if n == 6 or (n == 3 and self.profile == "test"):
                self._corporate(db)
            if self.profile == "demo":
                self._occasions(db, n, tag)
            if last:
                self._open_items(db)

    def _payday(self, today: date, day: int) -> bool:
        """True on the first business day on or after `day`."""
        target = today.replace(day=day)
        while not is_business_day(target):
            target += timedelta(1)
        return target == today

    TROUBLE = {"default": (14, 999), "late": (70, 999), "recovering": (40, 88)}  # first and last day without income

    def _defaulting(self, p: dict, n: int) -> bool:
        first, last = self.TROUBLE.get(p.get("trouble"), (999, 999))
        return first <= n <= last

    def _trouble(self, db: Db, n: int):
        """Some borrowers lose their income: they stop earning, empty the account and miss instalments."""
        if n == 12:
            borrowers = [p for p in self.people if "personal" in p or "mortgage" in p]
            for p, kind in zip(self.rng.sample([p for p in borrowers if p is not self.klara], 14), ["default"] * 5 + ["late"] * 4 + ["recovering"] * 5, strict=True):
                p["trouble"] = kind
            owing = {r["customer_id"] for r in db.all("SELECT l.customer_id FROM lending.loans l JOIN lending.products p ON p.code=l.product_code WHERE p.segment='CORPORATE' AND NOT p.revolving AND l.principal BETWEEN 5000000 AND 16000000")}
            next(f for f in reversed(self.firms) if f["id"] in owing)["trouble"] = "default"
        for p in self.people + self.firms:
            for part in range(12 if self._defaulting(p, n) else 0):  # a company moves its money in parts below the approval threshold
                have = balance(db, p["account"])["available"]
                if have > 60:
                    self.pay(db, p["account"], "Rachunek w innym banku", self.external_iban(), min(have - 50, D(950_000)), "Przeniesienie środków", f"seed:out:{db.today:%y%m%d}:{p['id']}:{part}")

    def _payroll(self, db: Db, today: date):
        for f in self.firms[1:6]:
            staff = [p for p in self.people if p["employer"] is f and not self._defaulting(p, 0)]
            if not staff or balance(db, f["account"])["available"] < sum(p["income"] for p in staff) * 2:
                continue
            content = "nazwa;rachunek;kwota;tytul\n" + "\n".join(f"{p['name']};{p['iban']};{p['income']:.2f};Wynagrodzenie {today:%m/%Y}".replace(".", ",") for p in staff)
            b = payments.submit_batch(self.as_(db, "payments.operator"), f["account"], "SALARY", content)
            self.approve(db, "batch", b["id"], "payments.supervisor")

    def _treasury(self, db: Db, n: int, tag: str):
        cp = {r["name"].split(" (")[0]: r["id"] for r in db.all("SELECT id, name FROM treasury.counterparties")}
        k = 1 if self.profile == "demo" else D("0.1")

        def deal(kind, name, notional, rate, days, ccy="PLN", **kw):
            end = db.today + timedelta(days)
            while not is_business_day(end):
                end += timedelta(1)
            d = treasury.propose(self.as_(db, "dealer"), {"kind": kind, "counterparty_id": cp[name], "currency": ccy, "notional": D(notional) * k, "rate": D(str(rate)), "start_date": db.today, "maturity_date": end, "floating_index": None, "pay_fixed": None, **kw})
            self.approve(db, "treasury_deal", d["id"], "head.treasury")

        def trade(pf, ticker, qty, side="BUY"):
            s = db.need("SELECT id FROM invest.securities WHERE ticker LIKE %s ORDER BY id LIMIT 1", (ticker + "%",))
            t = invest.propose_trade(self.as_(db, "invest.analyst"), db.val("SELECT id FROM invest.portfolios WHERE code=%s", (pf,)), s["id"], side, D(int(qty * k)), None)
            self.approve(db, "trade", t["id"], "head.treasury", "cfo")
        if n == 1:
            bonds = [r["ticker"] for r in db.all("SELECT ticker FROM invest.securities WHERE ticker LIKE 'OSD%%' ORDER BY maturity")]
            for t, q in zip(bonds, (48_000, 34_000, 18_000, 7_000, 3_000), strict=True):
                trade("LIQ", t, q)
            trade("LIQ", "BSD", 2_600)
            trade("INV", bonds[2], 9_000)
            for t, q in (("TAT", 5_000), ("BAL", 4_000), ("LEC", 2_500), ("ODR", 4_500)):
                trade("INV", t, q)
            trade("INV", "NRW", 9_000)
            trade("TRD", bonds[1], 5_000)
            for t, q in (("SUD", 9_000), ("KRP", 12_000), ("BLT", 8_000), ("MZR", 7_000)):
                trade("TRD", t, q)
            deal("MM_BORROWING", "Musterbank Frankfurt", 30_000_000, .0415, 270)
            deal("IRS", "Banque Exemple", 60_000_000, .0428, 1825, floating_index="WIBOR3M", pay_fixed=True)
            deal("IRS", "Banque Exemple", 45_000_000, .0435, 3650, floating_index="WIBOR3M", pay_fixed=True)
            deal("IRS", "Musterbank Frankfurt", 40_000_000, .0432, 2555, floating_index="WIBOR3M", pay_fixed=True)
        if n % 5 == 2:
            nbp = db.val("SELECT sum(debit_total-credit_total) FROM core.balances b JOIN core.accounts a ON a.id=b.account_id WHERE a.gl_code='1020' AND a.currency='PLN'")
            spare = int(max(nbp - 45_000_000 * k, 0) / 5_000_000 / k) * 5_000_000
            if spare:
                deal("NBP_BILL", "Narodowy Bank Polski", min(spare, 250_000_000), .0400, 7)
        if n % 14 == 3:
            deal("MM_PLACEMENT", self.rng.choice(["Bank Alfa", "Bank Beta"]), self.rng.choice([10, 15, 20]) * 1_000_000, .0405, self.rng.choice([14, 30, 60]))
        if n % 10 == 6:
            trade("TRD", self.rng.choice(["SUD", "KRP", "BLT", "MZR"]), self.rng.randint(5, 25) * 100, self.rng.choice(["BUY", "SELL"]))
        self.as_(db, "dealer")
        for p in fx.positions(db):  # keep the open position small
            if abs(p["net_pln"]) > 900_000 * k:
                amount = rnd(abs(p["net"]), p["currency"])
                if p["net"] < 0:
                    fx.interbank_deal(db, "PLN", p["currency"], amount, f"seed:sq:{tag}:{p['currency']}")
                else:
                    pln = rnd(amount * p["mid"] * D("0.999"))
                    fx.interbank_deal(db, p["currency"], "PLN", pln, f"seed:sq:{tag}:{p['currency']}")
        # customers exchange currency
        who = next((x for x in self._shuffled(self.people + self.firms) if x["accounts"].keys() & {"EUR", "USD", "GBP", "CHF"}), None)
        if who:
            ccy = sorted(who["accounts"].keys() & {"EUR", "USD", "GBP", "CHF"})[0]
            user = self.as_(db, "corporate.advisor" if who["kind"] == "COMPANY" else "advisor")
            amount = self.amount(100, 4000) * (20 if who["kind"] == "COMPANY" else 1)
            if self.rng.random() < .6 and balance(user, who["account"])["available"] > amount * 6:
                q = fx.quote(user, "PLN", ccy, buy_amount=amount)
                fx.execute_quote(user, q["id"], who["account"], who["accounts"][ccy])
            elif balance(user, who["accounts"][ccy])["available"] > amount:
                q = fx.quote(user, ccy, "PLN", sell_amount=amount)
                fx.execute_quote(user, q["id"], who["accounts"][ccy], who["account"])

    def _bank_costs(self, db: Db, today: date):
        k = 1 if self.profile == "demo" else D("0.02")
        if self._payday(today, 25):
            staff = D(1_480_000) * k
            post(self.as_(db, "chief.accountant"), "PAYROLL", f"Wynagrodzenia pracowników {today:%m/%Y}", [dr(gl(db, "5210", "PLN"), staff, "PLN"), cr(gl(db, "1020", "PLN"), staff, "PLN")], f"seed:payroll:{today:%Y%m}")
        if self._payday(today, 12):
            for i, (party, code, net) in enumerate([("Czynsze Demo sp. z o.o.", "5220", 210_000), ("Centrum Danych Przykład S.A.", "5220", 165_000), ("Izba Rozliczeń (model)", "5110", 48_000), ("Agencja Reklamowa Wzór", "5220", 72_000)]):
                x = accounting.register_invoice(self.as_(db, "accountant"), {"kind": "PAYABLE", "number": f"FV/{today:%Y/%m}/{i + 1:03d}", "party": party, "party_nip": self.nip(), "gl_code": code, "net": rnd(D(net) * k), "vat": rnd(D(net) * k * D("0.23")), "issued_on": today - timedelta(3), "due_on": today + timedelta(14), "description": "Usługi za miesiąc"})
                self.approve(db, "invoice", x["id"], "chief.accountant")
        for x in db.all("SELECT id, due_on, party FROM accounting.invoices WHERE status='POSTED' AND kind='PAYABLE' AND due_on <= %s", (today + timedelta(2),)):
            if not (self.end - x["due_on"] < timedelta(25) and "Reklamowa" in x["party"]):
                accounting.settle_invoice(self.as_(db, "chief.accountant"), x["id"])

    def _events(self, db: Db):
        """Things that make each module worth opening."""
        t, firms = db.today, self.firms
        add = add_standing_order
        self.as_(db, "klient")
        add(db, {"account_id": self.klara["account"], "creditor_name": "Najem mieszkania - Kamienica", "creditor_iban": self.external_iban(), "amount": D(2350), "title": "Czynsz", "frequency": "MONTHLY", "start_on": next_business_day(t), "end_on": None})
        add(db, {"account_id": self.klara["account"], "creditor_name": "Klara Jaskółka", "creditor_iban": db.val("SELECT number FROM core.accounts WHERE id=%s", (self.klara["accounts"]["savings"],)), "amount": D(800), "title": "Oszczędzanie", "frequency": "MONTHLY", "start_on": t + timedelta(9), "end_on": None})
        self.as_(db, "payments.operator")
        for p in self.people[2:: 6]:
            add(db, {"account_id": p["account"], "creditor_name": "Najem mieszkania - Kamienica", "creditor_iban": self.external_iban(), "amount": D(self.rng.randint(8, 24) * 100), "title": "Czynsz najmu", "frequency": "MONTHLY", "start_on": t + timedelta(self.rng.randint(1, 25)), "end_on": None})
        nip, iban = self.nip(), self.external_iban()
        for i, p in enumerate([self.klara, *self.people[3:: 8]]):
            db.insert("payments.mandates", reference=f"UMOWA/{i + 1:05d}", account_id=p["account"], creditor_name="Energia Demo S.A.", creditor_nip=nip, creditor_iban=iban, max_amount=D(600), signed_on=t)
        dept = {"PAY": "Wyjaśnić odrzucone płatności Elixir", "COMPL": "Przygotować kwartalny raport AML dla Zarządu", "RISK": "Walidacja modelu PD kredytów gotówkowych", "FIN": "Uzgodnić rachunek nostro EUR", "RETAIL": "Szkolenie doradców: Rekomendacja S", "IT": "Przegląd uprawnień uprzywilejowanych", "TREAS": "Aktualizacja planu awaryjnego płynności"}
        for i, (d, title) in enumerate(dept.items()):
            db.insert("org.tasks", title=title, department_code=d, priority=["HIGH", "NORMAL", "CRITICAL", "NORMAL"][i % 4], due_on=self.end + timedelta(i * 3 - 4), created_by=self.users["ceo"].user_id, status=["OPEN", "IN_PROGRESS"][i % 2])
        for cat, title, loss, rec, status in [("EXTERNAL_FRAUD", "Phishing - przejęcie sesji klienta", 18_400, 6_000, "MITIGATED"), ("SYSTEM_FAILURE", "Niedostępność kanału mobilnego przez 47 minut", 0, 0, "CLOSED"), ("PROCESS", "Podwójna wypłata gotówki w oddziale", 5_000, 5_000, "CLOSED"), ("EXTERNAL_FRAUD", "Karta użyta w sklepie internetowym bez zgody klienta", 2_310, 2_310, "CLOSED"), ("PHYSICAL_ASSETS", "Zalanie pomieszczenia archiwum", 41_000, 30_000, "OPEN")]:
            db.insert("risk.operational_events", category=cat, title=title, detail="Zdarzenie syntetyczne", occurred_on=t - timedelta(self.rng.randint(0, 60)), gross_loss=loss, recovered=rec, status=status, reported_by=self.users["risk.analyst"].user_id)
        for ticker, rating, title, body in [("NRW", "OVERWEIGHT", "Nordwia: marże rosną szybciej od wolumenów", "Syntetyczna analiza. Rentowność operacyjna poprawia się trzeci kwartał z rzędu; ryzykiem są ceny paliw."), ("LEC", "UNDERWEIGHT", "Lechmar: wysoka dźwignia przed refinansowaniem", "Syntetyczna analiza. Obligacje zapadają w okresie wysokich stóp; preferujemy krótszy termin."), ("SUD", "NEUTRAL", "Sudetia: wycena uwzględnia już wzrost", "Syntetyczna analiza. Portfel zamówień stabilny, wskaźniki powyżej średniej sektora.")]:
            db.insert("invest.research", security_id=db.val("SELECT id FROM invest.securities WHERE ticker LIKE %s LIMIT 1", (ticker + "%",)), title=title, body=body, rating=rating, author_id=self.users["invest.analyst"].user_id, published_on=t)
        for i, (kind, title, value, stage) in enumerate([("M_AND_A_ADVISORY", "Doradztwo przy przejęciu producenta opakowań", 42_000_000, "DUE_DILIGENCE"), ("CAPITAL_RAISING", "Podwyższenie kapitału przed budową zakładu", 28_000_000, "DEAL_STRUCTURING"), ("MEZZANINE", "Finansowanie mezzanine portfela farm wiatrowych", 35_000_000, "ORIGINATION")]):
            db.insert("corporate.merchant_mandates", customer_id=firms[(i + 1) % len(firms)]["id"], kind=kind, title=title, value_pln=value, fee_pct=D("0.0125"), stage=stage, probability=D(["0.4", "0.6", "0.3"][i]), target_close=self.end + timedelta(60 + 40 * i))
        for subject, body, bank in [("Witamy w Banku Polskim", "Dziękujemy za założenie konta. Opiekunem Pani rachunku jest Kinga Poranek.", True), ("Pytanie o limit karty", "Dzień dobry, czy mogę podnieść dzienny limit na czas urlopu?", False), ("Re: Pytanie o limit karty", "Tak, limit można zmienić samodzielnie w zakładce Karty. Zmiana działa od razu.", True)]:
            db.insert("crm.messages", customer_id=self.klara["id"], from_bank=bank, author_id=self.users["advisor" if bank else "klient"].user_id, subject=subject, body=body)
        for i, (cat, subject) in enumerate([("COMPLAINT", "Nieuznany zwrot za zakup internetowy"), ("PAYMENT", "Przelew nie dotarł do odbiorcy"), ("ENQUIRY", "Prośba o zaświadczenie o saldzie"), ("CARD", "Karta nie działa w terminalu"), ("LOAN", "Pytanie o wcześniejszą spłatę"), ("TECHNICAL", "Problem z logowaniem")]):
            p = self.people[(i * 7) % len(self.people)]
            c = db.need("SELECT branch_id FROM crm.customers WHERE id=%s", (p["id"],))
            db.insert("crm.service_cases", customer_id=p["id"], branch_id=c["branch_id"], category=cat, subject=subject, detail="Zgłoszenie syntetyczne", due_on=self.end + timedelta(i * 6 - 5), status=["OPEN", "IN_PROGRESS"][i % 2])
        db.insert("compliance.gdpr_requests", customer_id=self.klara["id"], kind="ACCESS", detail="Wniosek o kopię danych", due_on=self.end + timedelta(12))
        for tpp, scope, who in (("Budżet Domowy Demo sp. z o.o.", "AIS", self.klara), ("Księgowość Online Demo S.A.", "AIS", self.flota), ("Płatności Demo S.A.", "PIS", self.klara)):
            db.exec("INSERT INTO compliance.psd2_consents(customer_id, tpp_name, tpp_id, scope, account_ids, expires_at) VALUES (%s,%s,%s,%s,%s, now() + interval '90 days')", (who["id"], tpp, f"PSDPL-KNF-SYN{len(tpp):04d}", scope, [who["account"]]))

    def _corporate(self, db: Db):
        specs = [("LETTER_OF_CREDIT", "Musterhandel GmbH", "DE", 1_250_000, None, 140), ("GUARANTEE", "Gmina Przykładowa", "PL", 800_000, None, 365), ("GUARANTEE", "Zarząd Dróg (model)", "PL", 2_400_000, None, 540), ("INVOICE_FINANCING", "Sieć Handlowa Demo", "PL", 640_000, D("0.85"), 60), ("LETTER_OF_CREDIT", "Exemple SARL", "FR", 720_000, None, 40), ("INVOICE_FINANCING", "Fabryka Wzorcowa sp. z o.o.", "PL", 310_000, D("0.80"), 160)]
        for i, (kind, party, country, amount, advance, days) in enumerate(specs):
            f = self.firms[i % 3]
            t = corporate.propose(self.as_(db, "corporate.advisor"), {"kind": kind, "customer_id": f["id"], "account_id": f["account"], "counterparty": party, "counterparty_country": country, "amount": D(amount), "currency": "PLN", "advance_pct": advance, "fee_rate": D("0.015"), "expires_on": db.today + timedelta(days), "terms": "Warunki syntetyczne"})
            self.approve(db, "trade_instrument", t["id"], "head.corporate")

    def _occasions(self, db: Db, n: int, tag: str):
        t = db.today
        if n == 9:  # credit cards
            for p in self.people[0:: 14]:
                r = accounts.request_credit_card(self.as_(db, "advisor"), p["id"], D(self.rng.choice([5_000, 8_000, 12_000])))
                approvals.vote(self.as_(db, "credit.officer"), r["id"], "APPROVE", None)
                card = db.one("SELECT id FROM core.cards WHERE customer_id=%s AND kind='CREDIT'", (p["id"],))
                accounts.move_card(db, card["id"], "activate")
                p["credit"] = card["id"]
        if n > 9 and n % 3 == 0:
            for i, p in enumerate(self.people[0:: 14]):
                accounts.authorise_card(self.as_(db, "system"), p["credit"], *self.rng.choice(MERCHANTS), self.amount(40, 700), "ONLINE", f"seed:cc:{tag}:{i}")
            if n % 21 == 0:
                for i, p in enumerate(self.people[14:: 28]):
                    acc = db.one("SELECT a.id, b.balance FROM core.cards c JOIN core.accounts a ON a.id=c.account_id JOIN core.account_balances b ON b.account_id=a.id WHERE c.id=%s", (p["credit"],))
                    part = rnd(acc["balance"] * D("0.6"))
                    if part and balance(db, p["account"])["available"] > part:
                        post(db, "CARD_REPAYMENT", "Spłata karty kredytowej", [dr(p["account"], part, "PLN"), cr(acc["id"], part, "PLN")], f"seed:ccr:{tag}:{i}")
        if n in (30, 75, 118):  # structuring pattern below the reporting threshold
            p = self.people[n]
            self.fund_from_abroad(db, p, tag)
            for i in range(4):
                self.pay(db, p["account"], "Kantor Przykład", self.external_iban(), D(48_000 + i * 700), "Rozliczenie", f"seed:str:{tag}:{i}")
        if n in (52, 126):
            self.pay(db, self.firms[4]["account"], "Demonstracja Export Import", self.external_iban(), D(64_500), "Kontrakt 7/2026", f"seed:sanc:{tag}")
        if n in (20, 63, 101):
            self.pay(db, self.firms[7]["account"], "Bosphorus Trading Demo", "TR330006100519786457841326", D(92_000), "Machinery parts", f"seed:tr:{tag}", currency="EUR", creditor_bic="TSTADEFFXXX", creditor_country="TR")
        if n % 22 == 11:  # direct debit collection
            for m in db.all("SELECT reference FROM payments.mandates WHERE status='ACTIVE' ORDER BY id"):
                payments.collect_direct_debit(self.as_(db, "payments.operator"), m["reference"], self.amount(60, 420), "Energia elektryczna", f"seed:dd:{tag}:{m['reference']}")
        if n % 30 == 17:  # a beneficiary bank returns a payment
            p = db.one("SELECT id FROM payments.payments WHERE rail='ELIXIR' AND direction='OUT' AND status='SETTLED' AND kind='TRANSFER' AND amount < 5000 ORDER BY id DESC LIMIT 1")
            payments.return_payment(self.as_(db, "payments.operator"), p["id"], "AC04")
        if n == 40:
            i = invest.create_issuance(self.as_(db, "invest.analyst"), {"issuer_id": self.firms[2]["id"], "name": f"{self.firms[2]['name']} 3Y", "currency": "PLN", "target": D(6_000_000), "face_value": D(1000), "coupon": D("0.0725"), "term_years": 3, "fee_pct": D("0.0125")})
            for f, amount in zip([x for x in sorted(self.firms, key=lambda x: -balance(db, x["account"])["available"]) if x is not self.firms[2]], (3_000_000, 2_500_000, 2_200_000), strict=False):
                invest.place_order(db, i["id"], f["account"], D(amount), D("0.0700"))
            invest.allocate(db, i["id"])
            self.approve(db, "issuance", i["id"], "head.treasury")
        if n == 110:
            i = invest.create_issuance(self.as_(db, "invest.analyst"), {"issuer_id": self.firms[5]["id"], "name": f"{self.firms[5]['name']} 5Y", "currency": "PLN", "target": D(9_000_000), "face_value": D(1000), "coupon": D("0.0690"), "term_years": 5, "fee_pct": D("0.0110")})
            invest.place_order(db, i["id"], self.firms[8]["account"], D(4_000_000), None)
        if n == 95:
            f = next(x for x in self.firms if "EUR" in x["accounts"] and x is not self.firms[-1])
            day = t + timedelta(75)
            while not is_business_day(day):
                day += timedelta(1)
            fx.book_forward(self.as_(db, "corporate.advisor"), f["account"], f["accounts"]["EUR"], D(850_000), day)
        if n % 9 == 0:  # analysts work through the alert queue
            for a in db.all("SELECT id, rule_code FROM compliance.alerts WHERE status='OPEN' AND rule_code<>'SANCTIONS_MATCH' ORDER BY id LIMIT 40"):
                r = self.rng.random()
                if a["rule_code"] == "STRUCTURING":
                    compliance.close_alert(self.as_(db, "head.compliance"), a["id"], "REPORTED", "Uzasadnione podejrzenie - zawiadomienie GIIF")
                elif r < .8:
                    compliance.close_alert(self.as_(db, "aml.analyst"), a["id"], "DISMISSED", "Transakcja zgodna z profilem i dokumentami")
                elif r < .9:
                    compliance.close_alert(self.as_(db, "aml.analyst"), a["id"], "INVESTIGATING", "Poproszono klienta o dokumenty")
        if n == 60:
            s = db.one("SELECT id FROM compliance.screenings WHERE status='POTENTIAL_MATCH' AND payment_id IS NOT NULL ORDER BY id LIMIT 1")
            compliance.resolve_screening(self.as_(db, "head.compliance"), s["id"], True, "Potwierdzone trafienie na liście MSWiA")
        self._close_books(db)

    def fund_from_abroad(self, db: Db, p: dict, tag: str):
        self.receive(db, p["iban"], "Nieznany Nadawca Demo", D(210_000), "Darowizna", f"seed:gift:{tag}")

    def _close_books(self, db: Db):
        """Reconcile nostro accounts and close the previous month once it is a few days old."""
        t = db.today
        if t.day < 8:
            return
        p = db.one("SELECT * FROM accounting.periods WHERE status='OPEN' AND ends_on < %s ORDER BY starts_on LIMIT 1", (t.replace(day=1),))
        if not p or t.replace(day=1) - p["ends_on"] == timedelta(1) and self.end - t < timedelta(20):
            return  # the latest month stays open so that the close can be tried out
        day = db.val("SELECT max(snapshot_date) FROM accounting.daily_balances WHERE snapshot_date <= %s", (p["ends_on"],))
        s = accounting.sandbox_statement(self.as_(db, "accountant"), gl(db, "1020", "PLN"), day)
        db.exec("UPDATE accounting.statement_lines SET status='EXPLAINED', note='Opłata NBP - ujęta w kolejnym miesiącu' WHERE statement_id=%s AND status='UNMATCHED'", (s["id"],))
        accounting.request_close(self.as_(db, "chief.accountant"), p["id"])
        self.approve(db, "period", p["id"], "cfo")

    def _open_items(self, db: Db):
        """Leave realistic work in every queue."""
        ppl, firms = self._shuffled([p for p in self.people if "personal" not in p and p["income"] > 6000]) or self.people, self.firms
        self.loan(db, ppl[0], "PERSONAL", D(24_000), 36, stop="SUBMITTED")
        self.loan(db, ppl[-1], "PERSONAL", D(38_000), 48, stop="ASSESSED")
        self.loan(db, ppl[len(ppl) // 2], "MORTGAGE", D(320_000), 300, collateral=("RESIDENTIAL", D(520_000)), stop="IN_APPROVAL")
        self.loan(db, firms[1], "EQUIPMENT", D(900_000), 60, collateral=("EQUIPMENT", D(1_300_000)), stop="IN_APPROVAL")
        self.loan(db, firms[2], "BUSINESS", D(600_000), 48, stop="APPROVED")
        payments.create(self.as_(db, "firma"), debtor_account_id=self.flota["account"], creditor_name="Stocznia Remontowa Demo", creditor_iban=self.external_iban(), amount=D(286_400), title="FV 114/12 remont floty", key="seed:open:1", customer_id=self.flota["id"])
        rich = max(firms, key=lambda f: balance(db, f["account"])["available"] if f is not self.flota else 0)
        payments.create(self.as_(db, "payments.operator"), debtor_account_id=rich["account"], creditor_name="Generalny Wykonawca Demo", creditor_iban=self.external_iban(), amount=D(1_000_000), title="Transza 3 - budowa hali", key="seed:open:2")
        payments.create(self.as_(db, "klient"), debtor_account_id=self.klara["account"], creditor_name="Biuro Podróży Demo", creditor_iban=self.external_iban(), amount=D(1890), title="Zaliczka - wyjazd", key="seed:open:3", execute_on=next_business_day(db.today + timedelta(5)), customer_id=self.klara["id"])
        corporate.propose(self.as_(db, "corporate.advisor"), {"kind": "GUARANTEE", "customer_id": firms[3]["id"], "account_id": firms[3]["account"], "counterparty": "Port Morski (model)", "counterparty_country": "PL", "amount": D(1_100_000), "currency": "PLN", "advance_pct": None, "fee_rate": D("0.014"), "expires_on": db.today + timedelta(300), "terms": "Gwarancja należytego wykonania"})
        cp = db.val("SELECT id FROM treasury.counterparties WHERE name LIKE 'Bank Alfa%%'")
        end = next_business_day(db.today + timedelta(13))
        treasury.propose(self.as_(db, "dealer"), {"kind": "MM_PLACEMENT", "counterparty_id": cp, "currency": "PLN", "notional": D(5_000_000), "rate": D("0.0398"), "start_date": db.today, "maturity_date": end, "floating_index": None, "pay_fixed": None})
        accounting.propose_adjustment(self.as_(db, "accountant"), "Korekta błędnej klasyfikacji kosztów usług IT", [{"gl_code": "5220", "side": "D", "amount": D("12400.00"), "currency": "PLN"}, {"gl_code": "5910", "side": "C", "amount": D("12400.00"), "currency": "PLN"}], None)
        self.as_(db, "aml.analyst")
        end = db.today.replace(day=1) - timedelta(1)
        if self.profile == "demo":
            for code in ("NBP_BSI", "NBP_RESERVE", "COREP_LCR", "FINREP_BS"):
                content, checks = regulatory.build(db, code, end.replace(day=1), end)
                db.insert("compliance.regulatory_reports", code=code, authority=regulatory.REPORTS[code][0], period_end=end, status="VALIDATED" if all(c["passed"] for c in checks) else "DRAFT", content=content, validation=checks, created_by=db.user_id)

    def run(self):
        self.foundation()
        self.capital()
        self.population()
        for n in range(1, self.cfg["days"] + 1):
            self.day(n)
            if n < self.cfg["days"]:
                eod.run(self.users["system"])
            if n % 10 == 0:
                log.info("day %s of %s", n, self.cfg["days"])
        if self.profile == "demo":
            backdate(self.start)


def backdate(start: date):
    """Give the generated history plausible clock times. Needs the owner role and runs only for synthetic data: the application role cannot do this."""
    if settings().is_production:
        raise RuntimeError("synthetic data is not available in production")
    with psycopg.connect(settings().owner_database_url) as c:
        c.execute("""UPDATE payments.payments p SET created_at=t.at, accepted_at=CASE WHEN accepted_at IS NOT NULL THEN t.at + interval '2 seconds' END,
              completed_at=CASE WHEN completed_at IS NOT NULL THEN t.at + CASE rail WHEN 'INTERNAL' THEN interval '3 seconds' WHEN 'EXPRESS_ELIXIR' THEN interval '7 seconds' WHEN 'BLIK' THEN interval '4 seconds' WHEN 'TARGET' THEN interval '40 seconds' WHEN 'SORBNET' THEN interval '35 seconds'
                ELSE make_interval(mins => 45 + (hashint8(id) & 127)) END END
            FROM (SELECT id AS pid, (COALESCE(booked_on, LEAST(execute_on, core.business_date()))::timestamp + interval '8 hours' + make_interval(secs => (hashint8(id*31) & 32767)))::timestamptz AS at FROM payments.payments) t WHERE t.pid=p.id""")
        for table in ("payments.events", "core.journals"):
            c.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        c.execute("""UPDATE payments.events e SET at = CASE WHEN e.to_status IN ('SETTLED','FAILED','RETURNED','REJECTED','CANCELLED') THEN COALESCE(p.completed_at, p.created_at) WHEN e.to_status='SENT' THEN COALESCE(p.completed_at - interval '1 second', p.created_at)
            WHEN e.to_status='ACCEPTED' THEN COALESCE(p.accepted_at, p.created_at) ELSE p.created_at END FROM payments.payments p WHERE p.id=e.payment_id""")
        c.execute("UPDATE core.journals SET created_at=(booking_date::timestamp + interval '7 hours' + make_interval(secs => (hashint8(id) & 32767)))::timestamptz")
        for table in ("payments.events", "core.journals"):
            c.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
        c.execute("UPDATE crm.customers SET created_at = created_at - make_interval(days => 200 + (hashint8(id) & 2047))")
        c.execute("UPDATE compliance.alerts a SET created_at=p.created_at, closed_at=CASE WHEN a.closed_at IS NOT NULL THEN p.created_at + interval '3 days' END FROM payments.payments p WHERE p.id=a.payment_id")
        c.execute("""UPDATE lending.applications a SET created_at=(COALESCE((SELECT start_date FROM lending.loans l WHERE l.application_id=a.id), core.business_date()) - 6)::timestamptz""")


def seed(profile: str = "demo", end: date | None = None):
    if settings().is_production:
        raise RuntimeError("synthetic data is not available in production")
    end = end or date.today()
    while not is_business_day(end):
        end -= timedelta(1)
    Seeder(profile, end).run()
