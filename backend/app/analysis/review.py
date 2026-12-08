"""Research review of the 10-brand Phase 1 data (score v2).

Every entry below was decided by reading the stored evidence snippet, source URL or saved
screenshot for that brand. Nothing is added that the evidence does not show; where the evidence
is insufficient the value is `not_verified`. The quoted text is the stored evidence.

Numbers not listed here are classified automatically by `classify_phone()` from the wording next
to the number.
"""
from __future__ import annotations

import re

GENERAL, DEPARTMENT, SALES, LEGAL, NOT_VERIFIED = (
    "general_support", "department_support", "sales", "legal_corporate", "not_verified")
PHONE_CLASSES = (GENERAL, DEPARTMENT, SALES, LEGAL, NOT_VERIFIED)
SUPPORT_CLASSES = (GENERAL, DEPARTMENT)

# brand -> {10-digit number: (classification, department/label, evidence)}
PHONE_REVIEW: dict[str, dict[str, tuple[str, str | None, str]]] = {
    "Amazon": {
        "2062664064": (LEGAL, "Copyright Agent, Amazon.com Legal Department",
                       "'Copyright Agent Amazon.com Legal Department ... phone: (206) 266-4064' (Conditions of Use)"),
    },
    "Bank of America": {
        "8444018500": (DEPARTMENT, "ATM problems and ATM claims",
                       "'To report a problem with an ATM 844.401.8500 option 1' (contact-us/atms)"),
        "3157244022": (DEPARTMENT, "ATM line, international collect", "contact-us/atms"),
        "8888271812": (DEPARTMENT, "CDs and IRAs", "'Call us 888.827.1812 For CDs' (contact-us/cds-iras)"),
        "8448926002": (SALES, "Auto loans, new customers", "'New customers 844.892.6002' (contact-us/auto-loans)"),
        "8002156195": (DEPARTMENT, "Auto loans, existing customers", "'Existing customers 800.215.6195'"),
        "8007329194": (DEPARTMENT, "Credit card customer service",
                       "'Credit card customer service (including lost or stolen card) 800.732.9194 24/7'"),
        "3027385719": (DEPARTMENT, "Credit card customer service, international", "contact-us/credit-card"),
        "8002769939": (DEPARTMENT, "Credit card activation", "'Credit card activation 800.276.9939'"),
        "8662660212": (DEPARTMENT, "Credit card billing inquiries", "'Credit card billing inquiries 866.266.0212'"),
        "8004348313": (DEPARTMENT, "Credit card rewards redemption", "'To redeem your rewards points by phone'"),
        "9999999999": (NOT_VERIFIED, "Form placeholder, not a phone number", "'In 999-999-9999 Format' (homepage form)"),
    },
    "AT&T": {
        "8002882020": (DEPARTMENT, "Home phone repair and home-phone tech support",
                       "'Have an issue with your home phone? Call us at 800.288.2020 to create a repair ticket'"
                       " (support/home-phone)"),
        "8557292527": (SALES, "Sales / ordering", "'ORDER NOW 855-729-2527 Switch to AT&T' (homepage)"),
        "8009019878": (DEPARTMENT, "AT&T Prepaid account support",
                       "'Account support ... 800.901.9878 from any phone' (support/prepaid)"),
        "4089621025": (DEPARTMENT, "Prepaid support for travel abroad", "'Support for travel abroad +1.408.962.1025'"),
        "8662416567": (DEPARTMENT, "Disability resources (TTY)", "'Disability resources TTY: 866.241.6567'"),
        "8662416568": (DEPARTMENT, "Disability resources (voice)", "'Voice: 866.241.6568'"),
    },
    "Best Buy": {
        "8882378289": (GENERAL, "Customer support",
                       "'Still have questions? Chat Chat now Call 1-888-237-8289' (contact-us, support)"),
        "8002378289": (SALES, "Phone orders", "'Placing an order by phone Call 1-800-237-8289 to place your order'"),
    },
    "Delta Air Lines": {
        "8002211212": (GENERAL, "Reservations / general sales and service",
                       "'To speak with a representative about a new or existing reservation, call 800-221-1212';"
                       " also JSON-LD on the homepage"),
    },
    "State Farm": {
        "8007828332": (GENERAL, "Customer care (800-STATEFARM)",
                       "'For quick answers to important questions, call 800-782-8332' (customer-care/moving-checklist);"
                       " '800-STATEFARM' link and JSON-LD on the homepage"),
        "8443730003": (GENERAL, "Customer care", "'We're easy to reach: 844-373-0003' (customer-care/welcome)"),
        "8007325246": (DEPARTMENT, "Claims (800-SF-CLAIM)", "'For claims: 800-SF-CLAIM ( 800-732-5246 )'"),
        "8776275757": (DEPARTMENT, "Emergency road service", "'For emergency road service 24 hours a day: 877-627-5757'"),
        "8442421899": (SALES, "Quotes", "'Or call 844-242-1899 for a quote'"),
        "3097662311": (NOT_VERIFIED, None, "JSON-LD telephone on homepage with no visible label"),
    },
    "Target": {
        "8005913869": (GENERAL, "Target.com guest support",
                       "'Call us for relay service, please dial 711 1-800-591-3869' on help/contact-us pages"),
        "8663892727": (DEPARTMENT, "MinuteClinic (operated by CVS)", "'Minute Clinic: 1-866-389-2727'"),
        "8007467287": (DEPARTMENT, "CVS Pharmacy at Target (1-800-SHOPCVS)", "'CVS Pharmacy: 1-800-SHOPCVS'"),
        "6123046073": (DEPARTMENT, "Guest Relations (security concerns page)", "'Guest Relations: 1-612-304-6073'"),
        "8005442943": (DEPARTMENT, "Target GiftCard", "'Target GiftCard: 1-800-544-2943'"),
        "8004246888": (DEPARTMENT, "Target Circle Credit Card", "'Target Circle Credit Card: 1-800-424-6888'"),
        "8887297331": (DEPARTMENT, "Target Circle Debit Card", "'Target Circle Debit Card: 1-888-729-7331'"),
        "6128159922": (DEPARTMENT, "Target Circle Mastercard", "'Target Circle Mastercard: 1-612-815-9922'"),
        "8338404332": (DEPARTMENT, "Target Circle Reloadable Card", "'Target Circle Reloadable Card: 1-833-840-4332'"),
    },
    "Verizon": {
        "8008374966": (GENERAL, "Customer service (1-800-VERIZON)",
                       "'Call Us: 1-800-VERIZON' (homepage); 'For more assistance, contact: From the US: 800 VERIZON'"
                       " (contact page); JSON-LD on support pages"),
        "8338374966": (NOT_VERIFIED, "1-833-VERIZON (header link, purpose not stated)",
                       "'Personal Business 1-833-VERIZON Contact us' (site header, no description)"),
        "9085594899": (GENERAL, "Customer service from outside the US", "'Outside the US: +1-908-559-4899'"),
        "8005698799": (DEPARTMENT, "Verizon Business support", "'Verizon Business Support ... 800-569-8799'"),
    },
}

