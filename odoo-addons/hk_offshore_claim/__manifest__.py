{
    "name": "Hong Kong Offshore Claim Schedule",
    "version": "18.0.1.0.0",
    "author": "zhetai",
    "category": "Accounting/Accounting",
    "summary": "Analytic-account offshore claim schedule and CSV working paper",
    "description": """
Hong Kong Offshore Claim Schedule
=================================
Builds a period schedule of posted revenue, cost of revenue, and expenses by
analytic account and general-ledger account. The analytic dimension can be
used to tag projects with an offshore-claim / bid ID.

The wizard respects multi-company data, splits lines by analytic-distribution
percentage, excludes tax and non-P&L lines, and exports the result as CSV for
an accountant or auditor.
    """,
    "depends": ["account", "analytic"],
    "data": [
        "security/ir.model.access.csv",
        "views/offshore_claim_views.xml",
    ],
    "license": "LGPL-3",
    "installable": True,
    "application": False,
    "auto_install": False,
}
