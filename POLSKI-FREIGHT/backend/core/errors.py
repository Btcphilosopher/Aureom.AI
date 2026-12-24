"""API errors carry a stable code plus a message in the caller's language."""

from fastapi import Request
from fastapi.responses import JSONResponse

MESSAGES: dict[str, tuple[str, str]] = {
    # code: (Polish, English)
    "invalid_credentials": ("Nieprawidłowy e-mail lub hasło.", "Incorrect e-mail or password."),
    "mfa_required": (
        "Wymagany kod uwierzytelniania dwuskładnikowego.",
        "A two-factor authentication code is required.",
    ),
    "mfa_invalid": ("Nieprawidłowy kod uwierzytelniania.", "Incorrect authentication code."),
    "mfa_already_enabled": (
        "Uwierzytelnianie dwuskładnikowe jest już włączone.",
        "Two-factor authentication is already enabled.",
    ),
    "not_authenticated": ("Zaloguj się, aby kontynuować.", "Sign in to continue."),
    "session_expired": ("Sesja wygasła. Zaloguj się ponownie.", "The session has expired. Sign in again."),
    "forbidden": ("Twoja rola nie pozwala na tę operację.", "Your role does not permit this action."),
    "too_many_requests": ("Zbyt wiele prób. Spróbuj ponownie później.", "Too many attempts. Try again later."),
    "email_taken": ("Konto z tym adresem e-mail już istnieje.", "An account with this e-mail already exists."),
    "not_found": ("Nie znaleziono.", "Not found."),
    "validation_error": ("Sprawdź wprowadzone dane.", "Check the submitted data."),
    "conflict": ("Operacja koliduje z aktualnym stanem danych.", "The action conflicts with the current state."),
    "company_not_verified": ("Firma nie została jeszcze zweryfikowana.", "The company has not been verified yet."),
    "carrier_not_eligible": (
        "Licencja lub ubezpieczenie przewoźnika jest nieważne.",
        "The carrier's licence or insurance is not valid.",
    ),
    "listing_not_open": ("Oferta ładunku nie jest już otwarta.", "This cargo listing is no longer open."),
    "listing_locked": ("Nie można zmienić ładunku po otrzymaniu ofert.", "Cargo cannot be changed once offers exist."),
    "own_listing": ("Nie można złożyć oferty na własny ładunek.", "You cannot bid on your own cargo."),
    "offer_not_open": ("Oferta nie jest już aktywna.", "This offer is no longer active."),
    "offer_exists": (
        "Twoja firma ma już aktywną ofertę na ten ładunek.",
        "Your company already has an active offer for this cargo.",
    ),
    "awaiting_other_party": ("Oczekiwanie na odpowiedź drugiej strony.", "Waiting for the other party to respond."),
    "credit_limit_exceeded": (
        "Przekroczono limit kredytowy klienta.",
        "The customer's credit limit would be exceeded.",
    ),
    "invalid_transition": ("Taka zmiana statusu nie jest dozwolona.", "This status change is not allowed."),
    "pod_required": ("Wymagany jest dokument potwierdzenia dostawy.", "A proof-of-delivery document is required."),
    "carrier_authorisation_required": ("Wymagana jest zgoda przewoźnika.", "Carrier authorisation is required."),
    "vehicle_unsuitable": ("Pojazd nie spełnia wymagań zlecenia.", "The vehicle does not meet the order requirements."),
    "driver_unsuitable": ("Kierowca nie spełnia wymagań zlecenia.", "The driver does not meet the order requirements."),
    "schedule_conflict": (
        "Pojazd lub kierowca jest już zajęty w tym terminie.",
        "The vehicle or driver is already booked for this period.",
    ),
    "engine_unavailable": (
        "Silnik obliczeniowy jest chwilowo niedostępny.",
        "The calculation engine is temporarily unavailable.",
    ),
    "no_route": ("Brak trasy spełniającej ograniczenia pojazdu.", "No route satisfies the vehicle restrictions."),
    "file_type_not_allowed": ("Niedozwolony typ pliku.", "This file type is not allowed."),
    "file_too_large": ("Plik jest zbyt duży.", "The file is too large."),
    "review_not_allowed": (
        "Ocenę może wystawić tylko zweryfikowana strona zakończonej transakcji.",
        "Only a verified party to a completed transaction may review it.",
    ),
    "already_reviewed": ("Ta przesyłka została już oceniona.", "This shipment has already been reviewed."),
    "dock_unavailable": ("Rampa jest zajęta w tym czasie.", "The dock is already booked for this time."),
    "warehouse_full": ("Brak wolnej powierzchni magazynowej.", "Not enough free warehouse capacity."),
    "overpayment": ("Kwota przekracza należność.", "The amount exceeds the outstanding balance."),
    "already_invoiced": ("Ta przesyłka została już zafakturowana.", "This shipment has already been invoiced."),
    "currency_unsupported": ("Brak kursu dla tej waluty.", "No exchange rate for this currency."),
    "bad_signature": ("Nieprawidłowy podpis żądania.", "Invalid request signature."),
    "insufficient_data": ("Zbyt mało danych do obliczeń.", "Not enough data for this calculation."),
    "internal_error": ("Wystąpił nieoczekiwany błąd.", "An unexpected error occurred."),
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: object = None):
        assert code in MESSAGES, code
        self.status, self.code, self.detail = status, code, detail
        super().__init__(code)


def language(request: Request) -> str:
    """Polish is the platform default; English only when the client asks for it first."""
    first = request.headers.get("accept-language", "pl").split(",")[0].strip().lower()
    return "en" if first.startswith("en") else "pl"


def error_response(request: Request, status: int, code: str, detail: object = None) -> JSONResponse:
    polish, english = MESSAGES[code]
    message = english if language(request) == "en" else polish
    return JSONResponse({"code": code, "message": message, "detail": detail}, status_code=status)


def not_found() -> ApiError:
    return ApiError(404, "not_found")
