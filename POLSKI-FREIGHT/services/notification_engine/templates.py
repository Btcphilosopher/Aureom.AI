"""Notification texts in Polish and English."""

TEMPLATES: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
    # code: ((Polish subject, Polish body), (English subject, English body))
    "offer_received": (
        ("Nowa oferta na ładunek {listing}", "Otrzymano ofertę {price} {currency} na ładunek {listing}."),
        ("New offer for cargo {listing}", "You received an offer of {price} {currency} for cargo {listing}."),
    ),
    "offer_countered": (
        ("Kontroferta: {listing}", "Druga strona zaproponowała {price} {currency} za ładunek {listing}."),
        ("Counteroffer: {listing}", "The other party proposed {price} {currency} for cargo {listing}."),
    ),
    "offer_rejected": (
        ("Oferta odrzucona: {listing}", "Oferta na ładunek {listing} nie została przyjęta."),
        ("Offer declined: {listing}", "Your offer for cargo {listing} was not accepted."),
    ),
    "offer_withdrawn": (
        ("Oferta wycofana: {listing}", "Przewoźnik wycofał ofertę na ładunek {listing}."),
        ("Offer withdrawn: {listing}", "A carrier withdrew its offer for cargo {listing}."),
    ),
    "contract_concluded": (
        ("Zawarto umowę {contract}", "Umowa {contract} została zawarta. Przesyłka: {shipment}."),
        ("Contract {contract} concluded", "Contract {contract} has been concluded. Shipment: {shipment}."),
    ),
    "match_proposed": (
        ("Propozycja dopasowania: {listing}", "Ładunek {listing} pasuje do Twojej oferty. Cena: {price} {currency}."),
        ("Match proposed: {listing}", "Cargo {listing} matches your listing. Price: {price} {currency}."),
    ),
    "shipment_status": (
        ("Przesyłka {shipment}", "Status przesyłki {shipment} zmienił się na: {status}."),
        ("Shipment {shipment}", "The status of shipment {shipment} is now: {status}."),
    ),
    "invoice_received": (
        ("Faktura {number}", "Wystawiono fakturę {number} na kwotę {gross} {currency}."),
        ("Invoice {number}", "Invoice {number} for {gross} {currency} has been issued to you."),
    ),
    "dispute_resolved": (
        ("Spór rozstrzygnięty: {shipment}", "Spór dotyczący przesyłki {shipment} został rozstrzygnięty."),
        ("Dispute resolved: {shipment}", "The dispute about shipment {shipment} has been resolved."),
    ),
    "company_verified": (
        ("Firma zweryfikowana", "Twoja firma może już korzystać z giełdy."),
        ("Company verified", "Your company can now trade on the exchange."),
    ),
    "company_rejected": (
        ("Weryfikacja odrzucona", "Nie udało się zweryfikować firmy. Skontaktuj się z administratorem."),
        ("Verification declined", "Your company could not be verified. Contact the administrator."),
    ),
    "company_suspended": (
        ("Konto zawieszone", "Dostęp firmy do platformy został zawieszony."),
        ("Account suspended", "Your company's access to the platform has been suspended."),
    ),
}

STATUSES = {
    "awaiting_quotation": ("oczekuje na ofertę", "awaiting quotation"),
    "quotation_received": ("otrzymano ofertę", "quotation received"),
    "contract_accepted": ("umowa zaakceptowana", "contract accepted"),
    "awaiting_collection": ("oczekuje na odbiór", "awaiting collection"),
    "collected": ("odebrano", "collected"),
    "in_transit": ("w transporcie", "in transit"),
    "at_border": ("na granicy", "at border"),
    "at_destination": ("w miejscu dostawy", "at destination"),
    "delivered": ("dostarczono", "delivered"),
    "awaiting_documentation": ("oczekuje na dokumenty", "awaiting documentation"),
    "completed": ("zakończono", "completed"),
    "disputed": ("sporna", "disputed"),
    "cancelled": ("anulowano", "cancelled"),
}


def render(code: str, data: dict[str, str], locale: str) -> tuple[str, str]:
    english = locale == "en"
    subject, body = TEMPLATES[code][english]
    values = dict(data)
    if code == "shipment_status":
        values["status"] = STATUSES[data["status"]][english]
    return subject.format(**values), body.format(**values)
