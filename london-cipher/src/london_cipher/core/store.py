"""SQLite metadata store: preferences, contact labels and the activity record.

What is stored here is *metadata only*.  The schema has no column for
passphrases, secret keys or plaintext, and :meth:`Store.set_pref` refuses
preference names that suggest secrets.  The database file is created with
mode 0600 and ``PRAGMA secure_delete=ON`` (SQLite overwrites deleted content
inside the file; this is not a guarantee against recovery from SSDs,
journals, backups or synchronised copies).
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .backend import normalize_fingerprint
from .errors import InputRejected
from .models import IdentityState

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS contact_keys (
    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) IN (40, 64)),
    state TEXT NOT NULL CHECK (state IN ('unverified', 'fingerprint_checked', 'locally_approved')),
    method TEXT NOT NULL DEFAULT '',
    changed_at INTEGER NOT NULL,
    PRIMARY KEY (contact_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS contact_keys_fpr ON contact_keys(fingerprint);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    ts INTEGER NOT NULL,
    operation TEXT NOT NULL,
    outcome TEXT NOT NULL,
    summary TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}'
);
"""

DEFAULT_PREFS = {
    "passphrase_mode": "auto",            # auto | agent | loopback
    "clipboard_clear_seconds": 45,        # 0 = never clear
    "require_verified_recipients": False,  # if True, unverified recipients are blocked, not just warned
    "activity_enabled": True,
    "activity_record_filenames": True,
    "default_armor_files": False,
    "network_discovery_enabled": False,
    "keyring_mode": "application",        # application | existing
    "existing_keyring_path": "",
}

_FORBIDDEN_PREF_WORDS = ("pass", "secret", "private", "pin", "token", "password")


