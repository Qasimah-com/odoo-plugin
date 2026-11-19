# Odoo Apps store review checklist

How `payment_qasimha` meets the Odoo Apps store technical guidelines and the payment-provider
conventions of Odoo 17, item by item, with the evidence a reviewer can reproduce. The security
requirements every Qasimha package meets are in `../../../SECURITY.md`.

## Odoo Apps store guidelines

| Requirement | How it is met |
|---|---|
| Module layout, manifest, license | Standard `payment_*` layout (`__manifest__.py` with `version: 17.0.1.0.0`, `license: LGPL-3`, `category: Accounting/Payment Providers`, `depends: payment, website_sale`, `post_init_hook`/`uninstall_hook` calling `payment.setup_provider` / `reset_payment_provider`); `LICENSE` is the LGPL-3 text; `static/description/index.html` + `icon.png`. |
| No remote code | The instalment widget is bundled (`static/src/js/qasimha-widget.js`, minified for size, source in `widget/` of this repository) and served through `web.assets_frontend`; nothing is loaded from a remote host. The only outbound traffic is the API calls made by `qasimha/client.py` and the widget's plans lookup with the publishable key. |
| External dependencies declared | `external_dependencies: {'python': ['requests']}` (shipped with Odoo). No other runtime dependency. |
| Access rights | `security/ir.model.access.csv` for the one new model (`payment.qasimha.webhook.event`, `base.group_system`); the controllers use `sudo()` on purpose and read only what they need. Secret fields carry `groups="base.group_system"`. |
| Data in `noupdate="1"` | Provider and payment method records are `noupdate` so a merchant's configuration survives upgrades; the uninstall hook resets the provider to `code = none`. |
| Translations | `i18n/payment_qasimha.pot` exported by Odoo (`--i18n-export`) and a complete Arabic `i18n/ar.po` (80 strings). |
| No hard-coded company data or hostnames | Only the two API hosts appear, in `qasimha/client.py`; the store's own base URL comes from `get_base_url()`. |
| Tests | Odoo tests under `tests/` (`PaymentCommon` + `PaymentHttpCommon`, `post_install`), pure-package tests under `qasimha/tests/` (pytest). |
| Naming | Every field, method, route, template and xml id is prefixed `qasimha_` / `payment_qasimha.` / `/payment/qasimha/`. |

## Odoo 17 payment-provider conventions

| Item | Where |
|---|---|
| `payment.provider` extension | `models/payment_provider.py`: `code` selection_add with `ondelete='set default'`, `required_if_provider`, `_get_supported_currencies` (SAR), `_compute_feature_support_fields` (`support_refund='partial'`), `_get_default_payment_method_codes`, `_get_compatible_providers` (amount range), `_get_removal_values` untouched (generic reset). |
| `payment.method` record | `data/payment_method_data.xml` (`qasimha`, inactive until the provider is enabled, `support_refund=partial`, SAR, Saudi Arabia). |
| Redirect flow | `_get_specific_rendering_values` → `api_url` + `url_params`; `views/payment_qasimha_templates.xml` `redirect_form` (GET with hidden inputs, the pattern `payment_mollie` uses). The payment form keeps the `redirect` flow; the inline form only renders the card snippet. |
| Notification handling | `_get_tx_from_notification_data` (by reference, then Qasimha order id; return token compared with `hmac.compare_digest`), `_process_notification_data` (re-reads the order through the API and applies the rule), `_handle_notification_data` from both controllers. |
| Refunds | `_send_refund_request`: API call first, child transaction created and set done only when the API accepted; the API message is shown verbatim. |
| Void / cancel | `_send_void_request` and `action_qasimha_cancel_checkout` cancel the Qasimha order while it is `AwaitingCheckout`; `sale.order._action_cancel` does the same for open transactions. |
| Views | `views/payment_provider_views.xml` inherits `payment.payment_provider_form` (`provider_credentials`, `provider_config`); `views/payment_transaction_views.xml` adds the Qasimha fields and the *Fulfil* / *Cancel checkout* buttons. |
| Post-processing | Transactions reach `done` / `pending` / `cancel` / `error` through the framework's `_set_*` helpers, so `/payment/status`, the sale order confirmation and invoicing behave as for any other provider. |

