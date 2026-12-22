# Offshore claim schedule: practical guide

> This is a technical note for preparing accounting data. It is not tax or legal
> advice. A Hong Kong CPA or tax adviser should decide whether an offshore claim
> is available and what evidence is required.

## Why the schedule exists

Hong Kong generally taxes profits arising in or derived from Hong Kong. A
company claiming that certain profits are offshore needs a defensible audit
trail connecting each revenue stream to its supporting facts. For a
cross-border services business, that often means tracking a project or bid ID
across:

- customer contracts and invoices;
- bank receipts and payment fees;
- subcontractor costs;
- direct and indirect operating expenses;
- internal evidence of where the work was performed and by whom.

The `hk_offshore_claim` addon is a small, auditable slice of that workflow: it
reports posted P&L balances by analytic account and GL account for a chosen
period.

## How the addon works

1. An analytic account represents a project, bid, or audit ID. Its name or code
   can contain a token such as `bid_HK01` or `BD-20260115-01`.
2. Posted revenue and expense journal items carry an **analytic distribution**
   (for example, 100% to that analytic account).
3. The wizard searches posted `account.move.line` records in the selected
   company and date range.
4. Each line's debit and credit are multiplied by its analytic-distribution
   percentage and grouped by `(analytic account, GL account)`.
5. The result can be exported as CSV.

The addon explicitly skips:

- non-P&L accounts (assets, liabilities, receivables, payables, equity);
- tax lines;
- section, note, and payment-term display rows.

It bills nothing itself and does not create journal entries. It is a reporting
layer over data that has already been posted.

## Suggested setup

1. Enable **Analytic Accounting** in Odoo.
2. Create an analytic plan for projects/bids and one analytic account per
   project. Use a consistent naming convention.
3. On each customer invoice or journal entry, distribute the revenue line and
   related cost lines to the right analytic account.
4. Post the entries.
5. Open **Accounting → Reporting → Offshore Claim Schedule**.
6. Select the period and, optionally, a bid filter.
7. Click **Generate**, review the result, then click **Export CSV**.

The CSV columns are:

`Period From, Period To, Company, Analytic Account, Account Code, Account Name, Debit, Credit, Net`

## What a reviewer should still check

This schedule is a summary, not a complete claim file. A robust working paper
normally also includes:

- the contractual scope and customer terms;
- evidence of where services were performed and by whom;
- invoices, receipts, and bank statements;
- subcontractor agreements and cost invoices;
- a reconciliation to the financial statements and tax return;
- management explanations for indirect costs and allocations.

## Technical limitations

- The schedule relies on correct analytic distributions on posted entries. It
  does not infer them from descriptions.
- Multiple analytic accounts can share a line; the split is proportional to the
  percentages on the line.
- The `bid_id` filter is a case-insensitive substring check on the analytic
  account name/code. It is not a cryptographic or accounting identity check.
- The addon neither performs a tax computation nor generates a legal opinion.
- This public version is not tested against every Odoo localization; verify
  the account types and report output in a copy of your database first.
