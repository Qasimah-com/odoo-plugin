import logging
import re
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare

from odoo.addons.payment_qasimha import const
from odoo.addons.payment_qasimha.qasimha import Client, ConfigurationError, QasimhaError, environment_for_key, mask_key
from odoo.addons.payment_qasimha.qasimha.client import describe
from odoo.addons.payment_qasimha.qasimha.return_url import WEBHOOK_PATH

_logger = logging.getLogger(__name__)

_LEVELS = {'debug': logging.DEBUG, 'info': logging.INFO, 'warning': logging.WARNING, 'error': logging.ERROR}
_PUBLISHABLE_KEY = re.compile(r'^pk_(test|live)_[A-Za-z0-9]+$')


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    code = fields.Selection(selection_add=[('qasimha', "Qasimha")], ondelete={'qasimha': 'set default'})
    qasimha_environment = fields.Selection(
        string="Qasimha Environment",
        selection=[('sandbox', "Sandbox"), ('production', "Production")],
        default='sandbox',
        required_if_provider='qasimha',
        help="Sandbox uses sk_test_ keys against the test host; Production uses sk_live_ keys.",
    )
    qasimha_api_key = fields.Char(
        string="Qasimha Secret Key",
        help="The merchant secret key (sk_test_... or sk_live_...). It never leaves the server.",
        required_if_provider='qasimha',
        groups='base.group_system',
        copy=False,
    )
    qasimha_publishable_key = fields.Char(
        string="Qasimha Publishable Key",
        help="pk_test_... or pk_live_..., used only by the on-site instalment widget.",
        copy=False,
    )
    qasimha_webhook_secret = fields.Char(
        string="Qasimha Webhook Secret",
        help="Filled by 'Register webhook', or pasted from the Merchant Portal.",
        groups='base.group_system',
        copy=False,
    )
    qasimha_webhook_endpoint_id = fields.Char(string="Qasimha Webhook Endpoint", readonly=True, copy=False)
    qasimha_webhook_url = fields.Char(string="Webhook URL", compute='_compute_qasimha_webhook_url')
    qasimha_min_amount = fields.Monetary(
        string="Qasimha Minimum Amount",
        currency_field='main_currency_id',
        help="Hide Qasimha below this order total. Leave 0 for no minimum.",
    )
    qasimha_max_amount = fields.Monetary(
        string="Qasimha Maximum Amount",
        currency_field='main_currency_id',
        help="Hide Qasimha above this order total. Leave 0 for no maximum.",
    )
    qasimha_widget_product = fields.Boolean(string="Instalment badge on product pages", default=True)
    qasimha_widget_cart = fields.Boolean(string="Instalment badge on the cart", default=True)

    @api.depends('code')
    def _compute_qasimha_webhook_url(self):
        for provider in self:
            provider.qasimha_webhook_url = provider.get_base_url().rstrip('/') + WEBHOOK_PATH if provider.code == 'qasimha' else False

    @api.constrains('code', 'state', 'qasimha_environment', 'qasimha_api_key', 'qasimha_publishable_key', 'qasimha_min_amount', 'qasimha_max_amount')
    def _check_qasimha_configuration(self):
        for provider in self.filtered(lambda p: p.code == 'qasimha').sudo():
            secret = provider.qasimha_api_key or ''
            if secret:
                try:
                    key_environment = environment_for_key(secret)
                except ConfigurationError as error:
                    raise ValidationError(_("The Qasimha secret key must start with sk_test_ or sk_live_.")) from error
                if provider.qasimha_environment and key_environment != provider.qasimha_environment:
                    raise ValidationError(_(
                        "The Qasimha secret key belongs to the %(key)s environment, not to %(chosen)s.",
                        key=key_environment, chosen=provider.qasimha_environment,
                    ))
            publishable = provider.qasimha_publishable_key or ''
            if publishable and not _PUBLISHABLE_KEY.match(publishable):
                raise ValidationError(_("The Qasimha publishable key must start with pk_test_ or pk_live_."))
            if publishable and secret and publishable[3:8] != secret[3:8]:
                raise ValidationError(_("The Qasimha publishable key and secret key belong to different environments."))
            if provider.qasimha_min_amount < 0 or provider.qasimha_max_amount < 0:
                raise ValidationError(_("Qasimha amount limits cannot be negative."))
            if provider.qasimha_max_amount and provider.qasimha_min_amount > provider.qasimha_max_amount:
                raise ValidationError(_("The Qasimha minimum amount is above the maximum amount."))

    # --- payment framework hooks --------------------------------------------------------------

    def _get_supported_currencies(self):
        supported_currencies = super()._get_supported_currencies()
        if self.code == 'qasimha':
            supported_currencies = supported_currencies.filtered(lambda c: c.name in const.SUPPORTED_CURRENCIES)
        return supported_currencies

    def _compute_feature_support_fields(self):
        super()._compute_feature_support_fields()
        self.filtered(lambda p: p.code == 'qasimha').update({
            'support_refund': 'partial',
            'support_manual_capture': False,
            'support_tokenization': False,
            'support_express_checkout': False,
        })

    def _get_default_payment_method_codes(self):
        default_codes = super()._get_default_payment_method_codes()
        if self.code != 'qasimha':
            return default_codes
        return list(const.DEFAULT_PAYMENT_METHOD_CODES)

    @api.model
    def _get_compatible_providers(
        self, company_id, partner_id, amount, currency_id=None, force_tokenization=False,
        is_express_checkout=False, is_validation=False, **kwargs
    ):
        providers = super()._get_compatible_providers(
            company_id, partner_id, amount, currency_id=currency_id, force_tokenization=force_tokenization,
            is_express_checkout=is_express_checkout, is_validation=is_validation, **kwargs
        )
        if is_validation:
            return providers
        return providers.filtered(lambda p: p.code != 'qasimha' or p._qasimha_amount_in_range(amount))

    def _qasimha_amount_in_range(self, amount):
        self.ensure_one()
        value = float(amount or 0.0)
        if self.qasimha_min_amount and float_compare(value, self.qasimha_min_amount, precision_digits=2) < 0:
            return False
        if self.qasimha_max_amount and float_compare(value, self.qasimha_max_amount, precision_digits=2) > 0:
            return False
        return True

    # --- API client ---------------------------------------------------------------------------

    def _qasimha_client(self, language=None):
        self.ensure_one()
        provider = self.sudo()
        try:
            return Client(
                provider.qasimha_api_key or '',
                environment=provider.qasimha_environment or None,
                language=language or 'en',
                user_agent_suffix='odoo/17.0 payment_qasimha/%s' % const.MODULE_VERSION,
                logger=self._qasimha_log,
            )
        except ConfigurationError as error:
            _logger.error("[qasimha] provider %s is misconfigured: %s", self.id, error.message)
            raise ValidationError(self._qasimha_message('unavailable')) from error

    @staticmethod
    def _qasimha_log(level, message, fields):
        _logger.log(_LEVELS.get(level, logging.INFO), "[qasimha] %s %s", message, fields)

    @api.model
    def _qasimha_message(self, key):
        messages = {
            'declined': _("Payment with Qasimha was not approved due to financial ineligibility. Please choose another payment method."),
            'not_completed': _("Your Qasimha payment was not completed. Please try again or choose another payment method."),
            'cancelled': _("The Qasimha checkout was cancelled before payment."),
            'expired': _("The Qasimha checkout expired before payment."),
            'voided': _("The Qasimha order was voided."),
            'unavailable': _("Qasimha is not available right now. Please choose another payment method."),
            'mismatch': _("The Qasimha payment could not be matched to this order. Please contact the store."),
        }
        return messages[key]

    # --- settings actions ---------------------------------------------------------------------

    def action_qasimha_test_connection(self):
        self.ensure_one()
        client = self._qasimha_client()
        try:
            counts = client.order_counts()
        except QasimhaError as error:
            _logger.warning("[qasimha] provider %s: connection test failed: %s", self.id, describe(error))
            raise UserError(_("Qasimha did not accept the connection: %s", error.message or error.code or error.__class__.__name__)) from error
        _logger.info("[qasimha] provider %s: connection test succeeded (%s)", self.id, client.environment)
        return self._qasimha_notify(_(
            "Connected to Qasimha (%(environment)s, key %(key)s). Orders: %(all)s in total, %(captured)s captured, "
            "%(refunded)s refunded, %(cancelled)s cancelled.",
            environment=client.environment, key=client.masked_key(),
            all=counts.get('all', 0), captured=counts.get('captured', 0),
            refunded=counts.get('refunded', 0), cancelled=counts.get('cancelled', 0),
        ))

    def action_qasimha_register_webhook(self):
        self.ensure_one()
        provider = self.sudo()
        if provider.qasimha_webhook_endpoint_id:
            raise UserError(_(
                "Webhook endpoint %s is already registered for this provider. Rotate its secret from the Merchant "
                "Portal and paste the new secret here.", provider.qasimha_webhook_endpoint_id,
            ))
        url = provider.qasimha_webhook_url or ''
        if urlsplit(url).scheme != 'https':
            raise UserError(_("The webhook URL must be reachable over HTTPS; the current base URL is %s.", provider.get_base_url()))
        client = self._qasimha_client()
        try:
            endpoint = client.create_webhook_endpoint(url, description='Odoo payment_qasimha')
        except QasimhaError as error:
            _logger.warning("[qasimha] provider %s: webhook registration failed: %s", self.id, describe(error))
            raise UserError(_("Qasimha did not register the webhook: %s", error.message or error.code or error.__class__.__name__)) from error
        values = {'qasimha_webhook_endpoint_id': endpoint.get('id') or False}
        if endpoint.get('secret'):
            values['qasimha_webhook_secret'] = endpoint['secret']
        provider.write(values)
        _logger.info("[qasimha] provider %s: webhook endpoint %s registered", self.id, endpoint.get('id'))
        return self._qasimha_notify(_("Webhook %s registered; its signing secret has been stored.", endpoint.get('id') or ''))

    def _qasimha_notify(self, message):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Qasimha"), 'message': message, 'type': 'success', 'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    # --- on-site widget -----------------------------------------------------------------------

    @api.model
    def _qasimha_widget_values(self, placement, amount, website=None):
        """Attributes for a <qasimha-widget type="summary"> on a store page, or False to render nothing."""
        company = website.company_id if website else self.env.company
        provider = self.sudo().search([
            ('code', '=', 'qasimha'), ('state', 'in', ('enabled', 'test')), ('is_published', '=', True),
            ('company_id', '=', company.id),
        ], limit=1)
        if not provider or not provider.qasimha_publishable_key:
            return False
        if placement == 'product' and not provider.qasimha_widget_product:
            return False
        if placement == 'cart' and not provider.qasimha_widget_cart:
            return False
        currency = website.currency_id if website else company.currency_id
        if currency.name not in const.SUPPORTED_CURRENCIES:
            return False
        try:
            value = float(amount)
        except (TypeError, ValueError):
            return False
        if value <= 0 or value >= 1e9 or not provider._qasimha_amount_in_range(value):
            return False
        lang = self.env.context.get('lang') or self.env.user.lang or 'ar'
        return {
            'amount': '%.2f' % value,
            'public_key': provider.qasimha_publishable_key,
            'lang': 'en' if str(lang).lower().startswith('en') else 'ar',
            'inline_type': '2' if placement == 'product' else '1',
        }

    @staticmethod
    def _qasimha_mask(key):
        return mask_key(key)
