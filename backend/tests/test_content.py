from app.scraping.content import ContentQuality, assess_html
from tests.conftest import real_page


def test_real_page_ok():
    a = assess_html(real_page())
    assert a.quality is ContentQuality.OK
    assert a.title == "Help Center"


def test_empty_body():
    assert assess_html("").quality is ContentQuality.EMPTY
    assert assess_html("<html></html>").quality is ContentQuality.EMPTY


def test_spa_shell_needs_js():
    html = ("<html><head><title>App</title>" + "<script src='/a.js'></script>" * 10 +
            "</head><body><div id=\"root\"></div><noscript>You need to enable JavaScript to run this app."
            "</noscript></body></html>")
    assert assess_html(html).quality is ContentQuality.JS_REQUIRED


def test_block_page_detected_even_with_200():
    html = ("<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1>"
            "<p>You don't have permission to access this server. Reference #18.abc</p>"
            + "<p>padding text</p>" * 30 + "</body></html>")
    a = assess_html(html, 200)
    assert a.quality is ContentQuality.BLOCKED


def test_captcha_word_on_rich_page_not_flagged():
    # A legit page that merely references captcha in a script must not be "blocked".
    html = real_page("<script>var recaptchaSiteKey='x';</script>" + "<p>more</p>" * 200)
    html = html.replace("Customer support paragraph", "Customer support paragraph long " * 3)
    assert assess_html(html).quality is ContentQuality.OK


def test_404():
    assert assess_html("<html>nope</html>", 404).quality is ContentQuality.NOT_FOUND


def test_rich_page_with_captcha_in_script_is_ok():
    # Regression: target.com homepage (74 links, ~2.7k chars) was misclassified as blocked.
    body = " ".join(f"Shop deals item {i} weekly ad." for i in range(90))  # ~2.7k chars
    links = "".join(f'<a href="/c/{i}">Cat {i}</a>' for i in range(74))
    html = (f"<html><head><title>Target : Expect More. Pay Less.</title>"
            f"<script>window.cfg={{\"CAPTCHA_ENABLED\":true}}</script></head>"
            f"<body><p>{body}</p>{links}</body></html>")
    a = assess_html(html)
    assert a.quality is ContentQuality.OK, a.reason


def test_captcha_interstitial_small_page_blocked():
    html = ("<html><head><title>Robot or human?</title></head><body>"
            "<div id='px-captcha'></div><p>Activate and hold the button to confirm that you're human.</p>"
            "</body></html>" + " " * 300)
    assert assess_html(html).quality is ContentQuality.BLOCKED
