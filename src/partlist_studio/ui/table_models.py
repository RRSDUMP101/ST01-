"""Qt table models for parts, stock items and the material check result."""

from __future__ import annotations

from collections import Counter

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import QComboBox, QStyledItemDelegate

from ..core.dwg_io import MATERIAL_CHOICES, set_part_material, set_part_thickness
from ..core.models import (COLUMN_KEYS, COLUMN_LABELS, COMMON_THICKNESS, NUMERIC_COLUMNS, PROCESSES, STATUSES, UNITS,
                           Part, PartList, to_number)
from ..core.shelf import Clash, key_of
from ..core.smart_search import Matcher, matcher_for
from ..core.stock import STOCK_KEYS, STOCK_LABELS, STOCK_NUMERIC, REQUIREMENT_HEADERS, RequirementLine, StockItem, \
    StockList, requirement_row
from . import photos, theme


def _display(value) -> str:
    if isinstance(value, float):
        return f"{value:,.3f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def validate_part(part: Part, duplicates: set[str]) -> tuple[str, str]:
    """(level, message) - level is "error", "warn" or ""."""
    if not part.part_no and not part.name:
        return "error", "ไม่มีรหัสหรือชื่อชิ้นส่วน"
    if part.qty <= 0:
        return "error", "จำนวนต้องมากกว่า 0"
    if part.part_no and part.part_no in duplicates:
        return "warn", "รหัสชิ้นส่วนซ้ำ"
    if part.outline and not part.thickness:
        return "warn", "ยังไม่ระบุความหนา (คำนวณน้ำหนักไม่ได้) – ใส่ในช่อง หนา (mm) หรือปุ่ม ปรับความหนา"
    if not part.material:
        return "warn", "ยังไม่ระบุวัสดุ"
    return "", ""


def qty_tooltip(part: Part) -> str:
    """Where the quantity came from: 'จำนวนจากแบบ: แบบ (ป้ายที่ชิ้นงาน): “16 ชิ้น”'."""
    text = f"จำนวนจากแบบ: {part.qty_source}"
    if part.drawing_qty and part.drawing_qty != part.qty:
        text += f"\nในแบบ {part.drawing_qty:g} · ใน Part List {part.qty:g}"
    return text


def thumbnail(path: str, size: int = 26) -> QPixmap | None:
    """Small picture of a part (kept by photos.py)."""
    return photos.pixmap(path, size * 2, size)


class PartTableModel(QAbstractTableModel):
    def __init__(self, partlist: PartList, parent=None):
        super().__init__(parent)
        self.partlist = partlist
        self.densities: dict[str, float] | None = None  # kg/dm3 by material, to weigh a part again
        self._dups: set[str] = set()
        self.modelReset.connect(self._refresh_dups)
        self.dataChanged.connect(self._refresh_dups)
        self.rowsInserted.connect(self._refresh_dups)
        self.rowsRemoved.connect(self._refresh_dups)

    def _refresh_dups(self, *args):
        counts = Counter(p.part_no for p in self.partlist.parts if p.part_no)
        self._dups = {k for k, v in counts.items() if v > 1}

    def set_partlist(self, partlist: PartList) -> None:
        self.beginResetModel()
        self.partlist = partlist
        self.endResetModel()

    def issues(self) -> list[tuple[int, str, str]]:
        self._refresh_dups()
        out = []
        for row, part in enumerate(self.partlist.parts):
            level, msg = validate_part(part, self._dups)
            if level:
                out.append((row, level, msg))
        return out

    # Qt API --------------------------------------------------------------
    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.partlist.parts)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(COLUMN_KEYS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole:
            return COLUMN_LABELS[COLUMN_KEYS[section]] if orientation == Qt.Horizontal else str(section + 1)
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        part = self.partlist.parts[index.row()]
        key = COLUMN_KEYS[index.column()]
        value = part.get(key)
        if role in (Qt.DisplayRole, Qt.EditRole):
            if role == Qt.DisplayRole and key in NUMERIC_COLUMNS:
                return _display(value) if (value or key == "qty") else ""
            return value
        if role == Qt.TextAlignmentRole and key in NUMERIC_COLUMNS | {"item_no", "unit"}:
            return int(Qt.AlignCenter)
        if role == Qt.DecorationRole and key == "name" and part.image:
            return thumbnail(part.image)
        if role == Qt.ToolTipRole and key == "name" and part.image:
            return f"<b>{part.name}</b><br>{photos.tip(part.image, 320)}"
        if role == Qt.ForegroundRole and key == "status":
            return theme.status_color(value)
        if role == Qt.FontRole and key == "status":
            font = QFont()
            font.setBold(True)
            return font
        level, msg = validate_part(part, self._dups)
        if role == Qt.BackgroundRole and level:
            return theme.ERROR_BG if level == "error" else theme.WARN_BG
        if role == Qt.ToolTipRole:
            if msg:
                return msg
            if key == "qty" and part.qty_source:
                return qty_tooltip(part)
            if key == "material" and part.material_source:
                return f"วัสดุจาก {part.material_source} – ดับเบิลคลิกเพื่อเลือกวัสดุอื่น"
            return value if key == "remark" else None
        return None

    def flags(self, index):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        if role != Qt.EditRole or not index.isValid():
            return False
        part = self.partlist.parts[index.row()]
        key = COLUMN_KEYS[index.column()]
        if key == "thickness":  # size text and weight follow the thickness
            set_part_thickness(part, to_number(value), self.densities)
        elif key == "material":  # picked by hand: weighed again, and the drawing's value is kept to go back to
            set_part_material(part, str(value), self.densities)
        else:
            part.set(key, value)
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), self.columnCount() - 1))
        return True

    def insert_parts(self, row: int, parts: list[Part]) -> None:
        if not parts:
            return
        self.beginInsertRows(QModelIndex(), row, row + len(parts) - 1)
        self.partlist.parts[row:row] = parts
        self.endInsertRows()

    def remove_rows(self, rows: list[int]) -> None:
        for row in sorted(set(rows), reverse=True):
            self.beginRemoveRows(QModelIndex(), row, row)
            del self.partlist.parts[row]
            self.endRemoveRows()

    def refresh(self) -> None:
        self.beginResetModel()
        self.endResetModel()


