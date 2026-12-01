# Demonstration fixtures

**No keys and no passphrases are shipped.** This is deliberate: the
development identities Alice (sender), Bob (recipient) and Charlie (unrelated
recipient) are generated fresh, in disposable keyrings and with random
passphrases, every time you run:

```bash
london-cipher demo               # scripted 12-step demonstration (keyrings destroyed afterwards)
```

```bash
london-cipher --demo-keyring     # GUI as Alice; Bob's and Charlie's public keys pre-imported
```

Each generated user ID carries the comment `DEVELOPMENT ONLY - London Cipher
demonstration` and an address in the reserved `example.invalid` domain.

The files here (regenerate with `python scripts/make_fixtures.py`) are inputs
for exploring the application by hand:

| Path | Use |
|---|---|
| `documents/` | Sample plaintext, including Unicode file names and a folder for the archive workflow |
| `malformed/` | Inputs that must be rejected safely: not a key, garbage armour, a message pasted as a key, non-OpenPGP data named `.gpg` |
| `archives/benign.tar` | A tar that the extraction workflow accepts |
| `archives/path-traversal.tar`, `absolute-path.tar`, `symlink.tar` | Tars that the extraction workflow must refuse |
