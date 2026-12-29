"""GUI tab "Texte": the game's string tables (item names, quests, UI ...) in every language the
game ships, with a preview grid and CSV/JSON export. String tables (IoStore) and translations
(.locres in the classic paks, ~2 s) are loaded in a background thread the first time the tab is
opened; the export itself is quick and runs in-process."""
import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from arcpak import texts
from i18n import tr

PREVIEW_MAX = 3000          # rows in the preview grid; the export always writes everything


class CatalogueWorker(QThread):
    done = pyqtSignal(object, str)              # (catalogue, translations, problems), error

    def run(self):
        try:
            cat = texts.catalogue()
            loc, errors = texts.translations()
            self.done.emit((cat, loc, errors), "")
        except Exception as e:
            self.done.emit(None, f"{type(e).__name__}: {e}")


class TextsTab(QWidget):
    def __init__(self, parent=None, state=None):
        super().__init__(parent)
        self.catalogue, self.loc, self.errors = None, {}, []
        self.loader = None
        self.culture_boxes: list[QCheckBox] = []

        self.filter = QLineEdit()
        self.filter.setPlaceholderText(tr("Tabelle filtern…"))
        self.filter.textChanged.connect(self.fill_list)
        self.items = QListWidget()
        self.items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.items.currentItemChanged.connect(lambda *_: self.show_table())
        self.items.itemSelectionChanged.connect(self.update_buttons)
        left = QVBoxLayout()
        left.addWidget(self.filter)
        left.addWidget(self.items, 1)
        lw = QWidget(); lw.setLayout(left)

        self.langs = QHBoxLayout()
        self.langs.addWidget(QLabel(tr("Sprachen:")))
        self.langs_end = self.langs.count()
        btn_all = QPushButton(tr("alle"))
        btn_all.clicked.connect(lambda: self.set_all_cultures(True))
        btn_none = QPushButton(tr("keine"))
        btn_none.clicked.connect(lambda: self.set_all_cultures(False))
        self.langs.addStretch(1)
        self.langs.addWidget(btn_all)
        self.langs.addWidget(btn_none)

        self.grid = QTableWidget()
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setWordWrap(False)
        self.grid.verticalHeader().setVisible(False)
        self.info = QLabel("—")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.format_box = QComboBox()
        self.format_box.addItem(tr("CSV (Excel)"), "csv")
        self.format_box.addItem("JSON", "json")
        self.btn_sel = QPushButton(tr("Auswahl exportieren"))
        self.btn_sel.setStyleSheet("font-weight: bold; padding: 6px 18px;")
        self.btn_sel.clicked.connect(lambda: self.export(self.selected_tables()))
        self.btn_shown = QPushButton(tr("Alle angezeigten exportieren"))
        self.btn_shown.clicked.connect(lambda: self.export(self.shown_tables()))
        self.btn_folder = QPushButton(tr("Ordner öffnen"))
        self.btn_folder.clicked.connect(self.open_folder)
        btns = QHBoxLayout()
        btns.addWidget(QLabel(tr("Format:"))); btns.addWidget(self.format_box)
        for b in (self.btn_sel, self.btn_shown, self.btn_folder):
            btns.addWidget(b)
        btns.addStretch(1)

        right = QVBoxLayout()
        right.addLayout(self.langs)
        right.addWidget(self.grid, 1)
        right.addWidget(self.info)
        right.addLayout(btns)
        rw = QWidget(); rw.setLayout(right)

        split = QSplitter()
        split.addWidget(lw); split.addWidget(rw)
        split.setStretchFactor(1, 1)
        split.setSizes([340, 880])
        lay = QVBoxLayout(self)
        lay.addWidget(split)
        self.update_buttons()
        if state:
            self._catalogue_done(state, "")

    def state(self):
        """Loaded data to hand over to a rebuilt window (None if not loaded yet)."""
        return (self.catalogue, self.loc, self.errors) if self.catalogue is not None else None

    def release(self):
        if self.loader and self.loader.isRunning():
            self.loader.done.disconnect()

    # ---------- catalogue ----------
    def ensure_loaded(self):
        if self.catalogue is not None or self.loader is not None:
            return
        self.items.clear()
        self.items.addItem(tr("Lade Spieldaten…"))
        self.loader = CatalogueWorker(self)
        self.loader.done.connect(self._catalogue_done)
        self.loader.start()

    def _catalogue_done(self, data, err):
        if err:
            self.items.clear()
            self.items.addItem(tr("Fehler: {err}", err=err))
            return
        self.catalogue, self.loc, self.errors = data
        for c in texts.culture_order(self.loc):
            box = QCheckBox(c)
            box.setChecked(True)
            box.toggled.connect(lambda *_: self.show_table())
            self.langs.insertWidget(self.langs_end + len(self.culture_boxes), box)
            self.culture_boxes.append(box)
        self.fill_list()

    def fill_list(self):
        if not self.catalogue:
            return
        flt = self.filter.text().strip().lower()
        self.items.blockSignals(True)
        self.items.clear()
        for t in self.catalogue:
            if flt and flt not in t[0].lower():
                continue
            li = QListWidgetItem(f"{len(t[2]):6d}  {t[0]}")
            li.setData(Qt.ItemDataRole.UserRole, t)
            self.items.addItem(li)
        self.items.blockSignals(False)
        self.update_buttons()
        self.info.setText(self.summary())

    def summary(self) -> str:
        n = tr("{n} String-Tabellen", n=self.items.count())
        if self.loc:
            return n + " · " + tr("{k} Sprachen aus den .pak-Dateien", k=len(self.loc))
        why = f" ({self.errors[0]})" if self.errors else ""
        return n + " · <span style='color:#e88'>" + tr("Keine Übersetzungen gefunden — nur Englisch") + why + "</span>"

    # ---------- selection / preview ----------
    def cultures(self) -> list[str]:
        return [b.text() for b in self.culture_boxes if b.isChecked()]

    def set_all_cultures(self, on: bool):
        for b in self.culture_boxes:
            b.blockSignals(True)
            b.setChecked(on)
            b.blockSignals(False)
        self.show_table()

    def selected_tables(self):
        return [li.data(Qt.ItemDataRole.UserRole) for li in self.items.selectedItems()
                if li.data(Qt.ItemDataRole.UserRole)]

    def shown_tables(self):
        return [self.items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.items.count())
                if self.items.item(i).data(Qt.ItemDataRole.UserRole)]

    def update_buttons(self):
        self.btn_sel.setEnabled(bool(self.selected_tables()))
        self.btn_shown.setEnabled(bool(self.shown_tables()))

    def show_table(self):
        li = self.items.currentItem()
        t = li.data(Qt.ItemDataRole.UserRole) if li else None
        if not t:
            return
        table, ns, entries = t
        cultures = self.cultures()
        data = texts.rows(ns, table, entries, self.loc, cultures)
        columns = ["key", "quelle"] + cultures
        self.grid.setUpdatesEnabled(False)
        self.grid.clear()
        self.grid.setColumnCount(len(columns))
        self.grid.setHorizontalHeaderLabels([tr("Schlüssel"), tr("Quelltext")] + cultures)
        self.grid.setRowCount(min(len(data), PREVIEW_MAX))
        for r, row in enumerate(data[:PREVIEW_MAX]):
            for c, col in enumerate(columns):
                cell = QTableWidgetItem(row[col])
                cell.setToolTip(row[col])
                self.grid.setItem(r, c, cell)
        for c in range(len(columns)):
            self.grid.setColumnWidth(c, 260 if c == 0 else 160)
        self.grid.setUpdatesEnabled(True)
        more = tr(" — Vorschau zeigt die ersten {n}", n=PREVIEW_MAX) if len(data) > PREVIEW_MAX else ""
        self.info.setText(f"<b>{table}</b> — " + tr("{n} Einträge", n=len(data)) + more
                          + "<br>" + self.summary())

    # ---------- export ----------
    def export(self, tables):
        if not tables:
            return []
        try:
            paths = texts.write_tables(tables, self.loc, self.cultures(), self.format_box.currentData(),
                                       progress=lambda *_: None)
        except Exception as e:
            QMessageBox.warning(self, tr("Texte"), f"{type(e).__name__}: {e}")
            return []
        self.info.setText(tr("{n} Tabellen exportiert → {path}", n=len(paths),
                             path=os.path.relpath(texts.default_out_dir(), str(texts.APP_DIR))))
        return paths

    def open_folder(self):
        from arcpak.config import open_folder
        os.makedirs(texts.default_out_dir(), exist_ok=True)
        open_folder(texts.default_out_dir())