## Security review (SECURITY.md sections 1-5)

| Item | Where |
|---|---|
| Secret key only in the platform's protected settings | `qasimha_api_key` and `qasimha_webhook_secret`: `groups="base.group_system"`, `password="True"` in the form, `copy=False`. Reads happen server-side under `sudo()` only. |
| No consumer PII beyond the Qasimha order id and reference | The transaction stores `qasimha_order_id`, `qasimha_payment_url`, the return token and a fulfilment flag. |
| Keys never in logs or on screen | `Client.masked_key()` (`sk_live_…AbCd`) in notifications; the client's logger fields are method, path, status, duration, request id, attempt, code; `tests/test_qasimha.py::test_no_secret_or_pii_in_logs` asserts the key, the customer's name, phone and email never reach the log. |
| CSRF | Settings and buttons are Odoo form actions (session + CSRF token); return routes are read-only `GET`s; the webhook route is `csrf=False` and signed. |
| Nothing changes on URL parameters alone | `controllers/main.py` reads `reference`, `token`, `outcome` only; the order is read back with the secret key before any state change (`tests: test_return_ignores_hosted_parameters_without_api_confirmation`, `test_return_with_bad_token_changes_nothing`). |
| Webhook signature | `qasimha/webhook_verifier.py`: both formats, `hmac.compare_digest`, 300 s tolerance, rotated secrets; multi-company: every enabled provider's secret is tried. De-duplication on the event id. |
| TLS only, no hostnames | `requests` default certificate validation, no option to disable it; `allow_redirects=False`; hosts chosen by environment and checked against the key prefix. |
| Widget | Bundled, loaded with the publishable key only; strict amount attribute; renders nothing when the API gives nothing. |
| Amount rendering | The module never prints an amount with currency text; chatter uses `odoo.tools.format_amount`; the widget renders the riyal symbol to the left of every number. |

## Evidence

| Check | Result |
|---|---|
| Pure package (`pytest -q qasimha/tests`, Python 3.11, `responses`) | `104 passed` |
| Lint (`ruff check .`, ruff 0.16, `E F W B I`, line length 150) | `All checks passed!` |
| Odoo 17 tests (`odoo:17` image, PostgreSQL 15, `-i payment_qasimha --test-enable --test-tags /payment_qasimha`) | `payment_qasimha: 32 tests 2.01s 3096 queries` — `0 failed, 0 error(s)`; re-run with `-u payment_qasimha` on the finished files: same result |
| Install | `payment_qasimha` installs on a fresh database with demo data (64 modules loaded); no warning or error from the module in the log |
| Rendering smoke test (Odoo web server on the test database, provider in test mode, website currency SAR) | product page renders `<qasimha-widget type="summary" amount="1353.75" inline-type="2" data-qasimha-public-key="pk_test_…" data-qasimha-lang="en">` under the price; cart page renders `inline-type="1"` under the total; `web.assets_frontend_lazy` contains `@payment_qasimha/js/qasimha_website` and the widget bundle; no asset or QWeb error in the server log |
| Translations | `.pot` exported by Odoo (80 strings); `ar.po` complete, validated with polib |
| Hostnames and amounts | No hostname other than the two API hosts (plus `example.com` in a copied contract fixture); no currency code or word next to an amount |

## Before submission

- Run the end-to-end checkout against the sandbox with a sandbox key on the disposable store
  (`dev/docker-compose.yml`) and record the screenshot set here: provider form, product badge,
  cart badge, payment step with the card snippet, hosted checkout, `/payment/status`, order
  chatter, refund from the transaction.
- Exercise the payment form in a browser once (the redirect form is rendered by the server and
  covered by `test_session_request_keeps_basket_identities`; the JavaScript `_onChangeCombination`
  hook that refreshes the badge amount on variant change is not covered by an automated test).
- Replace the placeholder icon (`static/description/icon.png`) with the brand asset and add the
  store screenshots / banner under `static/description/`.
- Decide whether fulfilment should also run automatically on delivery validation (`stock` /
  `sale_stock` are not dependencies of this module; the manual *Fulfil on Qasimha* button and the
  API are in place).
- Register the terms-of-service and privacy-policy links in the Apps store listing (not in the
  source tree).
