"""crm/find_emails.py: which address is picked from a page, which sites are skipped, and what counts as 'checked'."""
import requests

import find_emails as fe


def test_percent_encoded_mailto_and_text_are_cleaned():
    html = '<a href="mailto:%20Hello@Foo.com?subject=Hello">mail us</a> or %20bob@foo.com'
    assert fe.extract_email(html, "foo.com") == "hello@foo.com"
    assert fe.extract_email("<p>%20bob@foo.com</p>", "foo.com") == "bob@foo.com"   # not '20bob@foo.com'


def test_mailto_with_several_addresses_gives_a_real_one():
    assert fe.extract_email('<a href="mailto:a@foo.com,b@foo.com">x</a>', "foo.com") == "a@foo.com"


def test_image_names_trackers_noreply_and_platforms_are_ignored():
    html = ("<img src='logo@2x.png'> logo@2x.png sprite@3x.webp icon@1x.ico abcdef0123456789abcd@sentry.io "
            "u@o99.ingest.sentry.io noreply@foo.com no-reply@foo.com help@toasttab.com real@foo.com")
    assert fe.extract_email(html, "foo.com") == "real@foo.com"
    assert fe.extract_email("<p>logo@2x.png noreply@foo.com</p>", "foo.com") is None


def test_own_domain_beats_gmail_beats_a_web_designers_address():
    html = "<p>designer@webagency.com jane@gmail.com hello@foo.com</p>"
    assert fe.extract_email(html, "foo.com") == "hello@foo.com"
    assert fe.extract_email("<p>designer@webagency.com jane@gmail.com</p>", "foo.com") == "jane@gmail.com"
    assert fe.extract_email("<p>hello@order.foo.com</p> <p>x@gmail.com</p>", {"foo.com"}) == "hello@order.foo.com"
    assert fe.extract_email("<p>hello@foo.com</p>", {"www2.other.com", "foo.com"}) == "hello@foo.com"   # redirected site


def test_obfuscated_and_cloudflare_protected_addresses():
    assert fe.extract_email("<p>hello [at] bar [dot] com</p>", "bar.com") == "hello@bar.com"
    key = 0x2A
    hex_email = "%02x" % key + "".join("%02x" % (ord(c) ^ key) for c in "cf@foo.com")
    html = f'<a class="__cf_email__" data-cfemail="{hex_email}">[email protected]</a>'
    assert fe.extract_email(html, "foo.com") == "cf@foo.com"


def test_site_filters():
    assert fe.real_site("hellotokyolasvegas.com")                      # a bare domain (no http://) is still a website
    assert fe.real_site("http://www.foo.com:8080/menu")
    assert not fe.real_site("http://m.facebook.com/x") and not fe.real_site("https://order.toasttab.com/online/x")
    assert not fe.real_site("http://www.facebook.com/sansalvadorlv2") and not fe.real_site("")
    assert fe.host_of("http://User@WWW.Foo.com:81/a") == "foo.com"


class _Resp:
    def __init__(self, status=200, body="", url="http://foo.com/", ctype="text/html"):
        self.status_code, self.url, self.headers, self.encoding = status, url, {"Content-Type": ctype}, "utf-8"
        self._body = body.encode()

    ok = property(lambda self: self.status_code < 400)

    def iter_content(self, n):
        yield self._body

    def close(self):
        pass


class _Session:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, **kw):
        self.calls.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception):
            raise page
        return page if page is not None else _Resp(404, "", url)


def test_contact_page_is_tried_when_the_homepage_has_no_email():
    s = _Session({"http://foo.com": _Resp(body="<p>hi</p>"), "http://foo.com/contact": _Resp(body="<p>hello@foo.com</p>", url="http://foo.com/contact")})
    assert fe.find_email(s, "foo.com") == ("hello@foo.com", True)


def test_a_site_that_is_down_is_not_recorded_as_having_no_email(monkeypatch):
    monkeypatch.setattr(fe.time, "sleep", lambda s: None)
    down = _Session({"http://foo.com": requests.ConnectionError("down"), "https://foo.com": requests.ConnectionError("down")})
    assert fe.find_email(down, "http://foo.com") == (None, False)
    broken = _Session({"http://foo.com": _Resp(503)})
    assert fe.find_email(broken, "http://foo.com") == (None, False)
    assert broken.calls == ["http://foo.com", "http://foo.com"]       # one retry on a server error
    empty = _Session({"http://foo.com": _Resp(body="<p>no email</p>")})
    assert fe.find_email(empty, "http://foo.com") == (None, True)     # reached, truly none: that is worth recording


def test_a_timeout_gets_one_retry(monkeypatch):
    monkeypatch.setattr(fe.time, "sleep", lambda s: None)
    calls = []

    class Flaky(_Session):
        def get(self, url, **kw):
            calls.append(url)
            if len(calls) == 1:
                raise requests.Timeout("slow")
            return _Resp(body="<p>hello@foo.com</p>")

    assert fe.find_email(Flaky({}), "http://foo.com") == ("hello@foo.com", True)


def test_non_html_downloads_are_not_read():
    s = _Session({"http://foo.com": _Resp(body="hello@foo.com", ctype="application/pdf")})
    assert fe.find_email(s, "http://foo.com") == (None, True)


def test_each_thread_gets_its_own_session():
    import threading
    seen = []
    t = threading.Thread(target=lambda: seen.append(fe.thread_session()))
    t.start()
    t.join()
    assert seen[0] is not fe.thread_session() and fe.thread_session() is fe.thread_session()


def test_info_addresses_are_never_collected():
    # Generic info@ inboxes are not answered, so they are skipped, and the page's next address is used instead.
    assert fe.extract_email("<p>info@foo.com</p>", "foo.com") is None
    assert fe.extract_email("<p>Info.LasVegas@foo.com information@foo.com</p>", "foo.com") is None
    assert fe.extract_email("<p>info@foo.com maria@foo.com</p>", "foo.com") == "maria@foo.com"
    assert fe.extract_email("<p>info@foo.com bob@gmail.com</p>", "foo.com") == "bob@gmail.com"
