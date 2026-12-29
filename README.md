# CALC v1.8

Clean rebuild baseline for Steadfast Australia's freight estimating application.
The current implementation preserves useful, tested Django modules from v1.7
without copying its database, uploaded operational files, generated static files,
reports or embedded FTP credentials.

## Application version and Toolkit deployment

`app/VERSION` is the single source of truth for the application release. The
current format is `v<major>.<minor>.<two-digit release>`, for example
`v1.8.01`. Releases advance from `v1.8.01` through `v1.8.99`; the next release
is `v1.9.00`.

After completing and testing a change, increment the version once:

```powershell
.\tools\Increment-Version.ps1
```

Image creation, upload, publication and deployment are all performed through
Toolkit. `app/VERSION` is the value Toolkit must use as the release/image tag.
The same tag must be assigned to both the `web` and `ftp_scheduler` containers.
Do not deploy or recreate the `db` container for an application-only release.

Toolkit must not generate a separate version number. If its build configuration
cannot read `app/VERSION` automatically, copy the exact value from that file
into Toolkit's version/tag field before starting the build.

## Local setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app\manage.py migrate
python app\manage.py setup_access_roles
python app\manage.py createsuperuser
python app\manage.py runserver
```

Local development uses `app/calc.sqlite3` by default. Open
`http://127.0.0.1:8000/health/` for a health check and `/admin/` for setup.

## Calculator API v1

In local development, open `/api-tools/` to send requests and read both endpoint
references on the same page. Sign in with a calculator account to use it.

Use an active calculator login and send its Django session cookie with both requests.
For `POST`, send `Content-Type: application/json` and the `csrftoken` cookie value
from the calculator page in the `X-CSRFToken` header.

- `GET /api/v1/freight-accounts/` returns `results` with the `code` and `name`
  of each active Freight Account the user can access.
- `POST /api/v1/quotes/` uses the calculator's JSON request format. Send the
  account as `client_code`, the destination as `suburb`, `state` and `postcode`,
  and the items in `lines`. Each catalogue line takes `sku` and `quantity`,
  with an optional `product_id`. To use manual dimensions where the account
  allows it, set `preselect_sku` to `NO` and send `quantity`, `freight_type`,
  `length_m`, `width_m`, `height_m`, `weight_kg` and `cubic_m3` per line.
  Optional shipment fields are `from_address_id`, `tailgate` (`YES` or `NO`)
  and `cubic_margin_percent`. The response includes `warnings` and `results`
  with `carrier`, `service`, `estimate_ex_gst`, `status` and `quote_status`.
  The `details` field contains the cost breakdown for internal users. This
  operation calculates a price without saving a quote.

## Docker setup

Copy `.env.example` to `.env`, replace the secrets, then run:

```powershell
docker compose up --build
```

Docker publishes the app on `http://127.0.0.1:8018/` by default and uses
PostgreSQL internally. Set `CALC_PORT` in `.env` to choose another host port.
No FTP server is bundled; operational source delivery
must be configured separately so credentials and network addresses are not stored
in this repository.

## Daily FTP file registration

An external SFTP service deposits completed files in the dedicated `ftp_inbox`.
The `web` and `ftp_scheduler` containers mount that inbox read-only at
`/app/ftp_inbox`; immutable application snapshots remain separately under
`/app/uploaded_data`. Django
Admin exposes one **Imports → Import Centre** screen for the shared schedule,
enabled files, individual manual uploads, immediate FTP inbox checks and recent
import review. Every due run processes all enabled client/file mappings together.
The initial schedule is 08:00 Australia/Adelaide, Monday to Friday; its days,
time and retry interval can be changed in Admin.

For safe delivery, upload with a temporary filename and rename it to the final
configured filename only after the transfer is complete. The scheduler runs in
the `ftp_scheduler` Docker service. A single due-check can also be run with:

```powershell
docker compose exec web python manage.py process_ftp_imports
```

