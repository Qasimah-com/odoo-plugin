from decimal import Decimal

import pytest

from qasimha import Address, Basket, Line, Person, ValidationError, build_session_request
from qasimha.request_builder import identity_failures, normalise_phone, split_name

RETURN_URLS = {
    "success": "https://shop.example/payment/qasimha/return?reference=S1&token=t&outcome=success",
    "failure": "https://shop.example/payment/qasimha/return?reference=S1&token=t&outcome=failure",
    "cancel": "https://shop.example/payment/qasimha/cancel?reference=S1&token=t&outcome=cancel",
}


def person():
    return Person(first_name="Noura", last_name="Al-Shammari", phone="0512349999", email="shopper@example.com")


def address():
    return Address(
        first_name="Noura", last_name="Al-Shammari", line1="King Fahd Rd", city="Riyadh", postal_code="12211", country_code="sa",
        phone="+966 51 234 9999",
    )


def three_line_basket():
    # 3 x 33.34 -> unit rounds up, residual 0.02 goes into the item discount.
    lines = [
        Line("P-1", "Wireless headphones", 3, Decimal("100.00"), tax=Decimal("15.00"), sku="WH-1"),
        Line("P-2", "Cable", 2, Decimal("20.00"), tax=Decimal("3.00"), sku="CB-2"),
        Line("P-3", "Warranty", 1, Decimal("50.00"), tax=Decimal("7.50"), digital=True),
    ]
    # items 170.00 + tax 25.50 + shipping 25.00 + shipping tax 3.75 - discount 10.00 = 214.25
    return Basket(
        reference="S00042",
        total=Decimal("214.25"),
        lines=lines,
        consumer=person(),
        shipping=Decimal("25.00"),
        discount=Decimal("10.00"),
        description="Shop - order S00042",
        shipping_address=address(),
        billing_address=address(),
        is_existing_customer=True,
        total_order_count=3,
    )


def test_three_line_order_with_tax_delivery_and_discount():
    request = build_session_request(three_line_basket(), RETURN_URLS)
    assert identity_failures(request) == []
    assert request["orderReferenceId"] == "S00042"
    assert request["totalAmount"] == 214.25
    assert request["shippingAmount"] == 25.0
    assert request["discountAmount"] == 10.0
    assert request["taxAmount"] == 29.25
    assert request["currencyCode"] == "SAR" and request["countryCode"] == "SA"
    assert request["paymentType"] == "pay_by_instalments" and request["instalments"] == 4
    first = request["items"][0]
    assert first["unitPrice"] == 33.34 and first["quantity"] == 3
    assert first["discountAmount"] == 0.02 and first["totalAmount"] == 100.0
    assert first["taxAmount"] == 15.0 and first["sku"] == "WH-1" and first["type"] == "physical"
    assert request["items"][2]["type"] == "digital"
    assert request["riskAssessment"] == {"orderIsDigital": False, "isExistingCustomer": True, "totalOrderCount": 3}
    assert request["merchantUrl"] == RETURN_URLS
    assert request["consumer"]["phoneNumber"] == "+966512349999"
    assert request["consumer"]["nationalId"] is None
    assert request["shippingAddress"]["countryCode"] == "SA"
    assert request["shippingAddress"]["phoneNumber"] == "+966512349999"


def test_every_item_identity_holds_for_awkward_quantities():
    lines = [Line("P-%d" % qty, "Item", qty, Decimal("10.00")) for qty in (3, 6, 7, 9, 11)]
    basket = Basket(reference="S1", total=Decimal("50.00"), lines=lines, consumer=person(), shipping_address=address())
    request = build_session_request(basket, RETURN_URLS)
    assert identity_failures(request) == []
    assert request["taxAmount"] == 0.0


def test_negative_lines_become_order_discount():
    lines = [
        Line("P-1", "Item", 1, Decimal("100.00"), tax=Decimal("15.00")),
        Line("D-1", "Discount", 1, Decimal("-20.00"), tax=Decimal("-3.00")),
    ]
    basket = Basket(reference="S2", total=Decimal("92.00"), lines=lines, consumer=person(), shipping_address=address())
    request = build_session_request(basket, RETURN_URLS)
    assert len(request["items"]) == 1
    assert request["discountAmount"] == 20.0
    assert request["taxAmount"] == 12.0
    assert identity_failures(request) == []


def test_totals_that_do_not_reconcile_are_refused_before_sending():
    basket = three_line_basket()
    basket.total = Decimal("150.00")
    with pytest.raises(ValidationError) as caught:
        build_session_request(basket, RETURN_URLS)
    assert caught.value.field_names() == ["TaxAmount"]


def test_missing_consumer_phone_is_named():
    basket = three_line_basket()
    basket.consumer = Person(first_name="Noura", last_name="Al-Shammari", phone="")
    with pytest.raises(ValidationError) as caught:
        build_session_request(basket, RETURN_URLS)
    assert caught.value.field_names() == ["Consumer.PhoneNumber"]


def test_single_word_customer_name_fills_both_names():
    basket = three_line_basket()
    first, last = split_name("Noura")
    basket.consumer = Person(first_name=first, last_name=last, phone="0512349999")
    request = build_session_request(basket, RETURN_URLS)
    assert request["consumer"] == {"firstName": "Noura", "lastName": "Noura", "phoneNumber": "+966512349999", "email": None, "nationalId": None}
    assert split_name("Noura Al Shammari") == ("Noura", "Al Shammari")
    assert split_name("  ") == ("", "")


def test_shipping_address_falls_back_to_billing_and_is_required():
    basket = three_line_basket()
    basket.shipping_address = None
    request = build_session_request(basket, RETURN_URLS)
    assert request["shippingAddress"]["city"] == "Riyadh"
    basket.billing_address = None
    with pytest.raises(ValidationError) as caught:
        build_session_request(basket, RETURN_URLS)
    assert caught.value.field_names() == ["ShippingAddress"]


def test_only_sar_and_purchasable_lines():
    basket = three_line_basket()
    basket.currency = "USD"
    with pytest.raises(ValidationError) as caught:
        build_session_request(basket, RETURN_URLS)
    assert caught.value.field_names() == ["CurrencyCode"]
    basket = three_line_basket()
    basket.lines = []
    with pytest.raises(ValidationError) as caught:
        build_session_request(basket, RETURN_URLS)
    assert caught.value.field_names() == ["Items"]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("0512349999", "+966512349999"),
        ("512349999", "+966512349999"),
        ("+966 51 234 9999", "+966512349999"),
        ("00966512349999", "+966512349999"),
        ("0032 12 34 56 78", "+3212345678"),
        ("", ""),
        (None, ""),
    ],
)
def test_phone_normalisation(raw, expected):
    assert normalise_phone(raw) == expected


def test_identity_checker_names_the_failing_line():
    request = build_session_request(three_line_basket(), RETURN_URLS)
    request["items"][1]["totalAmount"] = 21.0
    assert identity_failures(request) == ["Items[1].TotalAmount", "TotalAmount"]
