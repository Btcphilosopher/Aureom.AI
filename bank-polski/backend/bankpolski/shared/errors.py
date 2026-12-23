"""Domain errors. Each has a stable code and an English and a Polish message."""
import json

MESSAGES: dict[str, tuple[int, str, str]] = {
    # code: (HTTP status, English, Polish)
    "INTERNAL": (500, "An unexpected error occurred. Quote the request ID to support.", "Wystąpił nieoczekiwany błąd. Podaj identyfikator żądania w zgłoszeniu."),
    "RETRY": (503, "The operation collided with another one. Please try again.", "Operacja kolidowała z inną. Spróbuj ponownie."),
    "NOT_FOUND": (404, "The requested item does not exist.", "Żądany element nie istnieje."),
    "VALIDATION": (422, "Some fields are incorrect.", "Niektóre pola są nieprawidłowe."),
    "CONFLICT": (409, "An item with these details already exists.", "Element o tych danych już istnieje."),
    "CONSTRAINT": (422, "The data breaks a rule of the database.", "Dane naruszają regułę bazy danych."),
    "INVALID_STATE": (409, "This action is not possible in the current status.", "Ta operacja nie jest możliwa w bieżącym statusie."),
    # identity
    "UNAUTHENTICATED": (401, "Please sign in.", "Zaloguj się."),
    "BAD_CREDENTIALS": (401, "The user name, password or code is incorrect.", "Nieprawidłowa nazwa użytkownika, hasło lub kod."),
    "USER_LOCKED": (423, "Access is locked after repeated failed attempts. Try again later.", "Dostęp zablokowany po nieudanych próbach. Spróbuj później."),
    "TOO_MANY_REQUESTS": (429, "Too many attempts. Wait a minute.", "Zbyt wiele prób. Odczekaj minutę."),
    "FORBIDDEN": (403, "You do not have permission for this operation.", "Nie masz uprawnień do tej operacji."),
    "STEP_UP_REQUIRED": (403, "Confirm this operation with a code from your authenticator.", "Potwierdź operację kodem z aplikacji uwierzytelniającej."),
    "ROLE_CONFLICT": (409, "These roles may not be combined (segregation of duties).", "Tych ról nie można łączyć (rozdział obowiązków)."),
    "WEAK_PASSWORD": (422, "Use at least 12 characters with upper and lower case letters and a digit.", "Użyj co najmniej 12 znaków, w tym wielkich i małych liter oraz cyfry."),
    # approvals
    "FOUR_EYES_VIOLATION": (403, "You cannot approve an operation that you requested.", "Nie możesz zatwierdzić operacji, którą sam zlecasz."),
    "ALREADY_VOTED": (409, "You have already voted on this request.", "Oddano już głos w tej sprawie."),
    "APPROVAL_LIMIT_EXCEEDED": (403, "The amount exceeds your approval limit.", "Kwota przekracza Twój limit akceptacji."),
    # ledger
    "IMMUTABLE_RECORD": (409, "Posted records cannot be changed. Use a correcting entry.", "Zaksięgowanych zapisów nie można zmieniać. Użyj zapisu korygującego."),
    "IDEMPOTENCY_KEY_REQUIRED": (400, "An Idempotency-Key header is required.", "Wymagany jest nagłówek Idempotency-Key."),
    "IDEMPOTENCY_CONFLICT": (409, "This idempotency key was already used for a different request.", "Ten klucz idempotencji został użyty dla innego żądania."),
    "UNBALANCED_JOURNAL": (422, "Debits and credits do not balance.", "Strony Wn i Ma nie bilansują się."),
    "ACCOUNT_NOT_FOUND": (404, "The account does not exist.", "Rachunek nie istnieje."),
    "INVALID_AMOUNT": (422, "The amount is invalid for this currency.", "Kwota jest nieprawidłowa dla tej waluty."),
    "CURRENCY_MISMATCH": (422, "The account is held in a different currency.", "Rachunek jest prowadzony w innej walucie."),
    "ACCOUNT_CLOSED": (409, "The account is closed.", "Rachunek jest zamknięty."),
    "ACCOUNT_BLOCKED": (409, "The account is blocked for this operation.", "Rachunek jest zablokowany dla tej operacji."),
    "INSUFFICIENT_FUNDS": (409, "There are not enough available funds.", "Brak wystarczających środków."),
    "CREDIT_LIMIT_EXCEEDED": (409, "The credit limit would be exceeded.", "Limit kredytowy zostałby przekroczony."),
    "LOAN_OVERPAYMENT": (422, "The amount is larger than the outstanding debt.", "Kwota przewyższa pozostałe zadłużenie."),
    "RATE_UNAVAILABLE": (503, "No exchange rate is available for this currency.", "Brak kursu dla tej waluty."),
    "CANNOT_REVERSE_REVERSAL": (409, "A reversal cannot itself be reversed.", "Storna nie można stornować."),
    "ALREADY_REVERSED": (409, "This transaction has already been reversed.", "Ta transakcja została już stornowana."),
    "PERIOD_CLOSED": (409, "The accounting period is closed.", "Okres księgowy jest zamknięty."),
    # accounts and customers
    "BALANCE_NOT_ZERO": (409, "The balance must be zero before the account is closed.", "Przed zamknięciem saldo musi wynosić zero."),
    "ACCOUNT_IN_USE": (409, "The account is still used by loans, cards, holds or standing orders.", "Rachunek jest nadal używany przez kredyty, karty, blokady lub zlecenia stałe."),
    "PRODUCT_NOT_AVAILABLE": (422, "This product is not available to this customer.", "Ten produkt nie jest dostępny dla tego klienta."),
    "BELOW_MINIMUM": (422, "The amount is below the product minimum.", "Kwota jest niższa niż minimum produktu."),
    "KYC_REQUIRED": (409, "The customer's identity has not been verified (KYC).", "Tożsamość klienta nie została zweryfikowana (KYC)."),
    "KYC_EVIDENCE_MISSING": (409, "Verification requires an approved review, complete evidence and a clear screening.", "Weryfikacja wymaga zatwierdzonego przeglądu, kompletu dokumentów i czystego wyniku screeningu."),
    "INVALID_PESEL": (422, "The PESEL number is invalid.", "Numer PESEL jest nieprawidłowy."),
    "INVALID_NIP": (422, "The tax number (NIP) is invalid.", "Numer NIP jest nieprawidłowy."),
    "INVALID_REGON": (422, "The REGON number is invalid.", "Numer REGON jest nieprawidłowy."),
    "INVALID_IBAN": (422, "The account number (IBAN) is invalid.", "Numer rachunku (IBAN) jest nieprawidłowy."),
    "INVALID_BIC": (422, "The BIC is invalid.", "Kod BIC jest nieprawidłowy."),
    # payments
    "SAME_ACCOUNT": (422, "The debit and credit accounts are the same.", "Rachunek obciążany i uznawany są takie same."),
    "RAIL_CURRENCY": (422, "This payment system does not support this currency.", "Ten system płatniczy nie obsługuje tej waluty."),
    "RAIL_LIMIT": (422, "The amount exceeds the limit of this payment system.", "Kwota przekracza limit tego systemu płatniczego."),
    "RAIL_UNREACHABLE_BANK": (422, "The recipient's bank is not reachable through this payment system.", "Bank odbiorcy nie jest dostępny w tym systemie płatniczym."),
    "RAIL_NOT_CONFIGURED": (503, "This payment system is not connected.", "Ten system płatniczy nie jest podłączony."),
    "BUREAU_NOT_CONFIGURED": (503, "No credit bureau is connected.", "Brak połączenia z biurem informacji kredytowej."),
    "COUNTRY_PROHIBITED": (422, "Payments to this country are prohibited.", "Płatności do tego kraju są zabronione."),
    "DUPLICATE_FILE": (409, "This payment file has already been submitted.", "Ten plik płatności został już przesłany."),
    "FILE_INVALID": (422, "The payment file contains errors.", "Plik płatności zawiera błędy."),
    "MANDATE_INVALID": (409, "There is no active mandate that covers this debit.", "Brak aktywnej zgody obejmującej to obciążenie."),
    "BLIK_CODE_INVALID": (422, "The BLIK code is invalid or has expired.", "Kod BLIK jest nieprawidłowy lub wygasł."),
    # lending
    "NOT_ASSESSED": (409, "The application must be assessed first.", "Wniosek musi zostać najpierw oceniony."),
    "PRODUCT_LIMIT": (422, "The amount or term exceeds the limits of this product.", "Kwota lub okres przekracza limity produktu."),
    "COLLATERAL_REQUIRED": (422, "This product requires collateral.", "Ten produkt wymaga zabezpieczenia."),
    # treasury / fx / investments
    "LIMIT_BREACH": (409, "The operation would breach a limit.", "Operacja naruszyłaby limit."),
    "QUOTE_EXPIRED": (409, "The quote has expired. Request a new one.", "Kwotowanie wygasło. Poproś o nowe."),
    "INSUFFICIENT_POSITION": (409, "The position is too small for this sale.", "Pozycja jest zbyt mała dla tej sprzedaży."),
    "BOOK_NOT_COVERED": (409, "Demand does not cover the issue.", "Popyt nie pokrywa emisji."),
    # accounting
    "CLOSE_CHECKS_FAILED": (409, "The period cannot be closed until all checks pass.", "Nie można zamknąć okresu, dopóki wszystkie kontrole nie zostaną spełnione."),
    "REPORT_INVALID": (409, "The report has validation errors.", "Raport zawiera błędy walidacji."),
    "SCREENING_OPEN": (409, "A possible sanctions match must be resolved first.", "Najpierw należy wyjaśnić możliwe trafienie na liście sankcyjnej."),
}


class DomainError(Exception):
    def __init__(self, code: str, **details):
        self.code = code if code in MESSAGES else "INTERNAL"
        self.details = details
        super().__init__(code)

    @property
    def status(self) -> int:
        return MESSAGES[self.code][0]

    def message(self, locale: str) -> str:
        return MESSAGES[self.code][2 if locale == "pl" else 1]


def from_database(exc) -> DomainError | None:
    """Translate PostgreSQL errors, including those raised by the posting engine, into domain errors."""
    state = getattr(exc, "sqlstate", None)
    diag = getattr(exc, "diag", None)
    if state == "BP001":
        details = {}
        if diag and diag.message_detail:
            try:
                details = json.loads(diag.message_detail)
            except ValueError:
                details = {"detail": diag.message_detail}
        return DomainError(diag.message_primary if diag else "INTERNAL", **details)
    if state == "23505":
        return DomainError("CONFLICT", constraint=diag.constraint_name)
    if state in ("23514", "23503", "23502", "22P02", "22003", "22007", "22008"):
        return DomainError("CONSTRAINT", constraint=diag.constraint_name or diag.column_name)
    if state in ("40001", "40P01", "55P03"):
        return DomainError("RETRY")
    return None