class SmartFilterProxy(QSortFilterProxyModel):
    """Rows found with the search of the program (core/smart_search.py): words in any order, without dashes."""

    def __init__(self, parent=None, columns: list[int] | None = None):
        super().__init__(parent)
        self.columns = columns  # looked at (None = all)
        self.query = ""
        self.matcher = Matcher("")

    def _fields(self, row: int) -> list[str]:
        model = self.sourceModel()
        columns = self.columns if self.columns is not None else range(model.columnCount())
        return [str(model.index(row, c).data(Qt.DisplayRole) or "") for c in columns]

    def set_query(self, text: str) -> None:
        self.query = (text or "").strip()
        model = self.sourceModel()
        rows = (self._fields(r) for r in range(model.rowCount())) if model is not None else ()
        self.matcher = matcher_for(self.query, rows)
        self.invalidateFilter()

    def setSourceModel(self, model):  # noqa: N802
        super().setSourceModel(model)
        model.modelReset.connect(lambda: self.set_query(self.query) if self.query else None)

    def filterAcceptsRow(self, row, parent):  # noqa: N802
        return not self.matcher or self.matcher(self._fields(row)) > 0


class StockFilterProxy(SmartFilterProxy):
    """The search, and the state of an item on top of it (SHOW)."""

    SHOW = (("", "ทุกรายการ"), ("low", "ขาด / ต่ำกว่า Min"), ("have", "มีของ"), ("minus", "ยอดติดลบ"), ("place", "ยังไม่ตั้งช่องเก็บ"))

    def __init__(self, parent=None, columns: list[int] | None = None, place=None):
        super().__init__(parent, columns)
        self.show = ""
        self.place = place or (lambda item: item.location)

    def set_show(self, show: str) -> None:
        self.show = show
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):  # noqa: N802
        if self.show:
            model = self.sourceModel()
            item = model.stock.items[row]
            if self.show == "low" and not (model.extra(item)["short"] or (item.min_qty and model.extra(item)["free"] < item.min_qty)):
                return False
            if (self.show == "have" and item.on_hand <= 0) or (self.show == "minus" and item.on_hand >= 0) or \
                    (self.show == "place" and (not item.code or self.place(item))):
                return False
        return super().filterAcceptsRow(row, parent)


class PartFilterProxy(SmartFilterProxy):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = ""

    def set_status(self, status: str) -> None:
        self.status = status
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):  # noqa: N802
        model = self.sourceModel()
        if self.status:
            part = model.partlist.parts[row]
            if part.status != self.status:
                return False
        return super().filterAcceptsRow(row, parent)

    def lessThan(self, left, right):  # noqa: N802
        lv, rv = left.data(Qt.EditRole), right.data(Qt.EditRole)
        if COLUMN_KEYS[left.column()] == "item_no":
            try:
                return float(lv or 0) < float(rv or 0)
            except ValueError:
                pass
        if isinstance(lv, (int, float)) and isinstance(rv, (int, float)):
            return lv < rv
        return str(lv) < str(rv)


