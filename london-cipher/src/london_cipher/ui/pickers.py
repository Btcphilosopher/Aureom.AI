"""Key pickers.  Recipients are selected by full fingerprint; keys that are
unsuitable under the policy are listed but cannot be checked, with the
reason shown.  The selection never changes by itself when keys are added."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ..core.models import fmt_fingerprint
from ..core.policy import assess_recipient, assess_signer
from .common import IDENTITY_WORD, label
from .context import AppContext


class RecipientPicker(QWidget):
    changed = Signal()

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, e-mail or fingerprint")
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        self.list.setMinimumHeight(170)
        self.list.itemChanged.connect(lambda _i: self._selection_changed())
        self.notice = label("", "Muted")
        lay.addWidget(self.search)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.notice)
        self._selected: list[str] = []
        self.reload()

    def reload(self):
        """Refresh the list; keeps exactly the previously selected fingerprints."""
        keep = set(self._selected)
        self.list.blockSignals(True)
        self.list.clear()
        keys = self.ctx.service.keys.list_keys()
        email_counts: dict[str, int] = {}
        for k in keys:
            for e in set(k.emails):
                email_counts[e] = email_counts.get(e, 0) + 1
        for k in keys:
            ident = self.ctx.service.identity_state(k)
            same = max((email_counts.get(e, 0) for e in k.emails), default=0)
            a = assess_recipient(k, identity_state=ident, same_email_keys=same)
            mine = "  [YOUR KEY]" if k.has_secret else ""
            text = (f"{k.primary_uid.uid if k.primary_uid else k.display_name}{mine}\n{fmt_fingerprint(k.fingerprint)}\n"
                    f"Identity: {IDENTITY_WORD[ident]}")
            if not a.usable:
                text += f"  ✖ UNSUITABLE: {' '.join(a.reasons)}"
            elif same > 1:
                text += f"  ⚠ {same} keys share this e-mail address"
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, k.fingerprint)
            it.setData(Qt.UserRole + 1, " ".join([k.fingerprint, *(u.uid for u in k.uids)]).lower())
            if a.usable:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if k.fingerprint in keep else Qt.Unchecked)
            else:
                it.setFlags(it.flags() & ~Qt.ItemIsUserCheckable & ~Qt.ItemIsEnabled)
            it.setToolTip("\n".join(a.reasons + a.warnings) or "Suitable for encryption")
            self.list.addItem(it)
        self.list.blockSignals(False)
        self._selected = [f for f in self._selected if any(self.list.item(i).data(Qt.UserRole) == f and
                                                           self.list.item(i).checkState() == Qt.Checked
                                                           for i in range(self.list.count()))]
        self._filter(self.search.text())
        self._update_notice()

    def _filter(self, text: str):
        t = text.strip().lower().replace(" ", "")
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(t) and t not in it.data(Qt.UserRole + 1).replace(" ", ""))

    def _selection_changed(self):
        sel = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.flags() & Qt.ItemIsUserCheckable and it.checkState() == Qt.Checked:
                sel.append(it.data(Qt.UserRole))
        self._selected = sel
        self._update_notice()
        self.changed.emit()

    def _update_notice(self):
        n = len(self._selected)
        self.notice.setText(f"{n} recipient key(s) selected. Selections are by full fingerprint and never change "
                            "automatically." if n else "No recipients selected.")

    def selected(self) -> list[str]:
        return list(self._selected)

    def set_selected(self, fprs: list[str]):
        self._selected = list(fprs)
        self.reload()


class OwnKeyCombo(QComboBox):
    """Choose one of your own keys for signing or encrypt-to-self."""

    def __init__(self, ctx: AppContext, purpose: str, none_text: str):
        super().__init__()
        self.ctx, self.purpose, self.none_text = ctx, purpose, none_text
        self.reload()

    def reload(self):
        current = self.currentData()
        self.clear()
        self.addItem(self.none_text, None)
        for k in self.ctx.service.keys.own_keys():
            a = assess_signer(k) if self.purpose == "sign" else assess_recipient(k)
            if not a.usable:
                continue
            self.addItem(f"{k.display_name} — {fmt_fingerprint(k.fingerprint)}", k.fingerprint)
        idx = self.findData(current)
        if idx >= 0:
            self.setCurrentIndex(idx)
        elif self.count() > 1 and self.purpose != "sign":
            self.setCurrentIndex(1)

    def fingerprint(self) -> str | None:
        return self.currentData()
