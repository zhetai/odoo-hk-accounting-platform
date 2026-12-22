import base64
import csv
import io
from collections import defaultdict
from datetime import date

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class OffshoreClaimWizard(models.TransientModel):
    _name = "offshore.claim.wizard"
    _description = "Offshore Claim Schedule"

    date_from = fields.Date(
        string="From Date",
        required=True,
        default=lambda self: self._default_date_from(),
    )
    date_to = fields.Date(
        string="To Date",
        required=True,
        default=fields.Date.context_today,
    )
    bid_id = fields.Char(
        string="Bid / Audit ID",
        help="Optional case-insensitive filter on the analytic account name or code.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )
    line_ids = fields.One2many(
        "offshore.claim.line",
        "wizard_id",
        string="Schedule Lines",
        readonly=True,
    )

    @api.model
    def _default_date_from(self):
        today = fields.Date.context_today(self)
        return date(today.year, 1, 1)

    def _analytic_matches(self, analytic) -> bool:
        if not self.bid_id:
            return True
        needle = self.bid_id.strip().lower()
        haystack = " ".join(
            filter(None, [analytic.name or "", getattr(analytic, "code", "") or ""])
        ).lower()
        return needle in haystack

    def action_generate(self):
        """Aggregate posted P&L journal items by analytic account and account."""
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(_("The From Date must be on or before the To Date."))

        self.line_ids.unlink()
        domain = [
            ("date", ">=", self.date_from),
            ("date", "<=", self.date_to),
            ("parent_state", "=", "posted"),
            ("company_id", "=", self.company_id.id),
            ("analytic_distribution", "!=", False),
        ]
        buckets = defaultdict(lambda: {"debit": 0.0, "credit": 0.0})
        analytic_model = self.env["account.analytic.account"].sudo()

        for line in self.env["account.move.line"].sudo().search(domain):
            if line.display_type in ("line_section", "line_note", "payment_term"):
                continue
            if line.tax_line_id:
                continue
            if line.account_id.internal_group not in ("income", "expense"):
                continue
            if not line.analytic_distribution:
                continue

            for analytic_key, percentage in line.analytic_distribution.items():
                if analytic_key == "__unassigned__" or percentage in (None, False):
                    continue
                try:
                    analytic_id = int(analytic_key)
                except (TypeError, ValueError):
                    continue
                analytic = analytic_model.browse(analytic_id).exists()
                if not analytic or not self._analytic_matches(analytic):
                    continue
                share = float(percentage) / 100.0
                key = (analytic.id, line.account_id.id)
                buckets[key]["debit"] += line.debit * share
                buckets[key]["credit"] += line.credit * share

        created = 0
        for (analytic_id, account_id), totals in sorted(
            buckets.items(),
            key=lambda item: (
                self.env["account.analytic.account"].browse(item[0][0]).display_name,
                self.env["account.account"].browse(item[0][1]).code,
            ),
        ):
            debit = round(totals["debit"], 2)
            credit = round(totals["credit"], 2)
            if abs(debit) < 0.005 and abs(credit) < 0.005:
                continue
            self.env["offshore.claim.line"].create(
                {
                    "wizard_id": self.id,
                    "analytic_account_id": analytic_id,
                    "account_id": account_id,
                    "debit": debit,
                    "credit": credit,
                }
            )
            created += 1

        if not created:
            raise UserError(
                _(
                    "No posted revenue or expense items with analytic distributions "
                    "were found for this period and filter."
                )
            )

        return {
            "type": "ir.actions.act_window",
            "name": _("Offshore Claim Schedule"),
            "res_model": "offshore.claim.line",
            "view_mode": "list,form",
            "domain": [("wizard_id", "=", self.id)],
            "target": "current",
        }

    def action_export_csv(self):
        """Download the generated schedule as a UTF-8 CSV working paper."""
        self.ensure_one()
        if not self.line_ids:
            raise UserError(_("Generate the schedule before exporting it."))

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Period From",
                "Period To",
                "Company",
                "Analytic Account",
                "Account Code",
                "Account Name",
                "Debit",
                "Credit",
                "Net",
            ]
        )
        for line in self.line_ids:
            writer.writerow(
                [
                    self.date_from,
                    self.date_to,
                    self.company_id.name,
                    line.analytic_account_id.display_name,
                    line.account_code,
                    line.account_name,
                    f"{line.debit:.2f}",
                    f"{line.credit:.2f}",
                    f"{line.net:.2f}",
                ]
            )

        attachment = self.env["ir.attachment"].sudo().create(
            {
                "name": f"offshore_claim_{self.date_from}_{self.date_to}.csv",
                "datas": base64.b64encode(output.getvalue().encode("utf-8-sig")),
                "mimetype": "text/csv",
                "res_model": self._name,
                "res_id": self.id,
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }


class OffshoreClaimLine(models.TransientModel):
    _name = "offshore.claim.line"
    _description = "Offshore Claim Schedule Line"
    _order = "analytic_account_id, account_id"

    wizard_id = fields.Many2one(
        "offshore.claim.wizard",
        required=True,
        ondelete="cascade",
        index=True,
    )
    analytic_account_id = fields.Many2one(
        "account.analytic.account",
        string="Analytic Account",
        required=True,
    )
    account_id = fields.Many2one(
        "account.account",
        string="Account",
        required=True,
    )
    account_code = fields.Char(related="account_id.code", string="Account Code")
    account_name = fields.Char(related="account_id.name", string="Account Name")
    debit = fields.Float(string="Debit")
    credit = fields.Float(string="Credit")
    net = fields.Float(string="Net", compute="_compute_net")

    @api.depends("debit", "credit")
    def _compute_net(self):
        for line in self:
            line.net = line.debit - line.credit