class ChoiceDelegate(QStyledItemDelegate):
    """Combo box editor for status / process / unit (editable so new values are allowed)."""

    CHOICES = {"status": STATUSES, "process": PROCESSES, "unit": UNITS,
               "thickness": [""] + [f"{v:g}" for v in COMMON_THICKNESS], "material": MATERIAL_CHOICES}

    def createEditor(self, parent, option, index):  # noqa: N802
        key = COLUMN_KEYS[index.column()]
        if key not in self.CHOICES:
            return super().createEditor(parent, option, index)
        combo = QComboBox(parent)
        combo.setEditable(key != "status")
        combo.addItems(self.CHOICES[key])
        return combo

    def setEditorData(self, editor, index):  # noqa: N802
        if isinstance(editor, QComboBox):
            value = index.data(Qt.EditRole)
            editor.setCurrentText("" if value in (0, None) and COLUMN_KEYS[index.column()] == "thickness"
                                  else str(value))
        else:
            super().setEditorData(editor, index)

    def setModelData(self, editor, model, index):  # noqa: N802
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText(), Qt.EditRole)
        else:
            super().setModelData(editor, model, index)


class ComboDelegate(QStyledItemDelegate):
    """An editable combo box with fixed choices for one column (any other text can be typed)."""

    def __init__(self, choices: list[str], parent=None):
        super().__init__(parent)
        self.choices = list(choices)

    def createEditor(self, parent, option, index):  # noqa: N802
        combo = QComboBox(parent)
        combo.setEditable(True)
        combo.addItems(self.choices)
        return combo

    def setEditorData(self, editor, index):  # noqa: N802
        editor.setCurrentText(str(index.data(Qt.EditRole) or ""))

    def setModelData(self, editor, model, index):  # noqa: N802
        model.setData(index, editor.currentText(), Qt.EditRole)


class StockCellDelegate(QStyledItemDelegate):
    """Tells the stock table what a cell showed when typing in it began."""

    def setEditorData(self, editor, index):  # noqa: N802 - Qt API
        super().setEditorData(editor, index)
        model = index.model()
        while hasattr(model, "mapToSource"):
            index = model.mapToSource(index)
            model = index.model()
        model.opened(index)