# Chat records that were not chat attempts. Keyed by (brand, page_url, method, status).
CHAT_EXCLUSIONS: dict[tuple[str, str, str, str], str] = {
    ("AT&T", "https://www.att.com/support", "playwright", "opened"):
        "Site-search dropdown, not a chat: the panel showed 'Search site', 'Close search' and 'Submit search' "
        "with search suggestions. Not counted as a chat attempt.",
}

# AI assistants identified from the evidence.
AI_REVIEW: dict[str, dict] = {
    "Best Buy": {"status": "observed_in_chat", "name": "BlueAI", "discloses": True,
                 "evidence": "Opened chat widget headed 'Ask BlueAI' (contact-us, JS Scenario). The assistant's"
                             " name states that it is AI; no human option on the first screen."},
    "AT&T": {"status": "observed_in_chat", "name": "Andi", "discloses": True,
             "evidence": "'I'm Andi, your AI assistant' in the opened widget (support/wireless)."},
    "Delta Air Lines": {"status": "observed_in_chat", "name": "Delta AI travel assistant", "discloses": True,
                        "evidence": "'I'm your AI travel assistant ... This chat is powered by AI' (support-seats)."},
    "Walmart": {"status": "mentioned_on_page", "name": "Sparky", "discloses": None,
                "evidence": "'Sparky is an AI-powered assistant that helps you find your favorite items' (help"
                            " article). A shopping assistant described on a page, not observed in a support chat."},
    "Bank of America": {"status": "mentioned_on_page", "name": "Erica", "discloses": None,
                        "evidence": "'Erica® virtual assistant' listed under help topics. Not observed in a chat."},
    "Amazon": {"status": "not_verified", "name": None, "discloses": None, "drop_page_ai_text": True,
               "evidence": "The v1 'AI' match was Conditions of Use text about AI-generated content, not an"
                           " assistant. No AI assistant was observed."},
}

