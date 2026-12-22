# Incomplete customer records

Finds records with blank fields in a database, looks the missing values up in files you approve, and fills them in
after one approval.

Connect the database once. SQLite, PostgreSQL, MySQL and MariaDB work. Use an account that may read and update the
table and nothing else:

```bash
genii-automater secret set customers-password
```

```json
{
  "dialect": "postgresql",
  "host": "db.example.com",
  "port": 5432,
  "database": "sales",
  "username": "genii",
  "password": "secret://customers-password"
}
```

```bash
genii-automater connector add customers database customers.json
genii automate "open the customer database, identify incomplete records and populate the missing fields from the approved source documents" -f ./approved
```

What you can rely on:

- **Only blank fields change.** A value that is already there is never replaced, also when somebody enters it while the
  approval is waiting.
- **Every value has a source.** The approval shows the file and cell or page it came from, with the confidence.
- **Nothing is guessed.** A record is matched by registration number, VAT number, email address or name. If the source
  disagrees about who the record is, or two sources disagree about a value, the field stays open and is listed with the
  reason.
- **It can be undone.** `genii-automater undo RUN_ID` puts the blanks back, except where a field has changed since.

The table needs a primary key. Columns whose names say nothing about their meaning, such as `notes`, are left alone, and
the plan names them.