Registration stores an immutable, SHA-256-deduplicated `ExternalDataFile`
snapshot and audit event. Scheduled Fuel checks continue at the configured retry
interval on enabled days after the start time, so a new delivery can take effect
on the same day. The scheduler validates and activates eligible Fuel files
automatically. When validation or activation fails, the current fuel rates stay
in effect and **Import Centre** shows the error for that file. Manual checks
register snapshots for review. For Customers, **Process from FTP** validates
and imports customers.xls after confirmation. Enabled scheduled checks also
import a valid customers.xls. Its **File history** shows FTP versions and links
to Customer import records. Products, Rates, Zones, Stock and Suburbs keep
their existing import workflows.

Toolkit must map the SFTP account's `/uploads` directory and the application
`/app/ftp_inbox` directory to the same persistent volume. SFTP needs write
access; `web` and `ftp_scheduler` must receive the same volume read-only. Do not
mount `/app/uploaded_data` into the SFTP container. Do not publish the Django,
database, Docker API, Redis, or printer ports publicly. Public port 2222 should
be retained only when SFTP is required and protected with an authenticated,
chrooted, no-shell account; ports 80/443 are reserved for the web proxy.

## Import Centre navigation

Import Centre shows each file's business name and exact filename. **Open latest
file** opens the most recent received copy; **File history** lists saved copies.
The shared Products and Stock header identifies the filename, snapshot and file
status, with buttons back to Import Centre and file history. SHA-256 and upload
details are available under **Technical details**.

Products has **Summary**, **File rows (preview)** and **Compare with customer
products** tabs. Its row preview is the saved validation sample, not every row
in the workbook. Stock has **Summary**, **File rows** and **Compare with Products
file** tabs. Existing filters, pagination and customer comparison controls remain
available in their respective views. Viewing source rows or the global Stock /
Products comparison does not change operational data. Existing explicit review,
import and activation actions retain their permissions and behaviour.

## Operational procedure test

Run the quote procedure against 100 unique historical destinations without
changing the database or treating price differences as failures:

```powershell
docker compose exec web python manage.py run_operational_quote_tests --client STH --locations 100
```

The default source is
`/app/uploaded_data/Aditional Data for check/_current.xls`. Use `--source` for
another dispatch workbook and `--client` for another active calculator customer.
JSON, CSV and Markdown reports are written to
`reports/operational_tests`. The primary outcome is `QUOTED_COMPLETE` when at
least one complete result is available, `QUOTED_PROVISIONAL` when every result
is provisional, `NOT_QUOTED` when no quote result is available, or `FAILED`
when execution or a calculation invariant fails. The independent
`review_required` flag preserves postcode ambiguity, provisional charges,
failed checks and operational source warnings without obscuring whether the
destination was quoted.

## User administration

### Imported operational data

The Products catalogue allows changes to **Active** only. Product identity,
measurements, weight, cubic volume and freight type are read-only; additions and
corrections use the existing import review workflows. Direct catalogue creation
and deletion are disabled, including for superusers.

Suburbs/Postcodes and Freight zones are view-only in Admin. Use the existing
postcode review/apply workflow for postcode changes and the source import for
freight zone corrections. Client carrier configurations display the imported fuel
levy and its source metadata as read-only. Existing read-only Customers and
Products/Stock source-row views remain protected; Rates/Zones source rows have
no direct model-admin editing route. These interface restrictions do not change
the calculation engine or import/activation services.

The [Carriers configuration source](docs/reviews/CARRIER_CONFIGURATION_SOURCE.md)
documents how **Add configuration** gets its source account and how **Customers**
assigns the resulting profiles. **Carriers** remains selected in the menu when
opening a configuration profile or using **Add configuration** from a service.

In **Customers**, the **From Addresses** column is next to **Name**. The
**View Addresses** link in the list and Customer record shows addresses assigned
to that Customer and those shared with all Calculator Customers. The calculator
user selects an active address manually for each quote.

