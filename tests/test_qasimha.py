import hashlib
import hmac
import json
import time
from decimal import Decimal
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_qasimha.controllers.main import QasimhaController
from odoo.addons.payment_qasimha.qasimha import DuplicateOrderReferenceError, Order, OrderDeclinedError, ServerError, Session
from odoo.addons.payment_qasimha.qasimha import ValidationError as QasimhaValidationError
from odoo.addons.payment_qasimha.qasimha.client import Client
from odoo.addons.payment_qasimha.qasimha.request_builder import identity_failures
from odoo.addons.payment_qasimha.tests.common import QasimhaCommon

CLIENT = 'odoo.addons.payment_qasimha.qasimha.client.Client'
SECRET = 'whsec_test_0123456789abcdef'
ORDER_ID = '9a2e6c4b-1111-4c2d-8a1f-000000000001'


def api_order(status, reference, amount, order_id=ORDER_ID):
    return Order(
        id=order_id, order_reference_id=reference, status=status, total_amount=Decimal(str(amount)),
        currency_code='SAR', payment_url=None, captured_amount=None, refunded_amount=None, refundable_amount=None,
    )


def sign_v1(body, secret=SECRET, timestamp=None):
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), ('%d.' % timestamp).encode() + body, hashlib.sha256).hexdigest()
    return 't=%d,v1=%s' % (timestamp, digest)


