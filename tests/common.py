from odoo.fields import Command

from odoo.addons.payment.tests.common import PaymentCommon


class QasimhaCommon(PaymentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.currency_sar = cls._prepare_currency('SAR')
        cls.qasimha = cls._prepare_provider('qasimha', update_values={
            'qasimha_environment': 'sandbox',
            'qasimha_api_key': 'sk_test_abc123DEF456',
            'qasimha_publishable_key': 'pk_test_abc123DEF456',
            'qasimha_webhook_secret': 'whsec_test_0123456789abcdef',
            'is_published': True,
        })
        cls.provider = cls.qasimha
        cls.currency = cls.currency_sar
        cls.payment_method = cls.env.ref('payment_qasimha.payment_method_qasimha')
        cls.payment_method_id = cls.payment_method.id
        cls.payment_method_code = cls.payment_method.code
        cls.saudi_arabia = cls.env.ref('base.sa')
        cls.partner = cls.env['res.partner'].create({
            'name': 'Noura Al-Shammari',
            'email': 'shopper@example.com',
            'phone': '0512349999',
            'street': 'King Fahd Rd',
            'city': 'Riyadh',
            'zip': '12211',
            'country_id': cls.saudi_arabia.id,
            'lang': 'en_US',
        })
        cls.tax_15 = cls.env['account.tax'].create({
            'name': "VAT 15%",
            'amount': 15.0,
            'amount_type': 'percent',
            'type_tax_use': 'sale',
        })
        cls.pricelist_sar = cls.env['product.pricelist'].create({'name': "SAR", 'currency_id': cls.currency_sar.id})
        cls.headphones = cls.env['product.product'].create({
            'name': "Wireless headphones", 'default_code': 'WH-1', 'type': 'consu', 'list_price': 33.34,
            'taxes_id': [Command.set([cls.tax_15.id])],
        })
        cls.cable = cls.env['product.product'].create({
            'name': "Cable", 'default_code': 'CB-2', 'type': 'consu', 'list_price': 10.0,
            'taxes_id': [Command.set([cls.tax_15.id])],
        })
        cls.discount_product = cls.env['product.product'].create({
            'name': "Discount", 'type': 'service', 'list_price': 0.0, 'taxes_id': [Command.set([cls.tax_15.id])],
        })
        cls.delivery_product = cls.env['product.product'].create({
            'name': "Delivery", 'type': 'service', 'list_price': 25.0, 'taxes_id': [Command.set([cls.tax_15.id])],
        })
        taxes = [Command.set([cls.tax_15.id])]
        cls.sale_order = cls.env['sale.order'].create({
            'partner_id': cls.partner.id,
            'pricelist_id': cls.pricelist_sar.id,
            'order_line': [
                Command.create({'product_id': cls.headphones.id, 'product_uom_qty': 3, 'price_unit': 33.34, 'tax_id': taxes}),
                Command.create({'product_id': cls.cable.id, 'product_uom_qty': 2, 'price_unit': 10.0, 'tax_id': taxes}),
                Command.create({'product_id': cls.discount_product.id, 'product_uom_qty': 1, 'price_unit': -20.0, 'tax_id': taxes}),
                Command.create({
                    'product_id': cls.delivery_product.id, 'product_uom_qty': 1, 'price_unit': 25.0, 'is_delivery': True, 'tax_id': taxes,
                }),
            ],
        })
        cls.amount = cls.sale_order.amount_total
        cls.reference = 'S00042-QASIMHA'

    def _create_qasimha_transaction(self, flow='redirect', **values):
        values.setdefault('sale_order_ids', [Command.set([self.sale_order.id])])
        return self._create_transaction(flow, **values)
