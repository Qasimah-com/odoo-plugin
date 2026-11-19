from datetime import timedelta

from odoo import api, fields, models


class QasimhaWebhookEvent(models.Model):
    _name = 'payment.qasimha.webhook.event'
    _description = "Qasimha Webhook Event"
    _order = 'id desc'

    event_id = fields.Char(string="Event", required=True, index=True)
    event_type = fields.Char(string="Type")
    transaction_id = fields.Many2one('payment.transaction', string="Transaction", ondelete='set null', index=True)
    outcome = fields.Char(string="Outcome")

    _sql_constraints = [
        ('event_id_unique', 'unique(event_id)', "This webhook event was already received."),
    ]

    @api.model
    def _qasimha_seen(self, event_id):
        return bool(event_id) and bool(self.search_count([('event_id', '=', event_id)], limit=1))

    @api.model
    def _qasimha_record(self, event_id, event_type, transaction=None, outcome=None):
        if not event_id:
            return self.browse()
        return self.create({
            'event_id': event_id,
            'event_type': event_type or False,
            'transaction_id': transaction.id if transaction else False,
            'outcome': outcome or False,
        })

    @api.autovacuum
    def _gc_qasimha_webhook_events(self):
        self.search([('create_date', '<', fields.Datetime.now() - timedelta(days=30))]).unlink()
