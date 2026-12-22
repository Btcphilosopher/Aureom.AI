# Customer onboarding

Checks a new customer record, looks for the customer in the CRM, writes the service agreement and prepares the welcome
email. One approval shows all of it. Only then is the customer created and the email sent, and the CRM is read back to
confirm. An audit report names who approved what. A customer who already exists is not created twice.

```bash
genii-automater demo d
```

The demonstration starts a small CRM and mail server on this computer and drops a record into a watched folder. No real
account is involved. Add `--approve` to have its requests answered automatically.

To use it with your own systems, add a connection called `crm` with the operations `list_customers`, `create_customer`
and `get_customer`, and a mail account called `mail`. Then import `workflow.json`. It asks for the customer record and
two Word templates; these have places such as `{{ company_name }}`. `genii-automater samples customer ./customer` writes
one of each to look at.
