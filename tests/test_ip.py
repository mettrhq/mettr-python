import pytest

from mettr import forwarded_for, visitor_ip


def test_cf_connecting_ip_counts_only_from_cloudflare() -> None:
    assert visitor_ip("104.16.0.1", "198.51.100.9") == "198.51.100.9"
    assert visitor_ip("2a06:98c0::1", " 2001:db8::9 ") == "2001:db8::9"
    assert visitor_ip("203.0.113.7", "198.51.100.9") == "203.0.113.7"


@pytest.mark.parametrize(
    ("relay", "connecting", "expected"),
    [
        ("104.16.0.1", None, "104.16.0.1"),
        ("104.16.0.1", "evil", "104.16.0.1"),
        (None, "198.51.100.9", None),
        ("", None, None),
        ("not-an-address", None, "not-an-address"),
        ("::ffff:127.0.0.1", None, "127.0.0.1"),
        ("::ffff:104.16.0.1", "::ffff:198.51.100.9", "198.51.100.9"),
        ("fe80::1%en0", None, "fe80::1"),
    ],
)
def test_the_relay_otherwise(relay: str | None, connecting: str | None, expected: str | None) -> None:
    assert visitor_ip(relay, connecting) == expected


def test_x_forwarded_for_gives_its_first_address() -> None:
    assert forwarded_for("198.51.100.9, 10.0.0.1") == "198.51.100.9"
    assert forwarded_for("unknown") is None
    assert forwarded_for("") is None
    assert forwarded_for(None) is None
