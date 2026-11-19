import logging

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

from odoo.addons.payment_qasimha.models.payment_transaction import QasimhaLookupError
from odoo.addons.payment_qasimha.qasimha import ValidationError as QasimhaValidationError
from odoo.addons.payment_qasimha.qasimha import WebhookSignatureError, construct_event, parse_return_params
from odoo.addons.payment_qasimha.qasimha.return_url import CANCEL_PATH, RETURN_PATH, WEBHOOK_PATH

_logger = logging.getLogger(__name__)


class QasimhaController(http.Controller):
    _return_url = RETURN_PATH
    _cancel_url = CANCEL_PATH
    _webhook_url = WEBHOOK_PATH

    @http.route(RETURN_PATH, type='http', auth='public', methods=['GET'], save_session=False)
    def qasimha_return(self, **params):
        """The shopper is back from the hosted checkout. Only the module's own parameters are read;
        the outcome is read back from the API before anything changes."""
        return self._qasimha_handle_return(params, default_outcome=None)

    @http.route(CANCEL_PATH, type='http', auth='public', methods=['GET'], save_session=False)
    def qasimha_cancel(self, **params):
        return self._qasimha_handle_return(params, default_outcome='cancel')

    def _qasimha_handle_return(self, params, default_outcome):
        parsed = parse_return_params(params, default_outcome=default_outcome)
        _logger.info(
            "[qasimha] return: reference=%s outcome=%s hosted_status=%s",
            parsed.reference, parsed.outcome, parsed.hosted_status,
        )
        if not parsed.is_well_formed:
            _logger.warning("[qasimha] return rejected: malformed parameters")
            return request.redirect('/shop/cart')
        data = {
            'reference': parsed.reference,
            'token': parsed.token,
            'outcome': parsed.outcome,
            'source': 'return',
        }
        tx = request.env['payment.transaction']
        try:
            tx = tx.sudo()._handle_notification_data('qasimha', data)
        except ValidationError:
            _logger.exception("[qasimha] return for %s could not be processed", parsed.reference)
        return request.redirect(self._qasimha_landing(tx))

    @staticmethod
    def _qasimha_landing(tx):
        if tx and tx.state in ('draft', 'cancel'):
            cart_id = request.session.get('sale_order_id')
            if cart_id and cart_id in tx.sale_order_ids.ids:
                return '/shop/payment'
        if tx and tx.state == 'draft':
            return '/shop/cart'
        return '/payment/status'

    @http.route(WEBHOOK_PATH, type='http', auth='public', methods=['POST'], csrf=False, save_session=False)
    def qasimha_webhook(self, **_params):
        raw_body = request.httprequest.get_data()
        headers = request.httprequest.headers
        providers = request.env['payment.provider'].sudo().search([('code', '=', 'qasimha'), ('state', 'in', ('enabled', 'test'))])
        secrets = [provider.qasimha_webhook_secret for provider in providers if provider.qasimha_webhook_secret]
        if not secrets:
            _logger.warning("[qasimha] webhook refused: no webhook secret configured")
            return self._qasimha_json({'received': False, 'error': 'webhook_secret_not_configured'}, 401)

        event = None
        reason = 'signature_mismatch'
        for secret in secrets:
            try:
                event = construct_event(raw_body, headers, secret)
                break
            except WebhookSignatureError as error:
                reason = error.reason
            except QasimhaValidationError:
                _logger.warning("[qasimha] webhook refused: body is not a JSON object")
                return self._qasimha_json({'received': False, 'error': 'invalid_body'}, 400)
        if event is None:
            _logger.warning("[qasimha] webhook refused: %s", reason)
            return self._qasimha_json({'received': False, 'error': 'signature_' + reason}, 401)

        _logger.info("[qasimha] webhook %s type=%s order=%s reference=%s", event.id, event.type, event.order_id, event.order_reference_id)
        if event.type == 'ping':
            return self._qasimha_json({'received': True, 'ping': True})
        Event = request.env['payment.qasimha.webhook.event'].sudo()
        if Event._qasimha_seen(event.id):
            _logger.info("[qasimha] webhook %s already processed", event.id)
            return self._qasimha_json({'received': True, 'applied': False, 'duplicate': True})

        data = {
            'reference': event.order_reference_id,
            'qasimha_order_id': event.order_id,
            'event_id': event.id,
            'event_type': event.type,
            'amount': event.amount,
            'webhook_verified': True,
            'source': 'webhook',
        }
        try:
            tx = request.env['payment.transaction'].sudo()._handle_notification_data('qasimha', data)
        except QasimhaLookupError:
            return self._qasimha_json({'received': False, 'error': 'order_lookup_failed'}, 503)
        except ValidationError:
            _logger.info("[qasimha] webhook %s: no store transaction for reference %s", event.id, event.order_reference_id)
            Event._qasimha_record(event.id, event.type, outcome='transaction_not_found')
            return self._qasimha_json({'received': True, 'applied': False, 'reason': 'transaction_not_found'})
        outcome = data.get('qasimha_outcome')
        Event._qasimha_record(event.id, event.type, transaction=tx, outcome=outcome)
        return self._qasimha_json({'received': True, 'applied': True, 'outcome': outcome, 'transaction': tx.reference})

    @staticmethod
    def _qasimha_json(payload, status=200):
        return request.make_json_response(payload, status=status)
