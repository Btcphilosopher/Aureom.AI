# Email management

Finds messages that need a reply, notes what each one asks for and by when, and prepares drafts. Nothing is sent:
sending is a separate step with its own permission and approval.

Connect a mail account first. The password is stored encrypted and is asked for without showing it:

```bash
genii-automater secret set mail-password
```

Put the account's settings in a file, for example `mail.json`:

```json
{
  "address": "you@example.com",
  "password": "secret://mail-password",
  "imap_host": "imap.example.com",
  "smtp_host": "smtp.example.com"
}
```

```bash
genii-automater connector add mail imap_smtp mail.json
```

Without `smtp_host` the account can read and save drafts but cannot send.

```bash
genii automate "identify emails requiring a response and prepare drafts"
```

Name a subject to limit the search, and ask for a summary to get a workbook of what each message says:

```bash
genii automate "find all emails relating to Project Atlas, summarise them and prepare responses"
```

The drafts are in the account's Drafts folder and, as `.eml` files, in the run's folder. Without a language model the
replies are short acknowledgements that name the question and the deadline; with one they are written out.

Text inside a message never becomes an instruction. A message that tries to give one is marked in the result.

Demonstration E uses a local mailbox with fictional messages: `genii-automater demo e --approve`.
