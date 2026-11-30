"""Scene hierarchy: collections → parent/child tree, with viewport
visibility, render visibility and lock toggles, rename, drag-and-drop
parenting/collection moves and a context menu."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QInputDialog, QLineEdit, QMenu, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..icons import icon
from ..theme import C

ROLE_ID = Qt.UserRole
ROLE_KIND = Qt.UserRole + 1
COL_NAME, COL_VIS, COL_RENDER, COL_LOCK = 0, 1, 2, 3


def object_icon(o):
    if o.type == "mesh":
        return icon(o.mesh.source.get("primitive", "cube") if o.mesh.source["kind"] == "primitive" else "cube")
    if o.type == "light":
        return icon(f"light_{o.light['kind']}", C["amber"])
    if o.type == "camera":
        return icon("camera")
    return icon("empty")


class Tree(QTreeWidget):
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.setColumnCount(4)
        self.setHeaderLabels(["Scene", "", "", ""])
        h = self.header()
        h.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        for c in (COL_VIS, COL_RENDER, COL_LOCK):
            h.setSectionResizeMode(c, QHeaderView.Fixed)
            self.setColumnWidth(c, 26)
        h.setStretchLastSection(False)
        self.setIconSize(QSize(16, 16))
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setEditTriggers(QAbstractItemView.EditKeyPressed | QAbstractItemView.SelectedClicked)
        self.setAlternatingRowColors(True)
        self.setUniformRowHeights(True)
        self.setAnimated(False)

    def dropEvent(self, ev):
        target = self.itemAt(ev.position().toPoint())
        ids = [it.data(COL_NAME, ROLE_ID) for it in self.selectedItems() if it.data(COL_NAME, ROLE_KIND) == "object"]
        ev.ignore()
        if not ids:
            return
        self.panel.drop(ids, target)


class OutlinerPanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name…")
        self.filter.textChanged.connect(lambda _: self.rebuild())
        newc = QPushButton(icon("collection"), "")
        newc.setToolTip("New collection")
        newc.clicked.connect(lambda: self.host.act(self.s.editor.add_collection, "Collection"))
        top.addWidget(self.filter, 1)
        top.addWidget(newc)
        lay.addLayout(top)
        self.tree = Tree(self)
        lay.addWidget(self.tree)
        self._syncing = False
        self.tree.itemSelectionChanged.connect(self._tree_selection)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemChanged.connect(self._renamed)
        self.tree.itemDoubleClicked.connect(lambda it, col: self.host.viewport.frame_selected() if col == COL_NAME and
                                            it.data(COL_NAME, ROLE_KIND) == "object" else None)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.rebuild()

    # ------------------------------------------------------------ build
    def rebuild(self):
        doc = self.s.doc
        self._syncing = True
        expanded = {self.tree.topLevelItem(i).data(COL_NAME, ROLE_ID): self.tree.topLevelItem(i).isExpanded()
                    for i in range(self.tree.topLevelItemCount())}
        self.tree.clear()
        flt = self.filter.text().strip().lower()

        def toggles(item, o, coll=False):
            vis = o.visible
            item.setIcon(COL_VIS, icon("eye" if vis else "eye_off", C["text_dim"] if vis else C["text_muted"]))
            item.setToolTip(COL_VIS, "Viewport visibility")
            item.setIcon(COL_RENDER, icon("render_on" if o.render_visible else "render_off",
                                          C["text_dim"] if o.render_visible else C["text_muted"]))
            item.setToolTip(COL_RENDER, "Render visibility")
            if not coll:
                item.setIcon(COL_LOCK, icon("lock" if o.locked else "unlock", C["copper"] if o.locked else C["text_muted"]))
                item.setToolTip(COL_LOCK, "Locked (no edits)" if o.locked else "Unlocked")

        def add_obj(parent_item, o, coll_id):
            item = QTreeWidgetItem(parent_item)
            item.setText(COL_NAME, o.name)
            item.setIcon(COL_NAME, object_icon(o))
            item.setData(COL_NAME, ROLE_ID, o.id)
            item.setData(COL_NAME, ROLE_KIND, "object")
            item.setFlags(item.flags() | Qt.ItemIsEditable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled)
            tip = f"{o.name} · {o.type} · id {o.id}"
            if o.id == doc.active_camera_id:
                item.setForeground(COL_NAME, Qt.GlobalColor.white)
                item.setText(COL_NAME, f"{o.name}   ● render camera")
            if o.mesh and any(m.type == "boolean" for m in o.mesh.modifiers):
                tip += " · boolean"
            if o.id in self.s.sync.errors or any(d["severity"] == "error" for d in self.s.sync.diagnostics.get(o.id, [])):
                item.setIcon(COL_NAME, icon("warning", C["error"]))
                tip += " · geometry problem (see Modifiers)"
            item.setToolTip(COL_NAME, tip)
            toggles(item, o)
            for ch in sorted(doc.children(o.id), key=lambda x: x.name.lower()):
                if coll_id is None or coll_id in ch.collection_ids or not ch.collection_ids:
                    add_obj(item, ch, coll_id)
            return item

        for cid, c in sorted(doc.collections.items(), key=lambda kv: kv[1].name.lower()):
            ci = QTreeWidgetItem(self.tree)
            ci.setText(COL_NAME, c.name)
            ci.setIcon(COL_NAME, icon("collection", C["copper"]))
            ci.setData(COL_NAME, ROLE_ID, cid)
            ci.setData(COL_NAME, ROLE_KIND, "collection")
            ci.setFlags((ci.flags() | Qt.ItemIsEditable | Qt.ItemIsDropEnabled) & ~Qt.ItemIsDragEnabled)
            toggles(ci, c, coll=True)
            for o in sorted(doc.objects.values(), key=lambda x: x.name.lower()):
                if cid in o.collection_ids and (o.parent_id is None or cid not in doc.objects[o.parent_id].collection_ids):
                    add_obj(ci, o, cid)
            ci.setExpanded(expanded.get(cid, True))
        root = QTreeWidgetItem(self.tree)
        root.setText(COL_NAME, "Scene root")
        root.setIcon(COL_NAME, icon("world", C["text_dim"]))
        root.setData(COL_NAME, ROLE_ID, None)
        root.setData(COL_NAME, ROLE_KIND, "root")
        root.setFlags((root.flags() | Qt.ItemIsDropEnabled) & ~Qt.ItemIsDragEnabled & ~Qt.ItemIsSelectable)
        for o in sorted(doc.objects.values(), key=lambda x: x.name.lower()):
            if not o.collection_ids and (o.parent_id is None or doc.objects[o.parent_id].collection_ids):
                add_obj(root, o, None)
        root.setExpanded(expanded.get(None, True))
        if flt:
            def visible(item) -> bool:
                kids = [visible(item.child(i)) for i in range(item.childCount())]
                match = item.data(COL_NAME, ROLE_KIND) == "object" and flt in item.text(COL_NAME).lower()
                show = match or any(kids) or item.data(COL_NAME, ROLE_KIND) != "object" and item.parent() is None
                item.setHidden(not show)
                return match or any(kids)
            for i in range(self.tree.topLevelItemCount()):
                visible(self.tree.topLevelItem(i))
        self._syncing = False
        self.sync_selection()

    def sync_selection(self):
        self._syncing = True
        sel = set(self.s.selection.ids)
        self.tree.clearSelection()
        it = self._iter()
        for item in it:
            if item.data(COL_NAME, ROLE_KIND) == "object" and item.data(COL_NAME, ROLE_ID) in sel:
                item.setSelected(True)
                if item.data(COL_NAME, ROLE_ID) == self.s.selection.active:
                    self.tree.scrollToItem(item)
        self._syncing = False

    def _iter(self):
        out = []

        def rec(item):
            out.append(item)
            for i in range(item.childCount()):
                rec(item.child(i))
        for i in range(self.tree.topLevelItemCount()):
            rec(self.tree.topLevelItem(i))
        return out

    # ------------------------------------------------------------ events
    def _tree_selection(self):
        if self._syncing:
            return
        ids = []
        for it in self.tree.selectedItems():
            if it.data(COL_NAME, ROLE_KIND) == "object":
                oid = it.data(COL_NAME, ROLE_ID)
                if oid not in ids:
                    ids.append(oid)
        cur = self.tree.currentItem()
        active = cur.data(COL_NAME, ROLE_ID) if cur is not None and cur.data(COL_NAME, ROLE_KIND) == "object" else None
        self.s.selection.set(ids, active)

    def _clicked(self, item, col):
        kind = item.data(COL_NAME, ROLE_KIND)
        eid = item.data(COL_NAME, ROLE_ID)
        ed = self.s.editor
        if kind == "object" and col in (COL_VIS, COL_RENDER, COL_LOCK):
            o = self.s.doc.objects[eid]
            flag = {COL_VIS: "visible", COL_RENDER: "render_visible", COL_LOCK: "locked"}[col]
            self.host.act(ed.set_flag, [eid], flag, not getattr(o, flag))
        elif kind == "collection" and col in (COL_VIS, COL_RENDER):
            c = self.s.doc.collections[eid]
            flag = "visible" if col == COL_VIS else "render_visible"
            self.host.act(ed.set_collection_flag, eid, flag, not getattr(c, flag))

    def _renamed(self, item, col):
        if self._syncing or col != COL_NAME:
            return
        kind, eid = item.data(COL_NAME, ROLE_KIND), item.data(COL_NAME, ROLE_ID)
        text = item.text(COL_NAME).replace("   ● render camera", "").strip()
        table = {"object": "objects", "collection": "collections"}.get(kind)
        if table and text and text != self.s.doc.table(table)[eid].name:
            if self.host.act(self.s.editor.rename, table, eid, text) is False:
                self.rebuild()

    def drop(self, ids, target):
        ed = self.s.editor
        if target is None:
            return
        kind, tid = target.data(COL_NAME, ROLE_KIND), target.data(COL_NAME, ROLE_ID)
        if kind == "object":
            self.host.act(ed.set_parent, ids, tid, True)
        elif kind == "collection":
            self.s.history.begin_gesture("Move to collection")
            try:
                roots = [i for i in ids if self.s.doc.objects[i].parent_id not in ids]
                self.host.act(ed.set_parent, [i for i in roots if self.s.doc.objects[i].parent_id], None, True)
                self.host.act(ed.set_collection_membership, ids, tid, "move")
            finally:
                self.s.history.end_gesture()
        elif kind == "root":
            self.s.history.begin_gesture("Move to scene root")
            try:
                parented = [i for i in ids if self.s.doc.objects[i].parent_id]
                if parented:
                    self.host.act(ed.set_parent, parented, None, True)
                for i in ids:
                    for cid in list(self.s.doc.objects[i].collection_ids):
                        self.host.act(ed.set_collection_membership, [i], cid, "unlink")
            finally:
                self.s.history.end_gesture()

    def _menu(self, pos):
        item = self.tree.itemAt(pos)
        m = QMenu(self)
        ed = self.s.editor
        sel = list(self.s.selection.ids)
        kind = item.data(COL_NAME, ROLE_KIND) if item else None
        if kind == "collection":
            cid = item.data(COL_NAME, ROLE_ID)
            m.addAction("Rename collection…", lambda: self.tree.editItem(item, COL_NAME))
            m.addAction("Move selection here", lambda: self.host.act(ed.set_collection_membership, sel, cid, "move")).setEnabled(bool(sel))
            m.addAction("Link selection here", lambda: self.host.act(ed.set_collection_membership, sel, cid, "link")).setEnabled(bool(sel))
            m.addAction(icon("delete"), "Delete collection (keeps objects)", lambda: self.host.act(ed.delete_collection, cid))
        elif kind == "object":
            m.addAction("Rename…\tF2", lambda: self.tree.editItem(item, COL_NAME))
            m.addAction(icon("duplicate"), "Duplicate\tShift+D", self.host.duplicate)
            m.addAction(icon("delete"), "Delete\tDel", self.host.delete_selected)
            m.addSeparator()
            act = self.s.selection.active
            others = [i for i in sel if i != act]
            m.addAction("Parent selection to active\tCtrl+P", self.host.parent_to_active).setEnabled(bool(others))
            m.addAction("Clear parent (keep transform)\tAlt+P", self.host.clear_parent).setEnabled(
                any(self.s.doc.objects[i].parent_id for i in sel))
            m.addAction("Select children", self._select_children)
            sub = m.addMenu("Move to collection")
            for cid, c in self.s.doc.collections.items():
                sub.addAction(c.name, lambda cid=cid: self.host.act(ed.set_collection_membership, sel, cid, "move"))
            sub.addSeparator()
            sub.addAction("New collection…", self._new_collection_from_sel)
            m.addSeparator()
            m.addAction(icon("frame"), "Frame in viewport\tF", self.host.viewport.frame_selected)
        else:
            m.addAction(icon("collection"), "New collection", lambda: self.host.act(ed.add_collection, "Collection"))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _select_children(self):
        doc = self.s.doc
        ids = list(self.s.selection.ids)
        for i in list(ids):
            ids += [d for d in doc.descendants(i) if d not in ids]
        self.s.selection.set(ids, self.s.selection.active)

    def _new_collection_from_sel(self):
        name, ok = QInputDialog.getText(self, "New collection", "Name:", text="Collection")
        if ok and name.strip():
            sel = list(self.s.selection.ids)
            self.s.history.begin_gesture("New collection from selection")
            try:
                cid = self.host.act(self.s.editor.add_collection, name.strip())
                if cid and sel:
                    self.host.act(self.s.editor.set_collection_membership, sel, cid, "move")
            finally:
                self.s.history.end_gesture()