class StockTableModel(QAbstractTableModel):
    """The stock list, and after its own columns three that are worked out (EXTRA): they cannot be edited."""

    ITEM = Qt.UserRole + 11  # the StockItem of a row
    EXTRA = (("free", "ใช้ได้"), ("short", "ขาด"), ("status", "สถานะ"))

    stale = Signal(object)  # a Clash: the value of the cell moved while it was open, nothing was put in

    def __init__(self, stock: StockList, parent=None):
        super().__init__(parent)
        self.stock = stock
        self.shared = lambda: False  # do other PCs work on the same data?
        self._opened: tuple = ()  # (item, field, value) of the cell that is being typed in
        self.numbers = None  # item → {free, short, status} (MobileService.stock_numbers + what is ordered)

    def extra(self, item: StockItem) -> dict:
        if self.numbers is not None:
            return self.numbers(item)
        return {"free": item.on_hand, "short": 0, "status": ""}

    def numbers_changed(self) -> None:
        if self.stock.items:
            self.dataChanged.emit(self.index(0, len(STOCK_KEYS)), self.index(len(self.stock.items) - 1, self.columnCount() - 1))

    def set_stock(self, stock: StockList) -> None:
        self.beginResetModel()
        self.stock = stock
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.stock.items)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(STOCK_KEYS) + len(self.EXTRA)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole:
            if orientation != Qt.Horizontal:
                return str(section + 1)
            return STOCK_LABELS[STOCK_KEYS[section]] if section < len(STOCK_KEYS) else self.EXTRA[section - len(STOCK_KEYS)][1]
        if role == Qt.ToolTipRole and orientation == Qt.Horizontal and section >= len(STOCK_KEYS):
            return ("คงเหลือ ลบด้วยที่จองให้งานที่เปิดอยู่", "จำนวนที่งานที่เปิดอยู่ยังขาด", "สั่งแล้ว รอรับ = ขาดหรือต่ำกว่า Min แต่สั่งไว้แล้ว"
                    )[section - len(STOCK_KEYS)]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        item: StockItem = self.stock.items[index.row()]
        if role == self.ITEM:
            return item
        if index.column() >= len(STOCK_KEYS):
            return self._extra_data(item, self.EXTRA[index.column() - len(STOCK_KEYS)][0], role)
        key = STOCK_KEYS[index.column()]
        value = item.get(key)
        if role == Qt.DisplayRole:
            return _display(value) if key in STOCK_NUMERIC else value
        if role == Qt.EditRole:
            return value
        if role == Qt.TextAlignmentRole and key in STOCK_NUMERIC | {"unit"}:
            return int(Qt.AlignCenter)
        if role == Qt.BackgroundRole and key == "on_hand" and item.min_qty and item.on_hand < item.min_qty:
            return theme.WARN_BG
        return None

    def _extra_data(self, item: StockItem, key: str, role):
        if role not in (Qt.DisplayRole, Qt.EditRole, Qt.TextAlignmentRole, Qt.ForegroundRole, Qt.FontRole):
            return None
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignCenter)
        if role == Qt.FontRole:
            font = QFont()
            font.setBold(True)
            return font
        value = self.extra(item)[key]
        if role == Qt.ForegroundRole:
            return theme.status_color(value) if key == "status" else theme.status_color("ขาด") if key == "short" and value else None
        if role == Qt.DisplayRole:
            return value if key == "status" else _display(value) if value or key == "free" else ""
        return value

    def flags(self, index):
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        return flags | Qt.ItemIsEditable if index.column() < len(STOCK_KEYS) else flags

    def setData(self, index, value, role=Qt.EditRole):  # noqa: N802
        if role != Qt.EditRole or index.column() >= len(STOCK_KEYS):
            return False
        item, key, opened = self.stock.items[index.row()], STOCK_KEYS[index.column()], self._opened
        self._opened = ()
        if self.shared() and opened and opened[0] is item and opened[1] == key:
            before, now = opened[2], item.get(key)
            item.set(key, value)
            typed = item.get(key)
            if before != now != typed:
                item.set(key, now)
                self.stale.emit(Clash(key_of("item", item.code), key, typed, now, what=f"{item.code} · {STOCK_LABELS[key]}"))
                return False
        else:
            item.set(key, value)
        self.dataChanged.emit(index, index)
        return True

    def opened(self, index) -> None:
        """An editor shows this cell: a balance typed over it is meant for the number that is in it now."""
        self._opened = (self.stock.items[index.row()], STOCK_KEYS[index.column()], self.data(index, Qt.EditRole))

    def add_item(self) -> None:
        row = len(self.stock.items)
        self.beginInsertRows(QModelIndex(), row, row)
        self.stock.items.append(StockItem())
        self.endInsertRows()

    def remove_rows(self, rows: list[int]) -> None:
        for row in sorted(set(rows), reverse=True):
            self.beginRemoveRows(QModelIndex(), row, row)
            del self.stock.items[row]
            self.endRemoveRows()


class RequirementModel(QAbstractTableModel):
    STATUS_COL = REQUIREMENT_HEADERS.index("สถานะ")
    METHOD_COL = REQUIREMENT_HEADERS.index("การจับคู่")
    NUM_COLS = {3, 4, 5, 6, 7, 9}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines: list[RequirementLine] = []
        self.rows: list[list] = []

    def set_lines(self, lines: list[RequirementLine]) -> None:
        self.beginResetModel()
        self.lines = lines
        self.rows = [requirement_row(line) for line in lines]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(REQUIREMENT_HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return REQUIREMENT_HEADERS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        value = self.rows[index.row()][index.column()]
        status = self.lines[index.row()].status
        if role == Qt.DisplayRole:
            return _display(value)
        if role == Qt.TextAlignmentRole and index.column() in self.NUM_COLS:
            return int(Qt.AlignCenter)
        if role == Qt.ForegroundRole and index.column() == self.STATUS_COL:
            return theme.status_color(status)
        if role == Qt.ForegroundRole and index.column() == self.METHOD_COL and value:
            return theme.status_color(str(value))
        if role == Qt.FontRole and index.column() in (self.STATUS_COL, 9):
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.BackgroundRole and status in ("ขาด", "ไม่พบในสต็อก"):
            return QColor("#FFF4F4") if status == "ขาด" else QColor("#F6F2FF")
        return None
