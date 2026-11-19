import hmac
import logging
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from odoo import _, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_is_zero, format_amount

from odoo.addons.payment_qasimha import const
from odoo.addons.payment_qasimha.qasimha import (
    Address,
    Basket,
    ConfigurationError,
    DuplicateOrderReferenceError,
    Line,
    OrderDeclinedError,
    Outcome,
    Person,
    QasimhaError,
    build_return_urls,
    build_session_request,
    evaluate,
    new_token,
)
from odoo.addons.payment_qasimha.qasimha import ValidationError as QasimhaValidationError
from odoo.addons.payment_qasimha.qasimha.client import describe
from odoo.addons.payment_qasimha.qasimha.outcome_rule import OPEN_STATUSES
from odoo.addons.payment_qasimha.qasimha.request_builder import split_name

_logger = logging.getLogger(__name__)

STATUS_ROUTE = '/payment/status'


class QasimhaLookupError(ValidationError):
    """The Qasimha order could not be read back; the caller may retry later."""


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    qasimha_order_id = fields.Char(string="Qasimha Order", readonly=True, copy=False, index=True)
    qasimha_payment_url = fields.Char(string="Qasimha Checkout URL", readonly=True, copy=False)
    qasimha_return_token = fields.Char(readonly=True, copy=False, groups='base.group_system')
    qasimha_fulfilled = fields.Boolean(string="Fulfilled on Qasimha", readonly=True, copy=False)

    # --- checkout session ---------------------------------------------------------------------

    def _get_specific_rendering_values(self, processing_values):
        res = super()._get_specific_rendering_values(processing_values)
        if self.provider_code != 'qasimha':
            return res
        payment_url = self._qasimha_create_session()
        if not payment_url:
            return {'api_url': STATUS_ROUTE, 'url_params': {}}
        parts = urlsplit(payment_url)
        return {
            'api_url': urlunsplit((parts.scheme, parts.netloc, parts.path, '', '')),
            'url_params': dict(parse_qsl(parts.query, keep_blank_values=True)),
        }

    def _qasimha_create_session(self):
        """Create the hosted checkout session and return its URL; None when the order was declined."""
        self.ensure_one()
        provider = self.provider_id
        if self.qasimha_payment_url and self.state == 'draft':
            return self.qasimha_payment_url
        token = new_token()
        try:
            return_urls = build_return_urls(provider.get_base_url(), self.reference, token)
            payload = build_session_request(self._qasimha_basket(), return_urls)
        except ConfigurationError as error:
            _logger.error("[qasimha] transaction %s: %s", self.reference, error.message)
            raise ValidationError(provider._qasimha_message('unavailable')) from error
        except QasimhaValidationError as error:
            _logger.error(
                "[qasimha] transaction %s cannot be expressed as a Qasimha basket: %s",
                self.reference, ", ".join(error.field_names()) or error.message,
            )
            raise ValidationError(provider._qasimha_message('not_completed')) from error

        client = provider._qasimha_client(language=self._qasimha_language())
        try:
            session = client.create_session(payload)
        except DuplicateOrderReferenceError as error:
            if not error.existing_payment_url:
                _logger.error(
                    "[qasimha] transaction %s: duplicate reference without a checkout URL (request %s)",
                    self.reference, error.request_id,
                )
                raise ValidationError(provider._qasimha_message('not_completed')) from error
            _logger.info(
                "[qasimha] transaction %s: reusing Qasimha order %s (request %s)",
                self.reference, error.existing_order_id, error.request_id,
            )
            self._qasimha_store_session(error.existing_order_id, error.existing_payment_url, token)
            return error.existing_payment_url
        except OrderDeclinedError as error:
            _logger.info(
                "[qasimha] transaction %s: declined at session creation (order %s, request %s)",
                self.reference, error.order_id, error.request_id,
            )
            self._qasimha_store_session(error.order_id, None, token)
            self._set_error(provider._qasimha_message('declined'))
            return None
        except QasimhaError as error:
            _logger.error("[qasimha] transaction %s: session creation failed: %s", self.reference, describe(error))
            raise ValidationError(provider._qasimha_message('not_completed')) from error

        if not session.payment_url:
            _logger.error("[qasimha] transaction %s: no checkout URL in the response (request %s)", self.reference, session.request_id)
            raise ValidationError(provider._qasimha_message('not_completed'))
        self._qasimha_store_session(session.order_id, session.payment_url, token)
        _logger.info(
            "[qasimha] transaction %s: Qasimha order %s created, status %s (request %s)",
            self.reference, session.order_id, session.status, session.request_id,
        )
        return session.payment_url

    def _qasimha_store_session(self, order_id, payment_url, token):
        self.write({
            'qasimha_order_id': order_id or False,
            'provider_reference': order_id or self.provider_reference,
            'qasimha_payment_url': payment_url or False,
            'qasimha_return_token': token,
        })

    def _qasimha_language(self):
        lang = self.partner_id.lang or self.env.context.get('lang') or self.env.user.lang or 'en'
        return 'ar' if str(lang).lower().startswith('ar') else 'en'

    def _qasimha_basket(self):
        self.ensure_one()
        orders = self.sale_order_ids
        lines = []
        shipping = 0.0
        for order in orders:
            for line in order.order_line:
                if line.display_type:
                    continue
                if getattr(line, 'is_delivery', False):
                    shipping += line.price_subtotal
                    continue
                if float_is_zero(line.product_uom_qty, precision_digits=3) and float_is_zero(line.price_subtotal, precision_digits=2):
                    continue
                quantity = line.product_uom_qty
                whole = int(round(quantity)) if quantity >= 1 and float_is_zero(quantity - round(quantity), precision_digits=3) else 1
                product = line.product_id
                lines.append(Line(
                    reference_id=str(product.id or line.id),
                    name=line.name or product.display_name or '',
                    quantity=whole,
                    subtotal=line.price_subtotal,
                    tax=line.price_tax,
                    sku=product.default_code or None,
                    digital=product.type == 'service',
                ))
        orders_total = sum(orders.mapped('amount_total'))
        if not lines or self.currency_id.compare_amounts(orders_total, self.amount) != 0:
            lines = [Line(reference_id=self.reference, name=_("Payment %s", self.reference), quantity=1, subtotal=self.amount, digital=True)]
            shipping = 0.0

        partner = self.partner_id
        first_name, last_name = split_name(self.partner_name or partner.name)
        phone = self.partner_phone or partner.phone or partner.mobile or ''
        consumer = Person(first_name=first_name, last_name=last_name, phone=phone, email=self.partner_email or partner.email or None)
        billing = Address(
            first_name=first_name,
            last_name=last_name,
            line1=partner.street or self.partner_address or '',
            line2=partner.street2 or None,
            city=self.partner_city or partner.city or '',
            region=(self.partner_state_id or partner.state_id).name or None,
            postal_code=self.partner_zip or partner.zip or None,
            country_code=(self.partner_country_id or partner.country_id).code or 'SA',
            phone=phone or None,
        )
        shipping_partner = orders[:1].partner_shipping_id if orders else partner
        order_count = 0
        if partner:
            order_count = self.env['sale.order'].sudo().search_count([
                ('partner_id', 'child_of', partner.commercial_partner_id.id), ('state', 'in', ('sale', 'done')),
            ])
        return Basket(
            reference=self.reference,
            total=self.amount,
            lines=lines,
            consumer=consumer,
            shipping=shipping,
            discount=0.0,
            currency=self.currency_id.name,
            country='SA',
            description=", ".join(orders.mapped('name')) or self.reference,
            shipping_address=self._qasimha_address(shipping_partner) if shipping_partner else None,
            billing_address=billing,
            is_existing_customer=order_count > 0,
            total_order_count=order_count,
        )

    @staticmethod
    def _qasimha_address(partner):
        if not partner.street:
            return None
        first_name, last_name = split_name(partner.name or partner.parent_id.name)
        return Address(
            first_name=first_name,
            last_name=last_name,
            line1=partner.street,
            line2=partner.street2 or None,
            city=partner.city or '',
            region=partner.state_id.name or None,
            postal_code=partner.zip or None,
            country_code=partner.country_id.code or 'SA',
            phone=partner.phone or partner.mobile or None,
        )

    # --- return and webhook -------------------------------------------------------------------

    def _get_tx_from_notification_data(self, provider_code, notification_data):
        tx = super()._get_tx_from_notification_data(provider_code, notification_data)
        if provider_code != 'qasimha' or len(tx) == 1:
            return tx
        reference = notification_data.get('reference')
        tx = self.search([('reference', '=', reference), ('provider_code', '=', 'qasimha')]) if reference else self.browse()
        order_id = notification_data.get('qasimha_order_id')
        if not tx and order_id:
            tx = self.search([('qasimha_order_id', '=', order_id), ('provider_code', '=', 'qasimha')])
        if len(tx) != 1:
            raise ValidationError("Qasimha: " + _("No transaction found matching reference %s.", reference))
        if notification_data.get('webhook_verified') is not True:
            stored = tx.sudo().qasimha_return_token or ''
            given = notification_data.get('token') or ''
            if not stored or not isinstance(given, str) or not hmac.compare_digest(stored, given):
                _logger.warning("[qasimha] transaction %s: return rejected, token mismatch", reference)
                raise ValidationError("Qasimha: " + _("The return token does not match transaction %s.", reference))
        return tx

    def _process_notification_data(self, notification_data):
        super()._process_notification_data(notification_data)
        if self.provider_code != 'qasimha':
            return
        source = notification_data.get('source') or 'return'
        order = self._qasimha_read_order()
        outcome = self._qasimha_apply_outcome(order, source, outcome_hint=notification_data.get('outcome'))
        event_type = (notification_data.get('event_type') or '').lower()
        if source == 'webhook' and event_type in const.REFUND_EVENTS:
            amount = notification_data.get('amount')
            self._log_message_on_linked_documents(_(
                "Qasimha reported a refund of %(amount)s on order %(order)s (event %(event)s). Record a matching refund "
                "here if it was issued from the Merchant Portal.",
                amount=format_amount(self.env, float(amount or 0), self.currency_id),
                order=order.id, event=notification_data.get('event_id'),
            ))
        notification_data['qasimha_outcome'] = outcome.value

    def _qasimha_read_order(self):
        self.ensure_one()
        client = self.provider_id._qasimha_client(language=self._qasimha_language())
        try:
            if self.qasimha_order_id:
                order = client.get_order(self.qasimha_order_id)
            else:
                order = client.get_order_by_reference(self.reference)
        except QasimhaError as error:
            _logger.error("[qasimha] transaction %s: could not read the order back: %s", self.reference, describe(error))
            raise QasimhaLookupError("Qasimha: " + _("The order could not be read back from Qasimha.")) from error
        if not self.qasimha_order_id and order.id:
            self.write({'qasimha_order_id': order.id, 'provider_reference': order.id})
        return order

    def _qasimha_apply_outcome(self, order, source, outcome_hint=None):
        """Apply the one rule: Confirmed + same reference + same amount pays the transaction."""
        self.ensure_one()
        provider = self.provider_id
        outcome = evaluate(
            order.status, order.order_reference_id, order.total_amount,
            expected_reference=self.reference, expected_total=self.amount,
        )
        _logger.info(
            "[qasimha] transaction %s (%s): Qasimha order %s status %s -> %s",
            self.reference, source, order.id, order.status, outcome.value,
        )
        if outcome is Outcome.PAID:
            if self.state == 'cancel':
                _logger.warning("[qasimha] transaction %s was cancelled locally but Qasimha confirmed it; marking it paid", self.reference)
            self._set_done(extra_allowed_states=('cancel',))
        elif outcome is Outcome.CANCELLED:
            key = {'Expired': 'expired', 'Voided': 'voided'}.get(order.status, 'cancelled')
            self._set_canceled(provider._qasimha_message(key))
        elif outcome is Outcome.DECLINED:
            self._set_error(provider._qasimha_message('declined'))
        elif outcome is Outcome.MISMATCH:
            _logger.error(
                "[qasimha] transaction %s: confirmed Qasimha order %s does not match (reference %s, total %s vs %s)",
                self.reference, order.id, order.order_reference_id, order.total_amount, self.amount,
            )
            self._set_error(provider._qasimha_message('mismatch'))
        elif outcome_hint in ('cancel', 'failure') and order.status in OPEN_STATUSES:
            self._qasimha_cancel_checkout(order=order, reason=outcome_hint)
        elif outcome_hint == 'success':
            self._set_pending()
        return outcome

    def _qasimha_cancel_checkout(self, order=None, reason=None):
        """Cancel the Qasimha order while it is still open, then cancel the transaction."""
        self.ensure_one()
        if not self.qasimha_order_id and order is None:
            return False
        try:
            client = self.provider_id._qasimha_client()
            if order is None:
                order = client.get_order(self.qasimha_order_id)
            if order.status not in OPEN_STATUSES:
                _logger.info("[qasimha] transaction %s: Qasimha order %s is %s, not cancelling", self.reference, order.id, order.status)
                return False
            client.cancel_order(order.id or self.qasimha_order_id)
        except (QasimhaError, ValidationError) as error:
            detail = describe(error) if isinstance(error, QasimhaError) else error.__class__.__name__
            _logger.warning("[qasimha] transaction %s: could not cancel the Qasimha checkout: %s", self.reference, detail)
            return False
        _logger.info("[qasimha] transaction %s: Qasimha order %s cancelled (%s)", self.reference, order.id, reason)
        self._set_canceled(self.provider_id._qasimha_message('cancelled'))
        return True

    # --- refund, void, fulfilment -------------------------------------------------------------

    def _send_refund_request(self, amount_to_refund=None):
        if self.provider_code != 'qasimha':
            return super()._send_refund_request(amount_to_refund=amount_to_refund)
        self.ensure_one()
        self._ensure_provider_is_not_disabled()
        if not self.qasimha_order_id:
            raise UserError(_("Transaction %s has no Qasimha order to refund.", self.reference))
        amount = amount_to_refund or self.amount
        client = self.provider_id._qasimha_client()
        try:
            result = client.refund_order(self.qasimha_order_id, amount, reason=_("Refund of %s", self.reference))
        except QasimhaError as error:
            _logger.warning("[qasimha] transaction %s: refund refused: %s", self.reference, describe(error))
            raise UserError(_("Qasimha did not accept the refund: %s", error.message or error.code or error.__class__.__name__)) from error
        _logger.info(
            "[qasimha] transaction %s: refunded %s on Qasimha order %s (status %s)",
            self.reference, amount, self.qasimha_order_id, result.get('status'),
        )
        refund_tx = super()._send_refund_request(amount_to_refund=amount)
        refund_tx.write({'provider_reference': self.qasimha_order_id, 'qasimha_order_id': self.qasimha_order_id})
        refund_tx._set_done()
        return refund_tx

    def _send_void_request(self, amount_to_void=None):
        child_tx = super()._send_void_request(amount_to_void=amount_to_void)
        if self.provider_code != 'qasimha':
            return child_tx
        self._qasimha_cancel_checkout(reason='void')
        return child_tx

    def action_qasimha_cancel_checkout(self):
        for tx in self.filtered(lambda t: t.provider_code == 'qasimha' and t.state in ('draft', 'pending')):
            if not tx._qasimha_cancel_checkout(reason='manual'):
                raise UserError(_("The Qasimha checkout of %s could not be cancelled; it may already be closed.", tx.reference))
        return True

    def action_qasimha_fulfill(self):
        for tx in self.filtered(lambda t: t.provider_code == 'qasimha' and t.state == 'done' and not t.qasimha_fulfilled):
            if not tx.qasimha_order_id:
                raise UserError(_("Transaction %s has no Qasimha order to fulfil.", tx.reference))
            client = tx.provider_id._qasimha_client()
            try:
                client.fulfill_order(tx.qasimha_order_id, tx.amount)
            except QasimhaError as error:
                _logger.warning("[qasimha] transaction %s: fulfilment refused: %s", tx.reference, describe(error))
                raise UserError(_("Qasimha did not accept the fulfilment: %s", error.message or error.code or error.__class__.__name__)) from error
            tx.write({'qasimha_fulfilled': True})
            _logger.info("[qasimha] transaction %s: Qasimha order %s fulfilled", tx.reference, tx.qasimha_order_id)
            tx._log_message_on_linked_documents(_("Qasimha order %s marked as fulfilled.", tx.qasimha_order_id))
        return True
