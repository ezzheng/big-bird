"""Tests of the staff site's key link and cookies (deploy/staff_site.py), without loading the year model."""

from deploy.staff_site import KEY_COOKIE, StaffSite, read_cookies


def site():
    made = StaffSite.__new__(StaffSite)  # skips __init__, which loads the year model
    made.password = "right-key"
    made.moments = {}
    return made


def ask(made, path="/demo", query="", cookie=""):
    answer = {}

    def start(status, headers):
        answer["status"], answer["headers"] = status, headers

    body = b"".join(made({"PATH_INFO": path, "QUERY_STRING": query, "HTTP_COOKIE": cookie}, start))
    return (
        answer["status"],
        dict((name, value) for name, value in answer["headers"] if name != "Set-Cookie"),
        [value for name, value in answer["headers"] if name == "Set-Cookie"],
        body,
    )


def test_the_site_opens_only_from_the_key_link():
    made = site()
    assert ask(made)[0].startswith("403")
    assert ask(made, query="key=wrong")[0].startswith("403")
    status, headers, cookies, _ = ask(made, query="key=right-key")
    assert status.startswith("303") and headers["Location"] == "/demo"
    token = [value.split(";")[0] for value in cookies if value.startswith(KEY_COOKIE + "=")][0]
    assert "right-key" not in token
    assert ask(made, cookie=token)[0].startswith("200")
    assert ask(made, cookie=KEY_COOKIE + "=made-up")[0].startswith("403")


def test_cookies_are_read_by_name():
    assert read_cookies({"HTTP_COOKIE": "bb_visitor=abc; bb_moment=january"}) == {
        "bb_visitor": "abc",
        "bb_moment": "january",
    }
    assert read_cookies({}) == {}