Active **Administrators** can use **Users** to view, create, edit and deactivate
non-superuser accounts, reset their passwords and assign one of the normal
primary access groups (**Administrators**, **Customers**, **Steadfast Users**).
They cannot delete accounts, access Super User accounts (including via direct
URLs), assign Super User access or change group permissions.

Only an active **Super User** can manage Super User accounts and group
permissions. On the user add/change form, **Super User access → Superuser
status** grants full administration access and enables staff access automatically.
A primary access group is optional for a Super User; when removing Super User
status, select a normal primary group and a Customer client where required.
Individual user permissions remain unavailable in the user form.

The user-management boundary is enforced by the backend and does not require
granting broad `auth` permissions to the Administrators group. The
`setup_access_roles` command continues to reset the operational group permissions
to those defined in the project. No existing accounts are automatically promoted.

## Audit views

**Audit** is a separate menu section. Two of its read-only views use the same audit table:
**User activity** (`/admin/audit/useractivity/`) and **System audit**
(`/admin/audit/auditevent/`). Both use the existing `audit.view_auditevent`
permission; customer accounts receive no new access. User activity can be
filtered by date, user, event type and severity, and searched by username or IP.

**Administrators** can also view **User Calculations History** in **Audit** and
**Saved estimates**. In **Saved estimates**, search by reference and open it to
see the saved shipment and freight options in a read-only detail. The list has
no bulk delete action. Authentication gateway migration 0006 grants the two
view permissions to the existing **Administrators** group.

New activity records cover successful logins, explicit logouts, failed or denied
logins, and authenticated requests. They record the time, username, IP, action
(view and HTTP method), selected object identifiers and HTTP response status.
An HTTP status describes the response, not necessarily a completed business
operation. Existing import and estimate business events remain in System audit.
Historical activity is not reconstructed, and session expiry is not an explicit
logout. Health checks, autocomplete, estimate status polling and static/media
requests are excluded. Passwords, request bodies and query strings are not saved
in the new activity records. Field-by-field before/after changes are not captured
by this request log.

By default, audit IP addresses come from the direct socket peer. Behind a reverse
proxy, configure `AUDIT_TRUSTED_PROXY_NETWORKS` with comma-separated, verified
proxy IP addresses or CIDRs in the deployment configuration to use
`X-Forwarded-For`. Only configured proxies are trusted, and the chain is walked
from the application towards the client. Invalid network entries are ignored
and logged. Until the trusted proxy addresses are configured, the recorded IP
may be the proxy address. No proxy addresses are assumed by the application.

For a private Caddy connection, set `AUDIT_TRUSTED_CADDY_SOCKET` to the exact
Unix socket path in the Gunicorn container and bind Gunicorn to that socket.
Share its directory with Caddy and restrict socket access to the application
and Caddy identities. Configure the Caddy upstream to use that socket and set
`header_up X-Forwarded-For {http.request.remote.host}` when Caddy directly
receives the public connection. In this mode Calc accepts a single forwarded
address from that socket. On TCP it uses the direct peer address.

Apply migrations when deploying this change. Audit migration 0005 adds a proxy
model and administration labels, without copying or deleting audit data.
Audit database errors are logged on the server and do not block user actions;
events during such a failure may therefore be missing.

## Safety boundary

Interface changes, uppercase credentials, manual password resets and configurable
Admin autosave are documented in
[`docs/reviews/INTERFACE_CHANGES_2026-12-04.md`](docs/reviews/INTERFACE_CHANGES_2026-12-04.md).
Deployments must apply authentication gateway migration 0002. Existing password
hashes are retained until reset from Administration.

- Imported data is versioned and must never silently fall back to the workbook.
- Unknown required charges are not treated as zero.
- Customer access is enforced in backend services.
- No production rate, zone, fuel, customer or estimate data is included.
- The inherited engine remains an alpha baseline until it is verified against
  complete TransLogic examples and the acceptance criteria in `docs/APP PLAN.md`.