@dataclass
class Contact:
    id: int
    display_name: str
    notes: str
    keys: list[tuple[str, str, str, int]]  # (fingerprint, state, method, changed_at)


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.path.exists():
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        elif os.name == "posix":
            os.chmod(self.path, 0o600)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA secure_delete=ON")
        self._db.executescript(_SCHEMA)
        self._db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

    def close(self):
        with self._lock:
            self._db.close()

    # ---- preferences ---------------------------------------------------
    def get_pref(self, key: str):
        with self._lock:
            row = self._db.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
        if row is None:
            return DEFAULT_PREFS.get(key)
        return json.loads(row[0])

    def set_pref(self, key: str, value) -> None:
        if any(w in key.lower() for w in _FORBIDDEN_PREF_WORDS) and key != "passphrase_mode":
            raise InputRejected("Secrets are never stored in preferences.")
        if key == "passphrase_mode" and value not in ("auto", "agent", "loopback"):
            raise InputRejected("Invalid passphrase mode.")
        with self._lock:
            self._db.execute("INSERT INTO preferences(key, value) VALUES(?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    # ---- contacts ------------------------------------------------------
    def add_contact(self, display_name: str, notes: str = "") -> int:
        name = display_name.strip()
        if not name:
            raise InputRejected("A contact needs a name.")
        now = int(time.time())
        with self._lock:
            cur = self._db.execute("INSERT INTO contacts(display_name, notes, created_at, updated_at) VALUES (?,?,?,?)",
                                   (name, notes, now, now))
            return int(cur.lastrowid)

    def rename_contact(self, contact_id: int, display_name: str, notes: str | None = None) -> None:
        with self._lock:
            if notes is None:
                self._db.execute("UPDATE contacts SET display_name=?, updated_at=? WHERE id=?",
                                 (display_name.strip(), int(time.time()), contact_id))
            else:
                self._db.execute("UPDATE contacts SET display_name=?, notes=?, updated_at=? WHERE id=?",
                                 (display_name.strip(), notes, int(time.time()), contact_id))

    def delete_contact(self, contact_id: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM contacts WHERE id=?", (contact_id,))

    def link_key(self, contact_id: int, fingerprint: str) -> None:
        fpr = normalize_fingerprint(fingerprint)
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO contact_keys(contact_id, fingerprint, state, method, changed_at) "
                             "VALUES (?,?, 'unverified', '', ?)", (contact_id, fpr, int(time.time())))

    def unlink_key(self, contact_id: int, fingerprint: str) -> None:
        fpr = normalize_fingerprint(fingerprint)
        with self._lock:
            self._db.execute("DELETE FROM contact_keys WHERE contact_id=? AND fingerprint=?", (contact_id, fpr))

    def set_key_state(self, contact_id: int, fingerprint: str, state: IdentityState, method: str = "") -> None:
        if state not in (IdentityState.UNVERIFIED, IdentityState.FINGERPRINT_CHECKED, IdentityState.LOCALLY_APPROVED):
            raise InputRejected("Revoked/expired are derived from the key itself and cannot be set manually.")
        fpr = normalize_fingerprint(fingerprint)
        with self._lock:
            cur = self._db.execute("UPDATE contact_keys SET state=?, method=?, changed_at=? WHERE contact_id=? AND fingerprint=?",
                                   (state.value, method[:500], int(time.time()), contact_id, fpr))
            if cur.rowcount == 0:
                raise InputRejected("That fingerprint is not linked to this contact.")

    def contacts(self) -> list[Contact]:
        with self._lock:
            rows = self._db.execute("SELECT id, display_name, notes FROM contacts ORDER BY display_name COLLATE NOCASE").fetchall()
            out = []
            for cid, name, notes in rows:
                keys = self._db.execute("SELECT fingerprint, state, method, changed_at FROM contact_keys WHERE contact_id=? "
                                        "ORDER BY changed_at", (cid,)).fetchall()
                out.append(Contact(cid, name, notes, [tuple(k) for k in keys]))
        return out

    def stored_state(self, fingerprint: str) -> IdentityState:
        """Strongest application label recorded for a fingerprint (any contact)."""
        fpr = normalize_fingerprint(fingerprint)
        with self._lock:
            rows = self._db.execute("SELECT state FROM contact_keys WHERE fingerprint=?", (fpr,)).fetchall()
        states = {r[0] for r in rows}
        if "locally_approved" in states:
            return IdentityState.LOCALLY_APPROVED
        if "fingerprint_checked" in states:
            return IdentityState.FINGERPRINT_CHECKED
        return IdentityState.UNVERIFIED

    def contact_names_for(self, fingerprint: str) -> list[str]:
        fpr = normalize_fingerprint(fingerprint)
        with self._lock:
            rows = self._db.execute("SELECT c.display_name FROM contacts c JOIN contact_keys k ON k.contact_id=c.id "
                                    "WHERE k.fingerprint=?", (fpr,)).fetchall()
        return [r[0] for r in rows]

    def export_contacts(self) -> dict:
        return {"format": "london-cipher-contacts", "version": 1, "exported_at": int(time.time()),
                "contacts": [{"name": c.display_name, "notes": c.notes,
                              "keys": [{"fingerprint": f, "state": s, "method": m, "changed_at": t} for f, s, m, t in c.keys]}
                             for c in self.contacts()]}

    def import_contacts(self, data: dict) -> int:
        if data.get("format") != "london-cipher-contacts":
            raise InputRejected("Not a London Cipher contacts export.")
        n = 0
        for c in data.get("contacts", []):
            cid = self.add_contact(str(c.get("name", ""))[:200] or "(unnamed)", str(c.get("notes", ""))[:2000])
            for k in c.get("keys", []):
                self.link_key(cid, k["fingerprint"])
                st = IdentityState(k.get("state", "unverified"))
                if st != IdentityState.UNVERIFIED:
                    self.set_key_state(cid, k["fingerprint"], st, str(k.get("method", "restored from backup")))
            n += 1
        return n

    # ---- activity ------------------------------------------------------
    def record(self, operation: str, outcome: str, summary: str, details: dict | None = None) -> None:
        if not self.get_pref("activity_enabled"):
            return
        details = dict(details or {})
        if not self.get_pref("activity_record_filenames"):
            details.pop("files", None)
        with self._lock:
            self._db.execute("INSERT INTO activity(ts, operation, outcome, summary, details) VALUES (?,?,?,?,?)",
                             (int(time.time()), operation, outcome, summary[:1000], json.dumps(details)[:20000]))

    def activity(self, limit: int = 500) -> list[tuple[int, str, str, str, dict]]:
        with self._lock:
            rows = self._db.execute("SELECT ts, operation, outcome, summary, details FROM activity ORDER BY id DESC LIMIT ?",
                                    (limit,)).fetchall()
        return [(ts, op, oc, sm, json.loads(dt)) for ts, op, oc, sm, dt in rows]

    def clear_activity(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM activity")
            self._db.execute("VACUUM")
