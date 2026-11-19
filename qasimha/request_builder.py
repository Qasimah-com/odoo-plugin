"""Store basket to CreateSessionRequest, keeping both basket identities exact to the halala.

    item.totalAmount == quantity * unitPrice - item.discountAmount
    totalAmount      == sum(item.totalAmount) + taxAmount + shippingAmount - discountAmount

Lines carry tax-exclusive totals after any line discount. The unit price is the line total divided
by the quantity rounded up to the halala; the rounding residual goes into the item's discount.
Negative lines (discount products) and the order-level discount form ``discountAmount``. The tax
is derived from what the shopper pays so the second identity always reconciles.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional

from . import money
from .errors import ValidationError

MAX_REFERENCE = 255
INSTALMENTS = 4
_DIGITS = re.compile(r"\D+")


@dataclass
class Line:
    reference_id: str
    name: str
    quantity: int
    subtotal: object
    tax: object = 0
    sku: Optional[str] = None
    digital: bool = False
    image_url: Optional[str] = None


@dataclass
class Person:
    first_name: str
    last_name: str
    phone: str
    email: Optional[str] = None


@dataclass
class Address:
    first_name: str
    last_name: str
    line1: str
    city: str
    line2: Optional[str] = None
    region: Optional[str] = None
    postal_code: Optional[str] = None
    country_code: str = "SA"
    phone: Optional[str] = None


@dataclass
class Basket:
    reference: str
    total: object
    lines: List[Line]
    consumer: Person
    shipping: object = 0
    discount: object = 0
    currency: str = "SAR"
    country: str = "SA"
    description: Optional[str] = None
    shipping_address: Optional[Address] = None
    billing_address: Optional[Address] = None
    is_existing_customer: Optional[bool] = None
    total_order_count: Optional[int] = None
    extra_risk: dict = field(default_factory=dict)


def text(value, length):
    result = str(value).strip() if value is not None else ""
    return result[:length]


def optional(value, length):
    result = text(value, length)
    return result or None


def split_name(full_name):
    parts = text(full_name, 200).split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], " ".join(parts[1:])


def normalise_phone(phone):
    digits = _DIGITS.sub("", phone or "")
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 10 and digits.startswith("05"):
        return "+966" + digits[1:]
    if len(digits) == 9 and digits.startswith("5"):
        return "+966" + digits
    return "+" + digits


def _person(consumer):
    first = text(consumer.first_name, 100)
    last = text(consumer.last_name, 100)
    phone = normalise_phone(consumer.phone)
    if not first:
        raise ValidationError.for_field("Consumer.FirstName", "the customer has no name")
    if not last:
        raise ValidationError.for_field("Consumer.LastName", "the customer has no name")
    if not phone:
        raise ValidationError.for_field("Consumer.PhoneNumber", "the customer has no phone number")
    email = optional(consumer.email, 255)
    return {
        "firstName": first,
        "lastName": last,
        "phoneNumber": phone,
        "email": email,
        "nationalId": None,
    }


def _address(address, label):
    if address is None:
        return None
    line1 = text(address.line1, 255)
    city = text(address.city, 100)
    if not line1:
        raise ValidationError.for_field("%s.Line1" % label, "the address has no street")
    if not city:
        raise ValidationError.for_field("%s.City" % label, "the address has no city")
    phone = normalise_phone(address.phone) if address.phone else None
    return {
        "firstName": text(address.first_name, 100),
        "lastName": text(address.last_name, 100),
        "line1": line1,
        "line2": optional(address.line2, 255),
        "city": city,
        "region": optional(address.region, 100),
        "postalCode": optional(address.postal_code, 20),
        "countryCode": text(address.country_code, 2).upper() or "SA",
        "phoneNumber": optional(phone, 20),
    }


def build_session_request(basket, return_urls, *, instalments=INSTALMENTS):
    reference = text(basket.reference, MAX_REFERENCE)
    if not reference:
        raise ValidationError.for_field("OrderReferenceId", "a reference is required")

    items = []
    items_sum = 0
    discount = money.halalas(basket.discount)
    if discount < 0:
        raise ValidationError.for_field("DiscountAmount", "the discount cannot be negative")
    digital = True
    for index, line in enumerate(basket.lines):
        subtotal = money.halalas(line.subtotal)
        if subtotal < 0:
            discount += -subtotal
            continue
        quantity = int(line.quantity) if int(line.quantity) >= 1 else 1
        if subtotal == 0 and int(line.quantity) < 1:
            continue
        unit = -(-subtotal // quantity)
        digital = digital and bool(line.digital)
        items.append({
            "referenceId": text(line.reference_id, 255) or "line-%d" % (index + 1),
            "name": text(line.name, 500) or "Item",
            "type": "digital" if line.digital else "physical",
            "sku": optional(line.sku, 255),
            "quantity": quantity,
            "unitPrice": money.amount(unit),
            "totalAmount": money.amount(subtotal),
            "taxAmount": money.amount(max(0, money.halalas(line.tax))),
            "discountAmount": money.amount(unit * quantity - subtotal),
            "imageUrl": optional(line.image_url, 2048),
        })
        items_sum += subtotal
    if not items:
        raise ValidationError.for_field("Items", "the order has no purchasable lines")

    shipping = money.halalas(basket.shipping)
    if shipping < 0:
        raise ValidationError.for_field("ShippingAmount", "the shipping amount cannot be negative")
    total = money.halalas(basket.total)
    if total <= 0:
        raise ValidationError.for_field("TotalAmount", "the order total must be positive")
    tax = total - items_sum - shipping + discount
    if tax < 0:
        raise ValidationError.for_field(
            "TaxAmount",
            "the order totals do not reconcile (total %s, items %s, shipping %s, discount %s)"
            % (money.format_halalas(total), money.format_halalas(items_sum), money.format_halalas(shipping), money.format_halalas(discount)),
        )

    shipping_address = _address(basket.shipping_address or basket.billing_address, "ShippingAddress")
    if shipping_address is None:
        raise ValidationError.for_field("ShippingAddress", "a shipping or billing address is required")
    billing_address = _address(basket.billing_address, "BillingAddress")

    risk = {"orderIsDigital": digital}
    if basket.is_existing_customer is not None:
        risk["isExistingCustomer"] = bool(basket.is_existing_customer)
    if basket.total_order_count is not None:
        risk["totalOrderCount"] = int(basket.total_order_count)
    risk.update(basket.extra_risk or {})

    request = {
        "orderReferenceId": reference,
        "totalAmount": money.amount(total),
        "taxAmount": money.amount(tax),
        "shippingAmount": money.amount(shipping),
        "discountAmount": money.amount(discount),
        "currencyCode": text(basket.currency, 3).upper() or "SAR",
        "countryCode": text(basket.country, 2).upper() or "SA",
        "description": optional(basket.description, 1000),
        "paymentType": "pay_by_instalments",
        "instalments": int(instalments),
        "items": items,
        "consumer": _person(basket.consumer),
        "shippingAddress": shipping_address,
        "billingAddress": billing_address,
        "riskAssessment": risk,
        "merchantUrl": {
            "success": return_urls["success"],
            "failure": return_urls["failure"],
            "cancel": return_urls["cancel"],
        },
    }
    if request["currencyCode"] != "SAR":
        raise ValidationError.for_field("CurrencyCode", "only SAR is accepted")
    failures = identity_failures(request)
    if failures:
        raise ValidationError.for_field(failures[0], "basket identity does not hold")
    return request


def identity_failures(request):
    """Names of the fields whose basket identity does not hold, empty when both do."""
    failures = []
    items_sum = 0
    for index, item in enumerate(request.get("items") or []):
        expected = int(item["quantity"]) * money.halalas(item["unitPrice"]) - money.halalas(item["discountAmount"])
        if expected != money.halalas(item["totalAmount"]):
            failures.append("Items[%d].TotalAmount" % index)
        items_sum += money.halalas(item["totalAmount"])
    expected_total = (
        items_sum + money.halalas(request["taxAmount"]) + money.halalas(request["shippingAmount"]) - money.halalas(request["discountAmount"])
    )
    if expected_total != money.halalas(request["totalAmount"]):
        failures.append("TotalAmount")
    return failures
