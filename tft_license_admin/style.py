"""Giao diện chung của công cụ Admin: stylesheet (dùng lại bộ theme sáng/tối của app TFT Auto Buy + phần bổ sung cho thanh bên và bảng) và
các hàm dựng widget nhỏ dùng ở mọi trang."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
)

from ui import theme

ID_ROLE = Qt.ItemDataRole.UserRole


def stylesheet(p: theme.Palette) -> str:
    return theme.stylesheet(p) + f"""
QFrame#sidebar {{ background: {p.surface}; border-right: 1px solid {p.border}; }}
QLabel#brand {{ font-size: 13pt; font-weight: 700; }}
QPushButton[nav="true"] {{ text-align: left; padding: 10px 14px; border: none; border-left: 3px solid transparent; border-radius: 6px;
    background: transparent; font-weight: 600; }}
QPushButton[nav="true"]:hover {{ background: {p.surface2}; }}
QPushButton[nav="true"]:checked {{ background: {p.accent_soft}; border-left: 3px solid {p.accent_line}; }}
QFrame#topbar QLabel#pagetitle {{ font-size: 15pt; font-weight: 700; }}
QLabel[stat="value"] {{ font-size: 22pt; font-weight: 700; }}
QLabel[stat="value"][tone="warn"] {{ color: {p.warn}; }}
QLabel[stat="value"][tone="fail"] {{ color: {p.fail}; }}
QLabel[stat="value"][tone="ok"] {{ color: {p.ok}; }}
QTableWidget {{ background: {p.surface}; alternate-background-color: {p.surface2}; border: 1px solid {p.border}; border-radius: 8px;
    gridline-color: transparent; selection-background-color: {p.accent_soft}; selection-color: {p.text}; outline: 0; }}
QTableWidget::item {{ padding: 4px 8px; }}
QTableWidget:focus {{ border: 2px solid {p.accent_line}; }}
QHeaderView::section {{ background: {p.surface2}; color: {p.text}; border: none; border-bottom: 1px solid {p.border}; padding: 6px 8px; font-weight: 700; }}
QTabWidget::pane {{ border: 1px solid {p.border}; border-radius: 8px; background: {p.surface}; top: -1px; }}
QTabBar::tab {{ padding: 8px 16px; min-width: 70px; border-top-left-radius: 8px; border-top-right-radius: 8px; }}
QDateTimeEdit, QDoubleSpinBox {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 8px; padding: 4px 8px; }}
QRadioButton {{ spacing: 8px; padding: 3px 0; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 9px; border: 2px solid {p.muted}; background: {p.surface}; }}
QRadioButton::indicator:hover {{ border-color: {p.accent_line}; }}
QRadioButton::indicator:checked {{ border: 2px solid {p.accent_line}; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 {p.accent_line}, stop:0.45 {p.accent_line}, stop:0.55 {p.surface}, stop:1 {p.surface}); }}
QRadioButton::indicator:disabled {{ border-color: {p.border}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; }}
QScrollBar::handle:horizontal {{ background: {p.border}; border-radius: 5px; min-width: 30px; }}
QStatusBar {{ background: {p.surface}; border-top: 1px solid {p.border}; }}
QPlainTextEdit#keybox {{ font-family: Consolas; font-size: 10pt; }}
"""


def tone_color(p: theme.Palette, tone: str) -> str | None:
    return {"ok": p.ok, "warn": p.warn, "fail": p.fail, "muted": p.muted}.get(tone)


def card() -> QFrame:
    frame = QFrame()
    frame.setProperty("card", True)
    return frame


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("heading")
    return label


def muted(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setProperty("muted", True)
    label.setWordWrap(True)
    return label


def button(text: str, primary: bool = False, small: bool = False, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setProperty("primary", True)
    if small:
        b.setProperty("small", True)
    if tip:
        b.setToolTip(tip)
    return b


def chip(text: str, tone: str = "") -> QLabel:
    label = QLabel(text)
    label.setProperty("chip", True)
    if tone:
        label.setProperty("tone", tone)
    return label


def make_table(headers: list[str], stretch: int | None = None) -> QTableWidget:
    """Mọi cột vừa khít nội dung, riêng cột `stretch` (mặc định cột cuối) co giãn lấp chỗ trống và cắt chữ dài bằng …"""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setMinimumSectionSize(40)
    header.setHighlightSections(False)
    stretch = len(headers) - 1 if stretch is None else stretch
    for col in range(len(headers)):
        header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch if col == stretch else QHeaderView.ResizeMode.ResizeToContents)
    return table


def fill_table(table: QTableWidget, rows: list[list], ids: list[int], palette: theme.Palette) -> None:
    """Mỗi ô là chuỗi, (chuỗi, tone) hoặc (chuỗi, tone, chú thích); id của dòng nằm ở ô đầu (ID_ROLE). Giữ dòng đang chọn nếu còn."""
    keep = selected_id(table)
    table.setUpdatesEnabled(False)
    table.setRowCount(len(rows))
    for r, (cells, row_id) in enumerate(zip(rows, ids, strict=True)):
        for c, cell in enumerate(cells):
            text, tone, *tip = cell if isinstance(cell, tuple) else (cell, "")
            item = QTableWidgetItem(str(text))
            item.setToolTip(str(tip[0] if tip else text))
            color = tone_color(palette, tone)
            if color:
                item.setForeground(QBrush(QColor(color)))
            if c == 0:
                item.setData(ID_ROLE, row_id)
            table.setItem(r, c, item)
    if keep is not None:
        select_id(table, keep)
    table.setUpdatesEnabled(True)


def selected_id(table: QTableWidget) -> int | None:
    rows = table.selectionModel().selectedRows() if table.selectionModel() else []
    if not rows:
        return None
    item = table.item(rows[0].row(), 0)
    return item.data(ID_ROLE) if item else None


def select_id(table: QTableWidget, row_id: int) -> bool:
    for r in range(table.rowCount()):
        item = table.item(r, 0)
        if item and item.data(ID_ROLE) == row_id:
            table.selectRow(r)
            return True
    return False