@tagged('post_install', '-at_install')
class QasimhaTest(QasimhaCommon, PaymentHttpCommon):

    # --- provider ---------------------------------------------------------------------------

    def test_provider_features_and_currencies(self):
        self.assertEqual(self.qasimha.support_refund, 'partial')
        self.assertFalse(self.qasimha.support_tokenization)
        self.assertEqual(self.qasimha._get_supported_currencies().mapped('name'), ['SAR'])
        self.assertEqual(self.qasimha.available_currency_ids.mapped('name'), ['SAR'])
        self.assertTrue(self.payment_method.active)
        self.assertEqual(self.qasimha._get_default_payment_method_codes(), ['qasimha'])

    def test_provider_key_environment_constraint(self):
        with self.assertRaises(ValidationError):
            self.qasimha.write({'qasimha_environment': 'production'})
        with self.assertRaises(ValidationError):
            self.qasimha.write({'qasimha_api_key': 'pk_test_notasecret'})
        with self.assertRaises(ValidationError):
            self.qasimha.write({'qasimha_publishable_key': 'pk_live_other'})
        with self.assertRaises(ValidationError):
            self.qasimha.write({'qasimha_min_amount': 500, 'qasimha_max_amount': 100})

    def test_compatible_providers_respect_amount_range(self):
        self.qasimha.write({'qasimha_min_amount': 100, 'qasimha_max_amount': 4000})
        kwargs = dict(company_id=self.company.id, partner_id=self.partner.id, currency_id=self.currency_sar.id)
        Provider = self.env['payment.provider']
        self.assertIn(self.qasimha, Provider._get_compatible_providers(amount=1200, **kwargs))
        self.assertNotIn(self.qasimha, Provider._get_compatible_providers(amount=50, **kwargs))
        self.assertNotIn(self.qasimha, Provider._get_compatible_providers(amount=4000.01, **kwargs))
        self.assertNotIn(self.qasimha, Provider._get_compatible_providers(
            amount=1200, company_id=self.company.id, partner_id=self.partner.id, currency_id=self.currency_euro.id,
        ))

    def test_widget_values(self):
        website = self.env['website'].get_current_website()
        values = self.env['payment.provider']._qasimha_widget_values('product', 1200, website)
        self.assertTrue(values)
        self.assertEqual(values['amount'], '1200.00')
        self.assertEqual(values['public_key'], 'pk_test_abc123DEF456')
        self.assertIn(values['lang'], ('ar', 'en'))
        self.qasimha.write({'qasimha_max_amount': 1000})
        self.assertFalse(self.env['payment.provider']._qasimha_widget_values('product', 1200, website))
        self.qasimha.write({'qasimha_max_amount': 0, 'qasimha_widget_cart': False})
        self.assertFalse(self.env['payment.provider']._qasimha_widget_values('cart', 1200, website))
        self.assertTrue(self.env['payment.provider']._qasimha_widget_values('product', 1200, website))

    def test_test_connection_masks_the_key(self):
        with patch(CLIENT + '.order_counts', return_value={'all': 7, 'captured': 3, 'refunded': 1, 'cancelled': 2}):
            action = self.qasimha.action_qasimha_test_connection()
        message = action['params']['message']
        self.assertIn('7', message)
        self.assertNotIn('sk_test_abc123DEF456', message)
        self.assertIn('sk_test_…F456', message)

    def test_register_webhook_stores_the_secret_once(self):
        self.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://shop.example')
        self.qasimha.write({'qasimha_webhook_secret': False, 'qasimha_webhook_endpoint_id': False})
        with patch(CLIENT + '.create_webhook_endpoint', return_value={'id': 'wh-1', 'secret': 'whsec_new', 'secretHint': 'new'}) as create:
            self.qasimha.action_qasimha_register_webhook()
        self.assertEqual(create.call_args[0][0], 'https://shop.example' + QasimhaController._webhook_url)
        self.assertEqual(self.qasimha.qasimha_webhook_secret, 'whsec_new')
        self.assertEqual(self.qasimha.qasimha_webhook_endpoint_id, 'wh-1')
        with self.assertRaises(UserError):
            self.qasimha.action_qasimha_register_webhook()

    # --- session creation -------------------------------------------------------------------

    def test_session_request_keeps_basket_identities(self):
        tx = self._create_qasimha_transaction()
        session = Session(
            order_id=ORDER_ID, payment_url='https://pay.example/pay/%s?lang=en' % ORDER_ID, provider_session_id=None,
            status='AwaitingCheckout', request_id='req-1',
        )
        with patch(CLIENT + '.create_session', return_value=session) as create:
            processing_values = tx._get_processing_values()
        payload = create.call_args[0][0]
        self.assertEqual(identity_failures(payload), [])
        self.assertEqual(payload['orderReferenceId'], tx.reference)
        self.assertEqual(payload['totalAmount'], round(self.sale_order.amount_total, 2))
        self.assertEqual(payload['shippingAmount'], 25.0)
        self.assertEqual(payload['discountAmount'], 20.0)
        self.assertEqual([item['sku'] for item in payload['items']], ['WH-1', 'CB-2'])
        self.assertEqual(payload['items'][0]['quantity'], 3)
        self.assertEqual(payload['consumer']['phoneNumber'], '+966512349999')
        self.assertEqual(payload['consumer']['firstName'], 'Noura')
        self.assertEqual(payload['shippingAddress']['city'], 'Riyadh')
        self.assertEqual(payload['shippingAddress']['countryCode'], 'SA')
        self.assertIn('reference=%s' % tx.reference, payload['merchantUrl']['success'])
        self.assertIn('outcome=cancel', payload['merchantUrl']['cancel'])
        self.assertIn(QasimhaController._return_url, payload['merchantUrl']['failure'])
        self.assertEqual(tx.qasimha_order_id, ORDER_ID)
        self.assertEqual(tx.provider_reference, ORDER_ID)
        self.assertTrue(tx.sudo().qasimha_return_token)
        form = self._extract_values_from_html_form(processing_values['redirect_form_html'])
        self.assertEqual(form['action'], 'https://pay.example/pay/%s' % ORDER_ID)
        self.assertEqual(form['method'], 'get')
        self.assertEqual(form['inputs'], {'lang': 'en'})

    def test_duplicate_reference_reuses_the_existing_checkout(self):
        tx = self._create_qasimha_transaction()
        error = DuplicateOrderReferenceError(
            'dup', existing_order_id='ord-9', existing_payment_url='https://pay.example/pay/ord-9?lang=ar',
            code='DUPLICATE_ORDER_REFERENCE', http_status=409,
        )
        with patch(CLIENT + '.create_session', side_effect=error):
            values = tx._get_specific_rendering_values({})
        self.assertEqual(values['api_url'], 'https://pay.example/pay/ord-9')
        self.assertEqual(values['url_params'], {'lang': 'ar'})
        self.assertEqual(tx.qasimha_order_id, 'ord-9')

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction')
    def test_declined_session_uses_the_one_neutral_line(self):
        tx = self._create_qasimha_transaction()
        error = OrderDeclinedError('Score too low: DBR exceeded', order_id='ord-d', code='ORDER_DECLINED', http_status=422)
        with patch(CLIENT + '.create_session', side_effect=error):
            values = tx._get_specific_rendering_values({})
        self.assertEqual(values['api_url'], '/payment/status')
        self.assertEqual(tx.state, 'error')
        self.assertEqual(tx.state_message, self.env['payment.provider']._qasimha_message('declined'))
        self.assertNotIn('DBR', tx.state_message)

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction')
    def test_api_failure_leaves_the_transaction_in_draft(self):
        tx = self._create_qasimha_transaction()
        with patch(CLIENT + '.create_session', side_effect=ServerError('boom', http_status=503)):
            with self.assertRaises(ValidationError) as caught:
                tx._get_specific_rendering_values({})
        self.assertEqual(str(caught.exception.args[0]), self.env['payment.provider']._qasimha_message('not_completed'))
        self.assertEqual(tx.state, 'draft')

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction')
    def test_unreconcilable_basket_is_refused_before_sending(self):
        tx = self._create_qasimha_transaction()
        tx.partner_phone = False
        self.partner.phone = False
        with patch(CLIENT + '.create_session') as create:
            with self.assertRaises(ValidationError):
                tx._get_specific_rendering_values({})
        create.assert_not_called()

    def test_no_secret_or_pii_in_logs(self):
        tx = self._create_qasimha_transaction()
        session = Session(order_id=ORDER_ID, payment_url='https://pay.example/pay/x?lang=en', provider_session_id=None, status='AwaitingCheckout')
        with self.assertLogs('odoo.addons.payment_qasimha', level='DEBUG') as logs:
            with patch(CLIENT + '.create_session', return_value=session):
                tx._get_specific_rendering_values({})
        output = "\n".join(logs.output)
        self.assertNotIn('sk_test_abc123DEF456', output)
        self.assertNotIn('Noura', output)
        self.assertNotIn('0512349999', output)
        self.assertNotIn('shopper@example.com', output)

    # --- return route -----------------------------------------------------------------------

    def _returning_tx(self, **values):
        tx = self._create_qasimha_transaction(**values)
        tx.sudo()._qasimha_store_session(ORDER_ID, 'https://pay.example/pay/x', 'tok_' + 'A' * 40)
        return tx

    def _get_return(self, tx, outcome='success', token=None, route=None):
        url = self._build_url(route or QasimhaController._return_url)
        params = {
            'reference': tx.reference, 'token': token or tx.sudo().qasimha_return_token, 'outcome': outcome,
            'orderId': ORDER_ID, 'status': 'confirmed',
        }
        return self._make_http_get_request(url, params=params)

    def test_return_confirms_only_a_matching_confirmed_order(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount)):
            response = self._get_return(tx)
        self.assertEqual(tx.state, 'done')
        self.assertTrue(response.url.endswith('/payment/status'))

    def test_return_ignores_hosted_parameters_without_api_confirmation(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('AwaitingCheckout', tx.reference, tx.amount)):
            self._get_return(tx, outcome='success')
        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction', 'odoo.addons.payment_qasimha.controllers.main')
    def test_return_with_bad_token_changes_nothing(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount)) as get_order:
            self._get_return(tx, token='tok_' + 'B' * 40)
        get_order.assert_not_called()
        self.assertEqual(tx.state, 'draft')

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction')
    def test_return_with_mismatched_amount_is_an_error(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount + 1)):
            self._get_return(tx)
        self.assertEqual(tx.state, 'error')
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', 'OTHER-REF', tx.amount)):
            self._get_return(tx)
        self.assertEqual(tx.state, 'error')

    def test_return_declined_shows_the_neutral_line(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('Declined', tx.reference, tx.amount)):
            self._get_return(tx, outcome='failure')
        self.assertEqual(tx.state, 'error')
        self.assertEqual(tx.state_message, self.env['payment.provider']._qasimha_message('declined'))

    def test_cancel_route_cancels_the_open_checkout(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('AwaitingCheckout', tx.reference, tx.amount)), \
                patch(CLIENT + '.cancel_order', return_value={'id': ORDER_ID, 'status': 'Cancelled'}) as cancel:
            self._get_return(tx, outcome='cancel', route=QasimhaController._cancel_url)
        cancel.assert_called_once_with(ORDER_ID)
        self.assertEqual(tx.state, 'cancel')

    def test_cancel_route_never_cancels_a_confirmed_order(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount)), \
                patch(CLIENT + '.cancel_order') as cancel:
            self._get_return(tx, outcome='cancel', route=QasimhaController._cancel_url)
        cancel.assert_not_called()
        self.assertEqual(tx.state, 'done')

    def test_sale_order_cancellation_cancels_the_checkout(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('AwaitingCheckout', tx.reference, tx.amount)), \
                patch(CLIENT + '.cancel_order', return_value={'status': 'Cancelled'}):
            self.sale_order._action_cancel()
        self.assertEqual(tx.state, 'cancel')

    # --- webhook ----------------------------------------------------------------------------

    def _post_webhook(self, body, headers):
        return self.url_open(self._build_url(QasimhaController._webhook_url), data=body, headers=headers)

    def test_webhook_v1_signature_confirms_and_deduplicates(self):
        tx = self._returning_tx()
        body = json.dumps({
            'id': 'evt_1', 'type': 'order.confirmed', 'orderId': ORDER_ID, 'orderReferenceId': tx.reference,
            'status': 'Confirmed', 'amount': tx.amount, 'currency': 'SAR',
        }).encode()
        headers = {
            'Content-Type': 'application/json', 'X-Qasimha-Signature': sign_v1(body),
            'X-Qasimha-Event-Id': 'evt_1', 'X-Qasimha-Event': 'order.confirmed',
        }
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount)) as get_order:
            response = self._post_webhook(body, headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['outcome'], 'paid')
            self.assertEqual(tx.state, 'done')
            duplicate = self._post_webhook(body, headers)
        self.assertEqual(get_order.call_count, 1)
        self.assertTrue(duplicate.json()['duplicate'])
        self.assertEqual(self.env['payment.qasimha.webhook.event'].search_count([('event_id', '=', 'evt_1')]), 1)

    def test_webhook_v0_signature_and_rotated_secret(self):
        tx = self._returning_tx()
        body = json.dumps({
            'eventId': 'evt_v0', 'eventType': 'order.completed', 'orderReferenceId': tx.reference,
            'status': 'Confirmed', 'amount': tx.amount, 'currency': 'SAR',
        }).encode()
        v0 = 'sha256=' + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount)):
            response = self._post_webhook(body, {'Content-Type': 'application/json', 'X-Qasimha-Signature': v0})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(tx.state, 'done')

        other = self._returning_tx(reference='S00043-QASIMHA')
        body = json.dumps({'id': 'evt_rot', 'type': 'order.confirmed', 'orderReferenceId': other.reference, 'status': 'Confirmed'}).encode()
        rotated = 't=%d,v1=%s,v1=%s' % (int(time.time()), '0' * 64, sign_v1(body).split('v1=')[1])
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', other.reference, other.amount)):
            response = self._post_webhook(body, {'Content-Type': 'application/json', 'X-Qasimha-Signature': rotated})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(other.state, 'done')

    @mute_logger('odoo.addons.payment_qasimha.controllers.main')
    def test_webhook_rejections(self):
        tx = self._returning_tx()
        body = json.dumps({'id': 'evt_bad', 'type': 'order.confirmed', 'orderReferenceId': tx.reference}).encode()

        def signed(signature):
            return {'Content-Type': 'application/json', 'X-Qasimha-Signature': signature}

        with patch(CLIENT + '.get_order') as get_order:
            self.assertEqual(self._post_webhook(body, {'Content-Type': 'application/json'}).status_code, 401)
            self.assertEqual(self._post_webhook(body, signed('sha256=' + '0' * 64)).status_code, 401)
            self.assertEqual(self._post_webhook(body, signed(sign_v1(body, timestamp=int(time.time()) - 3600))).status_code, 401)
            self.assertEqual(self._post_webhook(body, signed(sign_v1(body, secret='whsec_other'))).status_code, 401)
            self.assertEqual(self._post_webhook(b'[]', {'Content-Type': 'application/json', 'X-Qasimha-Signature': sign_v1(b'[]')}).status_code, 400)
        get_order.assert_not_called()
        self.assertEqual(tx.state, 'draft')
        self.qasimha.sudo().qasimha_webhook_secret = False
        self.assertEqual(self._post_webhook(body, {'Content-Type': 'application/json', 'X-Qasimha-Signature': sign_v1(body)}).status_code, 401)

    def test_webhook_for_an_unknown_reference_is_acknowledged(self):
        body = json.dumps({'id': 'evt_unknown', 'type': 'order.confirmed', 'orderReferenceId': 'NOT-OURS', 'status': 'Confirmed'}).encode()
        response = self._post_webhook(body, {'Content-Type': 'application/json', 'X-Qasimha-Signature': sign_v1(body)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['reason'], 'transaction_not_found')
        self.assertEqual(self.env['payment.qasimha.webhook.event'].search_count([('event_id', '=', 'evt_unknown')]), 1)

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction')
    def test_webhook_answers_503_when_the_order_cannot_be_read(self):
        tx = self._returning_tx()
        body = json.dumps({'id': 'evt_503', 'type': 'order.confirmed', 'orderReferenceId': tx.reference}).encode()
        with patch(CLIENT + '.get_order', side_effect=ServerError('down', http_status=503)):
            response = self._post_webhook(body, {'Content-Type': 'application/json', 'X-Qasimha-Signature': sign_v1(body)})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(tx.state, 'draft')
        self.assertEqual(self.env['payment.qasimha.webhook.event'].search_count([('event_id', '=', 'evt_503')]), 0)

    def test_refund_event_leaves_a_note(self):
        tx = self._returning_tx()
        tx._set_done()
        body = json.dumps({
            'id': 'evt_ref', 'type': 'order.refunded', 'orderReferenceId': tx.reference, 'status': 'PartiallyReversed', 'amount': 50,
        }).encode()
        with patch(CLIENT + '.get_order', return_value=api_order('PartiallyReversed', tx.reference, tx.amount)):
            response = self._post_webhook(body, {'Content-Type': 'application/json', 'X-Qasimha-Signature': sign_v1(body)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(tx.state, 'done')
        self.assertTrue(any('refund' in (message.body or '').lower() for message in self.sale_order.message_ids))

    # --- refund, void, fulfilment -----------------------------------------------------------

    @mute_logger('odoo.addons.payment_qasimha.models.payment_transaction')
    def test_refund_creates_the_child_transaction_only_when_the_api_accepts(self):
        tx = self._returning_tx()
        tx._set_done()
        with patch(CLIENT + '.refund_order', return_value={'id': ORDER_ID, 'status': 'PartiallyReversed', 'refundedAmount': 50}) as refund:
            refund_tx = tx._send_refund_request(amount_to_refund=50)
        refund.assert_called_once()
        self.assertEqual(refund.call_args[0][:2], (ORDER_ID, 50))
        self.assertEqual(refund_tx.operation, 'refund')
        self.assertEqual(refund_tx.amount, -50)
        self.assertEqual(refund_tx.state, 'done')
        self.assertEqual(refund_tx.source_transaction_id, tx)

        refused = QasimhaValidationError('Refund amount exceeds the refundable amount', code='AMOUNT_EXCEEDED', http_status=400)
        with patch(CLIENT + '.refund_order', side_effect=refused):
            with self.assertRaises(UserError) as caught:
                tx._send_refund_request(amount_to_refund=500)
        self.assertIn('Refund amount exceeds the refundable amount', str(caught.exception))
        self.assertEqual(len(tx.child_transaction_ids), 1)

    def test_fulfil_action(self):
        tx = self._returning_tx()
        tx._set_done()
        with patch(CLIENT + '.fulfill_order', return_value={'status': 'FullyFulfilled'}) as fulfill:
            tx.action_qasimha_fulfill()
        fulfill.assert_called_once_with(ORDER_ID, tx.amount)
        self.assertTrue(tx.qasimha_fulfilled)
        with patch(CLIENT + '.fulfill_order') as fulfill:
            tx.action_qasimha_fulfill()
        fulfill.assert_not_called()

    def test_void_cancels_only_an_open_order(self):
        tx = self._returning_tx()
        with patch(CLIENT + '.get_order', return_value=api_order('Confirmed', tx.reference, tx.amount)), \
                patch(CLIENT + '.cancel_order') as cancel:
            tx._send_void_request()
        cancel.assert_not_called()
        with patch(CLIENT + '.get_order', return_value=api_order('AwaitingCheckout', tx.reference, tx.amount)), \
                patch(CLIENT + '.cancel_order', return_value={'status': 'Cancelled'}) as cancel:
            tx.action_qasimha_cancel_checkout()
        cancel.assert_called_once()
        self.assertEqual(tx.state, 'cancel')

    def test_client_is_built_from_the_provider(self):
        client = self.qasimha._qasimha_client(language='ar_001')
        self.assertIsInstance(client, Client)
        self.assertEqual(client.environment, 'sandbox')
        self.assertEqual(client.base_url, 'https://api-uat.qasimha.com')
        self.assertEqual(client.language, 'ar')
        self.assertNotIn('sk_test_abc123DEF456', repr(client))
