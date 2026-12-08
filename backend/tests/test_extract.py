from app.scraping.extract import (
    canonical_phone, chat_launchers, detect_vendors, discover_links, extract_emails, extract_phones,
    find_ai_disclosures, find_human_options, normalize_url,
)


def test_normalize_url_strips_tracking_and_fragment():
    assert normalize_url("HTTPS://WWW.X.com/Help/?utm_source=a&b=2#top") == "https://www.x.com/Help?b=2"
    assert normalize_url("https://x.com/") == "https://x.com/"


def test_discover_links_ranks_support_and_excludes_auth():
    html = """<a href="/contact-us">Contact Us</a><a href="/help">Help</a><a href="/account/signin">Sign in for help</a>
    <a href="https://other.com/help">Help elsewhere</a><a href="/deals">Deals</a>
    <a href="https://help.x.com/en">Help Center</a><a href="/careers">Careers support</a>"""
    c = discover_links(html, "https://www.x.com/", "x.com")
    urls = [l.url for l in c]
    assert urls[0] == "https://www.x.com/contact-us"
    assert "https://help.x.com/en" in urls and "https://www.x.com/help" in urls
    assert not any("signin" in u or "other.com" in u or "deals" in u or "careers" in u for u in urls)


def test_phone_extraction_formats_and_validation():
    html = """<p>Call customer service at 1-800-925-6278 or (877) 555-0123.</p>
    <p>Order #123-456-7890123 and zip 12345</p><p>Fax: 212-555-0199</p>
    <a href="tel:+18004337300">Call us</a><p>Call 1-800-WALMART anytime</p>"""
    hits = extract_phones(html)
    nums = {h.number for h in hits}
    assert {"1-800-925-6278", "1-877-555-0123", "1-800-433-7300"} <= nums
    assert not any("456-789" in n for n in nums)
    fax = [h for h in hits if h.number == "1-212-555-0199"][0]
    assert fax.excluded_context
    assert any(h.source == "tel_link" for h in hits)
    assert canonical_phone("123-456-7890") is None  # invalid area code


def test_emails_only_brand_domain():
    html = '<a href="mailto:help@x.com">mail</a> write to Press@Other.com or icon@2x.png'
    assert extract_emails(html, "x.com") == ["help@x.com"]


def test_vendor_detection():
    v = detect_vendors('<script src="https://lpcdn.lpsnmedia.net/le_unified_window/x.js"></script>'
                       '<script>window.embedded_svc = {}</script> regain composure')
    assert set(v) == {"LivePerson", "Salesforce"}  # "regain" must not match eGain


def test_chat_launchers():
    html = '<button aria-label="Open chat">x</button><a href="/chatham">Chatham store</a><button>Chat with us</button>'
    labels = [l["label"] for l in chat_launchers(html)]
    assert any("Open chat" in l for l in labels) and any("Chat with us" in l for l in labels)
    assert not any("Chatham" in l for l in labels)


def test_human_and_ai_wording():
    t = "Our virtual assistant can help. Need more? Chat with a live agent or speak to a representative."
    assert [h.text.lower() for h in find_human_options(t)][:1] == ["chat with a live agent"]
    assert len(find_human_options(t)) == 2
    assert find_ai_disclosures(t)[0].text.lower() == "virtual assistant"
    assert find_human_options("Talk to us about deals") == []
