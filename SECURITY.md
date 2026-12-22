# Security policy

## Reporting a vulnerability

Please use GitHub's **private vulnerability reporting / security advisory**
feature for this repository. Do not open a public issue containing credentials,
customer data, or exploit details.

Include:

- the affected file or endpoint;
- a minimal reproduction or proof of concept;
- the impact you believe is possible;
- any suggested mitigation.

## Secrets

No production secrets are stored in this repository. Do not commit:

- `.env` files;
- Airwallex client IDs or API keys;
- Odoo master/user passwords;
- Cloudflare API tokens or Worker secrets;
- data exports, bank statements, invoices, or client documents.

The test suite scans text files for common credential formats, but it is a
safety net rather than a guarantee. Enable GitHub secret scanning and push
protection on the repository.

## Production checklist

- Put the Nginx/Odoo stack behind TLS (load balancer, reverse proxy, or the
  companion infrastructure repository).
- Use unique, high-entropy values for `POSTGRES_PASSWORD`,
  `ODOO_ADMIN_PASSWD`, and the Odoo `admin` user password.
- Restrict the host firewall to the intended ingress port.
- Store backups encrypted and off-site; test restore drills.
- Limit the XML-RPC user to the permissions it needs. Avoid using the
  administrator account for routine imports where a dedicated integration user
  can be created.
- Rotate the Airwallex and Cloudflare credentials on a schedule and after any
  suspected exposure.
- Review the Worker's single-token model before exposing it to multiple users.
  Put it behind Cloudflare Access or a per-tenant authorization layer for
  production use.
- Keep Odoo, PostgreSQL, Nginx, and the Worker dependencies patched.
- Do not send client documents to unapproved third-party services.

## Data handling

The public repository intentionally contains no real customer, bank, project,
or accounting data. If you adapt it, you are responsible for the privacy and
retention rules that apply to your jurisdiction and client engagements.