# Human-option page statements that are not customer-support routes.
HUMAN_EXCLUSIONS: dict[str, list[tuple[str, str]]] = {
    "Verizon": [("https://www.verizon.com/business/contact",
                 "'Contact Verizon Business Sales - Connect with an expert' is a sales enquiry, not a"
                 " customer-support route to a human.")],
}

BRAND_NOTES: dict[str, list[str]] = {
    "Target": ["Chat (Salesforce) opened via JS Scenario. Its first screen offered 'Continue to chat' or"
               " 'Sign in'; no human option was visible there. The crawler does not type messages, so later"
               " screens were not inspected. This does not show that human support is unavailable.",
               "The local browser was shown a 'Press & hold' bot-verification challenge. It was recorded and"
               " not bypassed."],
    "Best Buy": ["Chat opened via JS Scenario showed the 'Ask BlueAI' AI assistant. No human option was on its"
                 " first screen; later screens were not inspected (no typing). This does not show that human"
                 " support is unavailable."],
    "AT&T": ["One 'opened' record on /support was the site-search dropdown and is excluded; the real chat is"
             " the Andi AI assistant on /support/wireless.",
             "Recorded phone is a home-phone repair / tech-support line (department-specific). No general"
             " customer-service number was found on the crawled pages."],
    "Bank of America": ["All crawled phone numbers are department lines (ATM, credit card, CDs/IRAs, auto loans)."
                        " The recorded number is the ATM-problem line, not a general customer-service number."],
    "Amazon": ["The only phone found (206-266-4064) is the Copyright Agent's number in the legal notice. It is"
               " kept as evidence but not counted as customer-support access.",
               "The Customer Service hub says 'sign in to' get help; signed-in contact options were not viewed."],
    "Walmart": ["Chat inspection was stopped by a 'Robot or human' CAPTCHA. It was recorded and not bypassed,"
                " so chat, AI and human-option results are not verified.",
                "Phone numbers on the crawled help pages belong to bike manufacturers and are excluded."],
    "Netflix": ["www.netflix.com pages are disallowed by robots.txt and were not fetched. Only help.netflix.com"
                " pages were inspected, so click counts from the homepage are unknown.",
                "Help pages show 'Sign in' / 'Get help signing in'; signed-in support options were not viewed."],
    "Verizon": ["LivePerson chat code was detected, but no visible chat launcher was found without signing in.",
                "The v1 'human option' was a Business Sales enquiry ('Connect with an expert') and is excluded."],
}

# Sign-in prompts seen in page text (evidence-based); CAPTCHA and robots are derived from the data.
SIGN_IN_NOTES: dict[str, str] = {
    "Amazon": "Customer Service hub: 'We can help you take care of most things here, sign in to ...'",
    "Netflix": "Help Center shows 'Sign in' / 'Get help signing in'; account-specific contact options need sign-in",
    "Target": "Chat first screen: 'Sign in to your Target account to receive the best support' (optional)",
    "AT&T": "Andi chat: 'Sign in for personalized support with your account' (optional)",
}

_LEGAL = re.compile(r"copyright|legal department|agent for notice|registered agent|subpoena|headquarters|"
                    r"corporate office|investor", re.I)
_SALES = re.compile(r"order now|to order|place (?:an|your) order|sales|switch to|buy now|shop now|"
                    r"new customers?|for a quote|get a quote", re.I)
_DEPT = re.compile(r"skymiles|members?\b|pharmacy|clinic|hearing|tty|relay|international|security|warranty|"
                   r"vacations?|business|lost|fraud|claims?|refund|baggage|gift ?card|credit card|debit card|"
                   r"repair|atm|prepaid|rental|hotel|charter|accessib|road service", re.I)
_GENERAL = re.compile(r"customer (?:service|care|support)|speak (?:with|to) (?:a|an|our) (?:representative|agent)|"
                      r"call us|contact us|still have questions|we're easy to reach", re.I)


def classify_phone(brand: str, digits10: str, contexts: list[str]) -> tuple[str, str | None, str]:
    """Return (classification, department label, basis) for one number."""
    reviewed = PHONE_REVIEW.get(brand, {}).get(digits10)
    if reviewed:
        return reviewed
    text = " ".join(contexts)
    if not text:
        return NOT_VERIFIED, None, "no surrounding text in evidence"
    if _LEGAL.search(text):
        return LEGAL, None, "legal/corporate wording next to number"
    if _SALES.search(text):
        return SALES, None, "sales/ordering wording next to number"
    if _DEPT.search(text):
        return DEPARTMENT, None, "department wording next to number"
    if _GENERAL.search(text):
        return GENERAL, None, "customer-support wording next to number"
    return NOT_VERIFIED, None, "purpose not stated next to number"
