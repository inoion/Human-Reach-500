"""Primary-phone selection: support lines beat sales/order lines; other companies' numbers are excluded.

Snippets mirror real evidence rows found in the Phase 1 crawl.
"""
from types import SimpleNamespace as NS

from app.analysis.scoring import THIRD_PARTY, phone_quality


def ev(snippet, url="https://x.example/help"):
    return NS(snippet=snippet, source_url=url, finding="phone")


def test_order_line_loses_to_support_line():
    rows = [
        ev("[visible_text] 1-800-237-8289 :: …during checkout. Placing an order by phone Call 1-800-237-8289 to place "
           "your order over the phone. Shipping to a U.S. mailing…", "https://b.example/intl"),
        ev("[visible_text] 1-888-237-8289 :: …Still have questions? Chat Chat now Call 1-888-237-8289 Visit our "
           "Support Center", "https://b.example/contact-us"),
        ev("[visible_text] 1-888-237-8289 :: …Best Buy Support Still have questions? Chat now Call 1-888-237-8289 Help",
           "https://b.example/help"),
    ]
    assert phone_quality("8882378289", rows, "Best Buy") > phone_quality("8002378289", rows, "Best Buy")


def test_order_now_sales_number_penalised():
    rows = [ev("[visible_text] 855-729-2527 :: …Official Site | Wireless ORDER NOW 855-729-2527 Switch to AT&T and…"),
            ev("[visible_text] 800.288.2020 :: …issue with your home phone? Call us at 800.288.2020 to create a repair "
               "ticket.")]
    assert phone_quality("8002882020", rows, "AT&T") > phone_quality("8557292527", rows, "AT&T")


def test_representative_and_jsonld_beat_department_line():
    rows = [ev("[jsonld] +18002211212 :: structured data (JSON-LD telephone)"),
            ev("[visible_text] 800-221-1212 :: …To speak with a representative about a new or existing reservation, "
               "call 800-221-1212 (toll-free)"),
            ev("[visible_text] 800-323-2323 :: …Contact Information General Sales & Services 800-221-1212 "
               "800-323-2323 for SkyMiles Members 800-325-1999")]
    assert phone_quality("8002211212", rows, "Delta Air Lines") > phone_quality("8003232323", rows, "Delta Air Lines")


def test_other_company_contact_is_excluded():
    rows = [ev("[visible_text] (800) 451-5368 :: …warranty details. Contact Kent International Phone: (800) 451-5368 "
               "Hours: Monday–Friday")]
    assert phone_quality("8004515368", rows, "Walmart") == THIRD_PARTY


def test_contact_us_is_not_third_party():
    rows = [ev("[visible_text] 1-800-591-3869 :: …Contact Us Call us for relay service, please dial 711 1-800-591-3869")]
    assert phone_quality("8005913869", rows, "Target") > 0


def test_unrelated_evidence_ignored():
    rows = [ev("[visible_text] 1-888-237-8289 :: …Call 1-888-237-8289")]
    assert phone_quality("8004515368", rows, "Best Buy") == 0
