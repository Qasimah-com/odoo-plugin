import logging

from odoo import models

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _action_cancel(self):
        result = super()._action_cancel()
        open_txs = self.transaction_ids.filtered(lambda tx: tx.provider_code == 'qasimha' and tx.state in ('draft', 'pending'))
        for tx in open_txs.sudo():
            if tx._qasimha_cancel_checkout(reason='sale order cancelled'):
                _logger.info("[qasimha] transaction %s cancelled with sale order %s", tx.reference, ", ".join(tx.sale_order_ids.mapped('name')))
        return result
