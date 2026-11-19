# Qasimha payment provider for Odoo 17

New to Qasimha? Start with [Getting started](../../../docs/getting-started.md). [Installation](../../../docs/installation.md)
compares every package, and [Configuration](../../../docs/configuration.md) explains keys and environments.

Accept Qasimha — pay in instalments — on an Odoo 17 store (Community and Enterprise, `website_sale`).
The module adds a redirect payment provider on Odoo's standard payment form, sends the shopper to the
hosted Qasimha checkout, and marks the order paid only after it has read the Qasimha order back from
the merchant API. There is no Qasimha SDK for Python, so the module carries its own small API client
(`qasimha/`, pure Python on `requests`) that implements the merchant API contract.

- Module: `payment_qasimha` · version `17.0.1.0.0` · license LGPL-3 (see [License](#license))
- Depends on `payment` and `website_sale`; Python dependency `requests` (shipped with Odoo)
- Hosts: `https://api.qasimha.com` (production) and `https://api-uat.qasimha.com` (sandbox),
  chosen by the *Qasimha Environment* setting and checked against the key prefix

## Minimum setup

These four steps are all that is **Required** to take a first payment in the sandbox. The level
of every other setting is in the settings table below; the labels (Required, Conditional,
Recommended, Optional) are defined in [Integration requirements](../../../docs/integration-requirements.md).

1. Odoo 17 with `website_sale`, website currency `SAR`, served over HTTPS; the customer's address
   in Saudi Arabia.
2. Create a secret key (`sk_test_…`) with the `orders:write` scope in the sandbox Merchant Portal,
   **Settings → API Keys**.
3. [Install](#install) the module.
4. In **Website → Configuration → Payment Providers → Qasimha**, paste the key into *Qasimha Secret
   Key*, set *State* to *Enabled* (or *Test Mode*) and save. *Qasimha Environment* is already
   *Sandbox*.

Fulfilment is **Required** once you ship, and it is manual here: press **Fulfil on Qasimha** on the
payment transaction.

| You can skip this for a first payment | Required |
|---|---|
| Register the webhook and save the webhook secret | **Recommended**: do it before go-live. Without it, a payment whose shopper closes the browser before returning is never marked *done* |
| The `webhooks:manage` scope on the secret key | **Conditional**: required only if you use the *Register webhook* button |
| Publishable key | **Conditional**: required only if you show the instalment widget |
| Amount limits, badge switches, *Test connection* | **Optional** |

## Install

The module is **not yet on the Odoo Apps store**. Install it from your copy of this repository;
there is nothing to build (no Python packages beyond what Odoo ships).

1. Copy the `payment_qasimha` folder (this folder) into a directory on Odoo's addons path, for
   example `/mnt/extra-addons/payment_qasimha` with the official `odoo:17` Docker image, or a
   directory listed in `addons_path` of your `odoo.conf`. With Docker you can mount it read-only
   instead: `-v /path/to/payment_qasimha:/mnt/extra-addons/payment_qasimha:ro`.
2. Restart Odoo.
3. Enable developer mode, open *Apps → Update Apps List*, search for *Qasimha* (remove the *Apps*
   filter), and install *Payment Provider: Qasimha*.
   From the command line instead: `odoo -d <database> -i payment_qasimha --stop-after-init`.

The provider record is created disabled. Enabling it activates the *Qasimha* payment method.

## Configure

Settings are in **Website → Configuration → Payment Providers → Qasimha** (also
**Invoicing → Configuration → Payment Providers**). The *Credentials* tab holds the keys; the
*Configuration* tab holds the Qasimha options.

| Setting | Required | Default | Notes |
|---|---|---|---|
| State | **Required** | Disabled | Odoo's *Disabled* / *Test Mode* / *Enabled*. Set *Enabled* or *Test Mode*. It does **not** choose the Qasimha environment; *Qasimha Environment* does. |
| Qasimha Secret Key | **Required** | Empty | `sk_test_…` or `sk_live_…`, scope `orders:write`. The form refuses to save without it unless the provider is disabled. Readable by *Settings* administrators only (`base.group_system`), never sent to the browser, never logged (shown masked as `sk_live_…AbCd` in notifications). |
| Qasimha Environment | **Required** (default *Sandbox*) | Sandbox | *Sandbox* or *Production*. Decides the API host; a key whose prefix disagrees is refused on save. Change it only to go live. |
| Qasimha Webhook Secret | **Recommended** | Empty | `whsec_…` signing secret. Filled in by *Register webhook*, or pasted from the Merchant Portal. Empty: payments still work; webhook deliveries are answered `401`. |
| Qasimha Publishable Key | **Conditional**: required when you show the instalment badge | Empty | `pk_test_…` or `pk_live_…`. Used only by the on-site instalment widget. Must belong to the same environment as the secret key. |
| Webhook URL | Read-only, nothing to enter | `https://<your-site>/payment/qasimha/webhook` | Built from the site's base URL. |
| Qasimha Webhook Endpoint | Read-only, nothing to enter | Empty | Id of the endpoint *Register webhook* created. |
| *Test connection* (button) | **Optional** | — | Calls the API with the saved key and shows the order counts. |
| *Register webhook* (button) | **Optional**: one of the two ways to set up the webhook | — | Creates the webhook endpoint through the API and stores the secret once. Hidden once an endpoint is registered; to change the secret later, rotate it in the Merchant Portal and paste the new one. Needs a secret key with the `webhooks:manage` scope. |
| Qasimha Minimum Amount / Qasimha Maximum Amount | **Optional** | `0` (no limit) | Hide the provider (and the badge) outside the range. `0` means no limit. Odoo's own *Maximum Amount* also applies. |
| Instalment badge on product pages / on the cart | **Optional** | On | Toggles the `<qasimha-widget type="summary">` placements. Needs the publishable key. |

The website currency must be `SAR`: the provider only supports SAR and hides itself for any other
currency. The provider and the payment method are restricted to customers in Saudi Arabia.

### Environments and keys

| Keys | Environment | API host |
|---|---|---|
| `sk_test_…` / `pk_test_…` | Sandbox (no real money) | `https://api-uat.qasimha.com` |
| `sk_live_…` / `pk_live_…` | Production | `https://api.qasimha.com` |

Get the keys in the Qasimha Merchant Portal for that environment: **Settings → API Keys** (create
a *secret* key with the `orders:write` scope, and a *publishable* key if you show the badge; a new
key is shown once). To use *Register webhook*, give
the secret key the *Manage webhooks* (`webhooks:manage`) scope. See
[Configuration](../../../docs/configuration.md) for the portal of each environment.

### Webhook

**Recommended.** Payments work without it; it confirms a payment when the shopper closes the browser
before returning.

Press *Register webhook*, or register the read-only *Webhook URL* yourself in the Merchant Portal,
**Settings → Webhooks**, and paste the signing secret (`whsec_…`, shown once) into *Qasimha
Webhook Secret*. The webhook and return URLs are built from the site's base URL (the website
domain, or the `web.base.url` system parameter); check that it is the public HTTPS address.

### Return URLs

Nothing to configure. For each payment the module sends Qasimha its own return URLs,
`/payment/qasimha/return` (success and failure) and `/payment/qasimha/cancel` on the site's base
URL, with the transaction reference and a one-time token. The site must be on HTTPS; the API
refuses `http` return URLs except on `localhost`.

### Switching to production

Steps are **Required** unless marked.

1. In the production Merchant Portal create an `sk_live_` secret key (and a `pk_live_` publishable
   key if you show the badge).
2. Set *Qasimha Environment* to *Production* and enter the keys.
3. (Recommended) Press *Register webhook*, or register the webhook URL in the production Merchant Portal and
   replace *Qasimha Webhook Secret* with the production `whsec_…` secret.
4. Set *State* to *Enabled*, save, and press *Test connection*.
5. (Recommended) Place one small real order, then fulfil and refund it from the payment transaction.

## How it works

1. **Pay.** When the shopper confirms Qasimha on the payment form, Odoo calls
   `payment.transaction._get_specific_rendering_values()`. The module builds the session request
   from the sale order (see [Basket mapping](#basket-mapping)) with `merchantUrl` return links that
   carry the transaction reference and a random token, calls `POST /pay/session/create`, stores the
   Qasimha order id on the transaction (`qasimha_order_id`, also `provider_reference`), and renders
   the redirect form to `paymentUrl` (the query string travels as hidden inputs so nothing is lost).
   - `DUPLICATE_ORDER_REFERENCE` with an existing checkout URL → the shopper is sent there.
   - `ORDER_DECLINED` → the transaction goes to *error* with the one neutral decline line and the
     shopper lands on `/payment/status`; the line never carries a reason.
   - any other API failure → *"Your Qasimha payment was not completed…"* on the payment form, the
     transaction stays in draft, the shopper can try again.
2. **Return.** The hosted checkout sends the shopper to `/payment/qasimha/return` (success and
   failure) or `/payment/qasimha/cancel`. The controller reads only its own parameters
   (`reference`, `token`, `outcome`), checks the token against the transaction, reads the order back
   with `GET /merchant/orders/{id}` and applies one rule: the transaction is *done* only when the
   Qasimha order is `Confirmed` (or a later paid state), its `orderReferenceId` is the transaction
   reference, and `totalAmount` equals the transaction amount to the halala. `Declined` → *error*
   with the neutral line; `Cancelled`/`Expired`/`Voided` → *cancel*; a confirmed order that does not
   match → *error* (logged for the merchant); an order still open after a cancel or failure return
   → the module cancels it (`POST /merchant/orders/{id}/cancel`) and the transaction; still open after
   a success return → *pending* until the webhook. The `orderId`/`status` the hosted page appends to
   the URL are logged as hints and never trusted.
3. **Webhook.** `POST /payment/qasimha/webhook` reads the raw body, verifies `X-Qasimha-Signature`
   in both formats (`sha256=` and `t=,v1=`, several `v1` during a rotation, constant-time compare,
   5-minute tolerance) against the stored secret(s), de-duplicates on the event id
   (`payment.qasimha.webhook.event`, kept 30 days), finds the transaction by reference or Qasimha
   order id, reads the order back and applies the same rule. Refund events add a note on the sale
   order. Answers JSON: `200` received (applied, duplicate or no matching transaction), `400` bad
   body, `401` bad signature or no secret, `503` when the API could not be read (the platform
   retries).
4. **Refund.** *Refund* on the transaction calls `POST /merchant/orders/{id}/refund` first; the
   refund child transaction is created (and set *done*) only when the API accepted. The API message
   (for example `AMOUNT_EXCEEDED`) is shown verbatim.
5. **Fulfil.** *Fulfil on Qasimha* on a paid transaction calls `POST /merchant/orders/{id}/fulfill`
   with the transaction amount (once). Fulfilment is what releases the merchant settlement.
6. **Cancel.** Cancelling a sale order with an open Qasimha transaction, or *Cancel Qasimha Checkout*
   on the transaction, cancels the Qasimha order while it is still `AwaitingCheckout`.

Every step writes a structured line to the `odoo.addons.payment_qasimha` logger (references,
Qasimha order ids, statuses, API codes and request ids — never keys, secrets or customer data) and
the usual chatter messages on the linked sale orders.

## Basket mapping

The API enforces two identities to the halala:

```
item.totalAmount == quantity × unitPrice − item.discountAmount
totalAmount      == Σ item.totalAmount + taxAmount + shippingAmount − discountAmount
```

`qasimha/request_builder.py` keeps both exact whatever Odoo rounded:

- Order lines carry their tax-exclusive `price_subtotal` (after the line discount). `unitPrice` is
  the subtotal ÷ quantity rounded **up** to the halala; the residual goes into the item's
  `discountAmount`, so `3 × 33.34 − 0.02 = 100.00`. Non-integer quantities become one unit.
- Delivery lines (`is_delivery`) form `shippingAmount`; negative lines (discount products) form the
  order-level `discountAmount`.
- `taxAmount` is derived as `total − Σ items − shipping + discount`, so the request always reconciles
  with what the shopper pays. A negative result means the order cannot be expressed and the payment
  is refused before anything is sent.
- When the transaction amount differs from the sale order total (portal payments, down payments),
  one digital line for the transaction amount is sent instead.

Consumer: the transaction partner's name split into first/last, phone normalised to `+9665…`, email
when present. Shipping address: the order's delivery address, else the billing address (the API
requires one). `riskAssessment` carries `orderIsDigital`, `isExistingCustomer` and
`totalOrderCount` only.

## Order reference

`orderReferenceId` is Odoo's transaction reference (`S00042`, then `S00042-1`, `S00042-2` on each new
attempt), so a shopper who retries never hits `DUPLICATE_ORDER_REFERENCE`. It is what the return
route and the webhook compare.

## Widget

`static/src/js/qasimha-widget.js` is the `@qasimha/widget` bundle, shipped inside the module (the
Odoo Apps store does not allow remote scripts). `static/src/js/qasimha_website.js` sets
`window.qasimhaWidgetConfig` from the `data-qasimha-public-key` / `data-qasimha-lang` attributes the
templates render, and updates the badge amount when a product variant changes. Templates:

- `website_sale.product_price` → `<qasimha-widget type="summary" inline-type="2">` under the price;
- `website_sale.total` → `inline-type="1"` under the cart total;
- the provider's inline form on the payment step → `<qasimha-widget type="card-snippet">`.

The amount attribute is the displayed price (`combination_info['price']`, `amount_total`); the widget
fetches the plans with the publishable key and renders the riyal symbol to the left of every number.
The module itself never computes an instalment and never prints an amount with currency text;
amounts in chatter use Odoo's own currency formatting. To refresh the bundle: `npm run build` in
`widget/` at the root of this repository and copy `dist/qasimha-widget.js`.

## Security

- CSRF: the settings form and the action buttons are ordinary Odoo form actions (session + CSRF
  token, `base.group_system` on the buttons). The return routes are `GET`s that change nothing on the
  strength of their parameters. The webhook route is `csrf=False` and protected by the HMAC
  signature instead.
- Secrets: `qasimha_api_key`, `qasimha_webhook_secret` and the per-transaction return token are
  `groups="base.group_system"` fields; the form shows them as password fields; nothing logs them.
- The API client sends `X-Api-Key`, `Idempotency-Key` (UUID v4 per POST), `X-Correlation-Id`,
  `Accept-Language`; retries 429/502/503/504 and connection failures with backoff (`Retry-After`
  honoured); 30 s timeout per attempt; TLS certificate validation is `requests`' default and cannot
  be turned off; redirects are never followed.
- PCI DSS: no card data touches Odoo; the merchant stays in SAQ-A scope.
- Hostnames: only the two environment hosts appear in the code (`qasimha/client.py`).

Report vulnerabilities privately to Qasimha Integration Support (customercare@qasimha.com, see `../../../SECURITY.md`);
do not open a public issue.

## Development

Python is not required locally; every check runs in Docker from this directory.

```sh
# pure client package (no Odoo): basket identities, outcome rule, signatures, return URLs, HTTP client
docker run --rm -v "$PWD":/app -w /app python:3.11 sh -c "pip install -q pytest requests responses && pytest -q qasimha/tests"
# lint
docker run --rm -v "$PWD":/app -w /app python:3.11 sh -c "pip install -q ruff && ruff check ."
# Odoo tests: the compose file is in plugins/odoo/dev
cd .. && docker compose -f dev/docker-compose.yml up -d --wait db
docker compose -f dev/docker-compose.yml run --rm --no-deps odoo \
    odoo -d qasimha_test --db_host=db --db_user=odoo --db_password=odoo \
         -i payment_qasimha --test-enable --test-tags /payment_qasimha --stop-after-init
docker compose -f dev/docker-compose.yml up -d odoo        # store at http://localhost:8069
docker compose -f dev/docker-compose.yml down -v
```

`qasimha/tests/` (pytest, `responses` for HTTP) covers the pure package with the shared
`webhook-signature.json` vectors; `tests/` (Odoo `PaymentCommon` + `PaymentHttpCommon`, `requests`
mocked at the client) covers session creation from a real sale order with tax, delivery and a
discount line, the return and cancel routes, the webhook in both signature formats, refunds,
fulfilment, voids and the provider settings.

## License

Odoo Community modules are conventionally released under LGPL-3, the license of Odoo itself, and
the Odoo Apps store expects one of the licenses the manifest lists; **this module** is therefore
LGPL-3 (`LICENSE`, `__manifest__.py`). The bundled widget keeps its own MIT license (see the header
of `static/src/js/qasimha-widget.js`), which is compatible.
