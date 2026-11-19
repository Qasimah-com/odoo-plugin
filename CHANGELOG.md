# Changelog

All notable changes to the Qasimha Odoo module are documented here. The format follows
Keep a Changelog; the module version follows Odoo's `17.0.x.y.z` convention.

## [Unreleased]

## [17.0.1.0.0] - 2026-09-26

### Added

- Payment provider `qasimha` with sandbox/production environments, secret and publishable keys,
  webhook secret, amount range, widget switches, *Test connection* and *Register webhook* actions;
  SAR only; partial refunds supported.
- Framework-independent API client (`qasimha/`): request headers and idempotency keys, envelope and
  error mapping, retries with backoff, basket identities kept to the halala, the outcome rule,
  webhook verification for both signature formats, return-URL build and parse.
- Checkout session creation from the sale order; redirect to the hosted checkout; existing checkout
  reused on a duplicate reference; one neutral line on a decline.
- Return and cancel routes that read the order back from the API before changing anything; webhook
  route with signature verification, event de-duplication and the same rule; refund notes.
- Refunds from the transaction (child transaction created only when the API accepts), fulfilment
  on Qasimha, cancellation of open checkouts from the transaction and from sale order cancellation.
- Bundled instalment widget on product pages, the cart and the payment step.
- Arabic translation.
