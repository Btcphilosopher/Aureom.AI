# Security and compliance

## Access

- Passwords are stored with Argon2. TOTP two-factor sign-in is available to everyone; each code works
  once. Sign-in attempts are limited, and the answer does not reveal whether an account exists.
- Access tokens last 15 minutes. Removing a colleague ends their access immediately.
- Permissions depend on role **and** company. Every query is restricted to the caller's company.
- New companies can look but not trade until an administrator has verified them.
- The app keeps its session in the Android Keystore; on the desktop, in a file only the user can read.

## Data

- Documents and two-factor secrets are encrypted before they are stored. Files are checked for type and
  size.
- Offer events, shipment events, duty records and the audit trail are append-only.
- Vehicle positions are deleted after 90 days, documents after 6 years (2190 days). Each company can
  change both. Dispute evidence is kept.
- `GET /auth/me/export` hands over a person's data; `POST /auth/me/erase` erases the account. Commercial
  records keep an anonymous number. The driver file belongs to the employer, who must handle it separately.
- Customers see an approximate position (about 10 km), unless the carrier hides it.

## Assistant and automation

The assistant only reads. It has no way to conclude contracts or make payments. Automatic contracts need
a standing rule from both companies, granted by a named person.

## What the operator must do

- Terminate TLS (profile `public`) and keep port 8000 on the loopback interface. Whoever reaches it
  directly can forge the sender address on which the rate limits rely.
- Keep `infrastructure/.env` secret and backed up. **Without `PF_ENCRYPTION_KEY` the stored documents
  cannot be read, and it cannot be changed afterwards.**
- Encrypt the disks. Database contents other than those named above are not encrypted by the application.
- Run the API with a database user that does not own the tables. The owner could remove the append-only
  triggers. The supplied Compose file uses one user for simplicity.
- Complete the GDPR paperwork: register of processing, processor contracts, information notices for
  drivers whose vehicles are tracked, and an assessment of location data.

## Not claimed

No regulatory approval, certification or legal validity is claimed. The driving-time view is not a
tachograph, the CMR PDF is a draft, and the VAT rules need confirmation. An independent penetration test
has not been carried out.
