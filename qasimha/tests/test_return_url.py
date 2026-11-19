import pytest

from qasimha import ConfigurationError, build_return_urls, new_token, parse_return_params
from qasimha.return_url import CANCEL_PATH, RETURN_PATH, check_base_url, is_token


def test_token_shape():
    token = new_token()
    assert is_token(token)
    assert new_token() != token
    assert not is_token("short")
    assert not is_token("has space " * 3)


def test_build_urls_carry_only_our_parameters():
    urls = build_return_urls("https://shop.example/", "S00042-1", "A" * 43)
    assert urls["success"] == "https://shop.example%s?reference=S00042-1&token=%s&outcome=success" % (RETURN_PATH, "A" * 43)
    assert urls["failure"].endswith("&outcome=failure")
    assert urls["cancel"].startswith("https://shop.example%s?" % CANCEL_PATH)
    assert urls["cancel"].endswith("&outcome=cancel")
    assert all(len(url) <= 1024 for url in urls.values())


def test_build_urls_encodes_the_reference():
    urls = build_return_urls("https://shop.example", "S/2026 1&2", "B" * 32)
    assert "reference=S%2F2026+1%262" in urls["success"]


def test_http_only_for_local_hosts():
    build_return_urls("http://localhost:8069", "S1", "C" * 32)
    build_return_urls("http://127.0.0.1:8069", "S1", "C" * 32)
    with pytest.raises(ConfigurationError):
        build_return_urls("http://shop.example", "S1", "C" * 32)
    with pytest.raises(ConfigurationError):
        check_base_url("")
    with pytest.raises(ConfigurationError):
        build_return_urls("https://shop.example", "", "C" * 32)
    with pytest.raises(ConfigurationError):
        build_return_urls("https://shop.example", "S1", "bad token")


def test_parse_keeps_hosted_parameters_as_hints_only():
    params = parse_return_params({
        "reference": "S00042",
        "token": "D" * 32,
        "outcome": "success",
        "orderId": "9a2e6c4b-1111-4c2d-8a1f-000000000001",
        "orderReferenceId": "S00042",
        "status": "CONFIRMED",
    })
    assert params.is_well_formed
    assert params.reference == "S00042"
    assert params.outcome == "success"
    assert params.hosted_status == "confirmed"
    assert params.hosted_order_id == "9a2e6c4b-1111-4c2d-8a1f-000000000001"


def test_parse_rejects_malformed_values():
    assert not parse_return_params({}).is_well_formed
    assert not parse_return_params({"reference": "S1", "token": "x", "outcome": "success"}).is_well_formed
    assert not parse_return_params({"reference": "S1", "token": "E" * 32, "outcome": "paid"}).is_well_formed
    assert not parse_return_params({"reference": "S" * 300, "token": "E" * 32, "outcome": "success"}).is_well_formed
    parsed = parse_return_params({"reference": ["S1"], "token": ["E" * 32]}, default_outcome="cancel")
    assert parsed.is_well_formed and parsed.outcome == "cancel"
