import ctypes
import getpass
import json
import math
import re
import os
import queue
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, QPoint, QPointF, QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen, QPolygonF, QShortcut, QKeySequence,
                           QTextLayout, QTextOption)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QSlider, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate,
    QSystemTrayIcon, QVBoxLayout, QWidget)

from agent_sources import (AgentCatalog, DATA_SOURCES, FORMATS, data_path,
                           default_data_directories, local_progress, validate_custom)
from monitor import brief
from progress_copy import ai_options, local_options
from summary_api import endpoint, get_key, set_key, summarize
from youyou import Youyou


NAME = "柚柚桌宠"
DEFAULT_BASE = "https://api.deepseek.com"
DIRECTORY_KEYS = {key: "home" if key == "deepseek" else f"directories/{key}"
                  for key, _, _, _, _ in DATA_SOURCES}
PET_ORIGIN = QPoint(0, 2)
BUBBLE_WIDTH = 226
HALO = 34
STYLE = """
QDialog, QMenu { background: #fff3e2; color: #4a3029; }
QLabel, QCheckBox { color: #4a3029; }
QLabel#hint { color: #785c4c; }
QLabel#heading { font-size: 14px; font-weight: bold; color: #703e29; }
QFrame#sidebar { background: #f8e5ce; border-radius: 10px; }
QFrame#sidebar QPushButton { background: transparent; color: #69412d; padding: 11px 12px;
  text-align: left; border: none; border-radius: 7px; }
QFrame#sidebar QPushButton:hover { background: #f0d5b7; }
QFrame#sidebar QPushButton:checked { background: #915335; color: #fffaf1; }
QLabel#percent { color: #914725; }
QSlider::groove:horizontal { height: 6px; border-radius: 3px; background: #ead2b7; }
QSlider::sub-page:horizontal { border-radius: 3px; background: #c6733c; }
QSlider::handle:horizontal { background: #fffaf1; border: 3px solid #ac572b;
  width: 12px; margin: -6px 0; border-radius: 9px; }
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:pressed { background: #fbd0a1; }
QSlider::handle:horizontal:focus { border-color: #843f20; }
QComboBox, QLineEdit, QListWidget { background: #fffbf5; color: #4a3029; border: 1px solid #d6b99c;
  border-radius: 8px; padding: 6px 9px; selection-background-color: #955337; selection-color: white; }
QLineEdit:focus, QListWidget:focus { border-color: #a65f39; }
QListWidget { padding: 4px; }
QPushButton { background: #f4dfc6; color: #69412d; border: 0; border-radius: 6px; padding: 6px 12px; }
QPushButton:hover { background: #ebccaa; }
QPushButton:pressed { background: #e1bd97; }
QDialog QPushButton:focus { border: 1px solid #9b5d3c; }
QMenu { padding: 5px; border: 1px solid #c8a483; }
QMenu::item { padding: 7px 18px; border-radius: 5px; }
QMenu::item:selected { background: #f1d6b8; color: #593522; }
QMenu::separator { height: 1px; background: #e3c9ae; margin: 4px 9px; }
QScrollBar:vertical { width: 9px; background: #fffbf5; margin: 4px 1px; }
QScrollBar::handle:vertical { background: #cfb093; min-height: 24px; border-radius: 3px; }
QScrollBar::handle:vertical:hover { background: #af8768; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollArea#taskStack, QWidget#taskViewport, QWidget#taskCards { background: transparent; border: 0; }
QScrollBar#taskScroll { background: transparent; }
"""
CARD_STYLE = """
QFrame#bubble { background: #fff0d9; border: 1px solid #c78e5d; border-radius: 14px; }
QFrame#bubble[done="true"] { background: #eff6df; border-color: #749361; }
QFrame#bubble[done="true"] QPushButton#project, QFrame#bubble[done="true"] QLabel#summarySource {
  background: #d9e9c3; color: #355936; }
QFrame#bubble[done="true"] QLabel#activity { color: #2f432c; }
QLabel#status { font-size: 11px; font-weight: bold; }
QLabel#summarySource { font-size: 10px; color: #775944; background: #f4dfc6;
  border-radius: 4px; padding: 1px 4px; }
QLabel#activity { font-size: 13px; color: #4a3029; }
QLabel#age { font-size: 10px; color: #775944; }
QPushButton#icon { font-size: 14px; background: transparent; padding: 0; color: #79563f; }
QPushButton#icon:hover, QPushButton#project:hover { background: #efd3b6; }
QPushButton#project { font-size: 11px; font-weight: bold; padding: 1px 4px;
  color: #77452f; text-align: left; background: #f4dfc6; }
"""

PRIMARY_BUTTON_STYLE = """
QPushButton { background: #88482f; color: #fffaf1; font-weight: bold; }
QPushButton:hover { background: #743c29; }
QPushButton:pressed { background: #603022; }
QPushButton:disabled { background: #e9dacb; color: #846e60; }
"""


def label(text="", name=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(name)
    widget.setAttribute(Qt.WA_TransparentForMouseEvents)
    return widget


def button(text, tip, callback, name=""):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.setToolTip(tip)
    widget.setAccessibleName(tip)
    widget.setCursor(Qt.PointingHandCursor)
    widget.clicked.connect(callback)
    return widget


def age(stamp):
    seconds = max(0, int(time.time() - stamp))
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 86400:
        return f"{seconds // 3600} 小时前"
    return f"{seconds // 86400} 天前"


class SessionRow(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, max(54, 2 * option.fontMetrics.height() + 16))

    def paint(self, painter, option, index):
        project, phase, summary, suffix = index.data(Qt.UserRole + 1)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect.adjusted(2, 1, -2, -1)
        selected = bool(option.state & QStyle.State_Selected)
        if selected or option.state & QStyle.State_MouseOver:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#f4dbc0" if selected else "#fcf0df"))
            painter.drawRoundedRect(rect, 7, 7)
        rect.adjust(10, 5, -10, -5)
        top = rect.adjusted(0, 0, 0, 0)
        top.setHeight(rect.height() // 2)
        lower = rect.adjusted(0, top.height(), 0, 0)
        flags = Qt.AlignVCenter | Qt.AlignLeft
        painter.setFont(option.font)
        painter.setPen(QColor("#805a42"))
        for area, value in ((top, phase), (lower, suffix)):
            if value:
                painter.drawText(area, Qt.AlignVCenter | Qt.AlignRight, value)
                area.adjust(0, 0, -option.fontMetrics.horizontalAdvance(value) - 14, 0)
        title_font = QFont(option.font)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#4a3029"))
        painter.drawText(top, flags, QFontMetrics(title_font).elidedText(project, Qt.ElideRight, top.width()))
        painter.setFont(option.font)
        painter.setPen(QColor("#6c5141"))
        painter.drawText(lower, flags, option.fontMetrics.elidedText(summary, Qt.ElideRight, lower.width()))
        painter.restore()


class Picker(QDialog):
    def __init__(self, pet):
        super().__init__(pet)
        self.pet = pet
        self.setWindowTitle("选择监控项目")
        self.resize(475, 410)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 12)
        layout.setSpacing(10)
        self.search = QLineEdit(placeholderText="搜索项目、会话或目录")
        self.items = QListWidget()
        self.items.setItemDelegate(SessionRow(self.items))
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setMouseTracking(True)
        layout.addWidget(self.search)
        layout.addWidget(self.items)
        self.ok = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok.button(QDialogButtonBox.Ok).setText("监控此项")
        self.ok.button(QDialogButtonBox.Ok).setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.ok.button(QDialogButtonBox.Cancel).setText("取消")
        layout.addWidget(self.ok)
        self.ok.accepted.connect(self.choose)
        self.ok.rejected.connect(self.reject)
        self.items.itemDoubleClicked.connect(self.choose)
        self.search.textChanged.connect(self.refresh)
        self.signature = None
        self.refresh()

    def refresh(self):
        query = self.search.text().strip().casefold()
        now = time.time()
        rows = [(s.id, (f"{s.agent} · {s.project}", s.display_phase(now), s.label, s.id[-8:]),
                 s.cwd + "\n" + s.label) for s in self.pet.rows
                if query in (s.agent + s.cwd + s.label + s.id).casefold()]
        if not query:
            rows.insert(0, ("", ("自动跟随", "", "显示所有正在工作的会话", ""), ""))
        if self.signature == rows:
            return
        previous = self.items.currentItem()
        selected = previous.data(Qt.UserRole) if previous else self.pet.selected
        self.signature = rows
        self.items.clear()
        for sid, fields, tooltip in rows:
            item = QListWidgetItem(" · ".join(filter(None, fields)))
            item.setData(Qt.UserRole, sid)
            item.setData(Qt.UserRole + 1, fields)
            item.setToolTip(tooltip)
            self.items.addItem(item)
            if sid == selected:
                self.items.setCurrentItem(item)
        if self.items.currentRow() < 0 and rows:
            self.items.setCurrentRow(0)
        self.ok.button(QDialogButtonBox.Ok).setEnabled(bool(rows))

    def choose(self, *_):
        item = self.items.currentItem()
        if item:
            self.pet.select(item.data(Qt.UserRole))
            self.accept()


SIZE_RANGES = ((0, 150), (85, 150))


class Settings(QDialog):
    def __init__(self, pet):
        super().__init__(pet)
        self.pet = pet
        self.setWindowTitle("桌宠设置")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFixedSize(674, 290)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 12, 18, 12)
        layout.setSpacing(18)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(118)
        nav_box = QVBoxLayout(sidebar)
        nav_box.setContentsMargins(6, 6, 6, 6)
        nav_box.setSpacing(4)
        self.nav = QButtonGroup(self)
        layout.addWidget(sidebar)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 4, 0, 2)
        body.setSpacing(10)
        layout.addWidget(content)
        self.pages = []
        self.enabled = QCheckBox("使用 API 生成简短进展")
        self.enabled.setChecked(pet.api_enabled)
        header_actions = (
            button("恢复默认", "桌宠和气泡均恢复为 100%", self.reset_sizes),
            button("重置内置目录", "内置 Agent 使用默认目录", self.restore_defaults),
            self.enabled,
        )
        for index, (title, build) in enumerate((("外观大小", self.appearance), ("数据目录", self.directories),
                                                ("API 摘要", self.api))):
            item = QPushButton(title, checkable=True, autoDefault=False)
            item.setCursor(Qt.PointingHandCursor)
            self.nav.addButton(item, index)
            nav_box.addWidget(item)
            page = QWidget()
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(10)
            heading = QHBoxLayout()
            heading.addWidget(label("Agent 数据目录" if index == 1 else title, "heading"))
            heading.addStretch()
            heading.addWidget(header_actions[index])
            box.addLayout(heading)
            build(box)
            body.addWidget(page)
            self.pages.append(page)
        nav_box.addStretch()
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("保存")
        self.buttons.button(QDialogButtonBox.Save).setStyleSheet(PRIMARY_BUTTON_STYLE)
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        self.footer = QWidget()
        actions = QHBoxLayout(self.footer)
        actions.setContentsMargins(0, 0, 0, 0)
        self.add_agent = button("＋ 添加 Agent", "添加自定义 Agent", lambda: self.add_source())
        self.test_api = button("测试连接", "使用示例任务测试连接", self.test_connection)
        actions.addWidget(self.add_agent)
        actions.addWidget(self.test_api)
        actions.addStretch()
        actions.addWidget(self.buttons)
        body.addWidget(self.footer)
        self.nav.idClicked.connect(self.show_page)
        self.show_page(0)

    def show_page(self, index):
        self.nav.button(index).setChecked(True)
        for i, page in enumerate(self.pages):
            page.setVisible(i == index)
        self.footer.setVisible(index != 0)
        self.add_agent.setVisible(index == 1)
        self.test_api.setVisible(index == 2)

    def appearance(self, box):
        box.setSpacing(10)
        box.addStretch()
        self.scales = []
        for title, limits, current in zip(("桌宠大小", "气泡大小"), SIZE_RANGES, self.pet.sizes):
            group = QVBoxLayout()
            group.setSpacing(4)
            heading = QHBoxLayout()
            heading.addWidget(label(title))
            heading.addStretch()
            value = label("", "percent")
            heading.addWidget(value)
            group.addLayout(heading)
            slider = QSlider(Qt.Horizontal)
            slider.setAccessibleName(title)
            slider.setRange(*limits)
            slider.setFixedHeight(26)
            slider.setCursor(Qt.PointingHandCursor)
            slider.setValue(current)
            self.scales.append(slider)
            group.addWidget(slider)
            ends = QHBoxLayout()
            ends.addWidget(label("无" if not limits[0] else f"{limits[0]}%", "hint"))
            ends.addStretch()
            ends.addWidget(label(f"{limits[1]}%", "hint"))
            group.addLayout(ends)
            box.addLayout(group)
            box.addStretch()
            value.setText(f"{current}%" if current else "无")
            slider.valueChanged.connect(lambda n, out=value: out.setText(f"{n}%" if n else "无"))
            slider.valueChanged.connect(self.resize_pet)
        box.addWidget(label("拖动即生效并自动保存。将桌宠调到「无」可只显示气泡。", "hint"))

    def resize_pet(self):
        self.pet.apply_sizes(*(slider.value() for slider in self.scales))

    def reset_sizes(self):
        for slider in self.scales:
            slider.setValue(100)

    def directories(self, box):
        box.addWidget(label("内置 Agent 留空使用默认值。自定义 Agent 请选日志格式和对应目录。", "hint"))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QLineEdit, QComboBox, QPushButton { padding-top: 4px; padding-bottom: 4px; }")
        panel = QWidget()
        self.sources = QVBoxLayout(panel)
        self.sources.setContentsMargins(0, 0, 12, 0)
        self.sources.setSpacing(4)
        self.sources.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(panel)
        box.addWidget(self.scroll, 1)
        self.fields, self.custom = {}, {}
        for key, _, name, _, _ in DATA_SOURCES:
            row = QHBoxLayout()
            title = label(name)
            title.setFixedWidth(139)
            row.addWidget(title)
            self.fields[key] = self.directory_field(row, self.pet.directory_overrides[key],
                                                     str(self.pet.directory_defaults[key]))
            self.sources.addLayout(row)
        for entry in self.pet.custom:
            self.add_source(*entry)

    def directory_field(self, row, value, placeholder):
        field = QLineEdit(value, placeholderText=placeholder)
        field.setMinimumWidth(100)
        field.setCursorPosition(0)
        row.addWidget(field, 1)
        def browse():
            start = field.text().strip() or placeholder
            picked = QFileDialog.getExistingDirectory(self, "选择 Agent 数据目录",
                                                      os.path.expandvars(os.path.expanduser(start)))
            if picked:
                field.setText(str(Path(picked)))
        row.addWidget(button("浏览", "选择数据目录", browse))
        return field

    def add_source(self, name="", kind="jsonl", directory=""):
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.setContentsMargins(0, 6, 0, 6)
        row = QHBoxLayout()
        title = QLineEdit(name, placeholderText="Agent 名称")
        row.addWidget(title, 1)
        formats = QComboBox()
        for key, text in FORMATS.items():
            formats.addItem(text, key)
        formats.setCurrentIndex(formats.findData(kind))
        row.addWidget(formats)
        def remove():
            del self.custom[panel]
            panel.deleteLater()
        row.addWidget(button("移除", "移除此配置，保留磁盘上的文件", remove))
        box.addLayout(row)
        path_row = QHBoxLayout()
        field = self.directory_field(path_row, directory, "")
        field.setPlaceholderText("数据根目录")
        box.addLayout(path_row)
        hint = label('每个会话一个文件，每行一条记录，如 {"status":"running","message":"整理报表"}', "hint")
        hint.setWordWrap(True)
        hint.setVisible(kind == "jsonl")
        formats.currentIndexChanged.connect(lambda: hint.setVisible(formats.currentData() == "jsonl"))
        box.addWidget(hint)
        self.sources.addWidget(panel)
        self.custom[panel] = (title, formats, field)
        if not name:
            title.setFocus()
            QTimer.singleShot(50, panel, lambda: self.scroll.ensureWidgetVisible(panel))

    def restore_defaults(self):
        for field in self.fields.values():
            field.clear()

    def api(self, box):
        pet = self.pet
        form = QFormLayout()
        form.setVerticalSpacing(10)
        box.addLayout(form)
        hint = label("适用于所有已接入的 Agent。启用后，可见气泡对应会话的任务要求、公开进展摘录、"
                     "计划和近期操作摘要会发送至下方地址。", "hint")
        hint.setWordWrap(True)
        form.addRow(hint)
        self.base = QLineEdit(pet.base)
        self.model = QLineEdit(pet.model, placeholderText="服务商提供的模型名称")
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setPlaceholderText("填写新密钥，本机免鉴权服务可留空")
        self.base.textChanged.connect(self.load_key)
        self.load_key()
        form.addRow("API 基础地址", self.base)
        form.addRow("模型", self.model)
        form.addRow("API Key", self.secret)
        note = label("密钥按地址保存在 Windows 凭据管理器中。", "hint")
        form.addRow(note)

    def load_key(self):
        try:
            self.secret.setText(get_key(self.base.text()))
        except Exception:
            self.secret.clear()
        self.secret.setModified(False)

    def save(self):
        overrides = {key: field.text().strip() for key, field in self.fields.items()}
        custom = [(title.text().strip(), fmt.currentData(), field.text().strip())
                  for title, fmt, field in self.custom.values()]
        try:
            validate_custom(custom)
            self.pet.resolve_directories(overrides)
        except (ValueError, OSError, RuntimeError) as exc:
            self.show_page(1)
            QMessageBox.warning(self, NAME, str(exc))
            return
        base, model = self.base.text().strip(), self.model.text().strip()
        try:
            if self.enabled.isChecked() or self.secret.isModified():
                endpoint(base)
            if self.enabled.isChecked() and not model:
                raise ValueError("请填写摘要模型名称。")
            if self.secret.isModified():
                set_key(base, self.secret.text().strip())
            if (overrides, custom) != (self.pet.directory_overrides, self.pet.custom):
                self.pet.configure_directories(overrides, custom)
            self.pet.configure(self.enabled.isChecked(), base, model, self.secret.isModified())
            self.pet.settings.sync()
            if self.pet.settings.status() != QSettings.NoError:
                raise OSError("Windows 设置写入失败。")
        except Exception as exc:
            QMessageBox.warning(self, NAME, str(exc))
            return
        self.accept()

    def test_connection(self):
        base, model = self.base.text().strip(), self.model.text().strip()
        try:
            endpoint(base)
            if not model:
                raise ValueError("请填写摘要模型名称。")
            if self.secret.isModified():
                set_key(base, self.secret.text().strip())
                self.secret.setModified(False)
            direct = base == self.pet.settings.value("api/directBase", "")
            disable_thinking = self.pet.settings.value("api/disableThinkingFor") == [base, model]
            sample = {"状态": "进行中", "本轮用户要求": "测试 API 摘要连接", "当前记录": "正在验证模型摘要返回"}
            reply = summarize(base, model, sample, direct=direct, disable_thinking=disable_thinking)
        except Exception as exc:
            QMessageBox.warning(self, NAME, "连接测试失败：\n" + str(exc))
            return
        QMessageBox.information(self, NAME, "连接测试成功，模型返回摘要：\n" + reply)


class TaskCard(QFrame):
    def __init__(self, pet, key):
        super().__init__(pet.card_panel, objectName="bubble")
        self.pet = pet
        self.turn = 0
        self.api_scope = self.api_token = self.summary_token = None
        self.summary = self.api_error = ""
        self.next_request = self.summary_at = 0
        self.done = None
        box = QVBoxLayout(self)
        self.header = QHBoxLayout()
        self.status = label("", "status")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.header.addWidget(self.status, 1)
        self.summary_source = label("", "summarySource")
        self.summary_source.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.summary_source.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.header.addWidget(self.summary_source)
        more = button("···", "更多操作", lambda: pet.menu.popup(more.mapToGlobal(QPoint(0, more.height()))), "icon")
        close = button("×", "收起进展气泡", lambda: pet.dismiss(key), "icon")
        self.header_buttons = (more, close)
        self.header.addWidget(more)
        self.header.addWidget(close)
        box.addLayout(self.header)
        self.activity = label("", "activity")
        self.last_body_layout = None
        box.addWidget(self.activity, 1)
        footer = QHBoxLayout()
        self.project = button("选择项目 ▾", "选择监控的项目或会话", pet.pick, "project")
        footer.addWidget(self.project)
        footer.addStretch()
        self.age_label = label("", "age")
        footer.addWidget(self.age_label)
        box.addLayout(footer)

    def scale(self, percent):
        ratio = percent / 100
        def px(value):
            return round(value * ratio)
        self.setFixedWidth(px(BUBBLE_WIDTH))
        self.layout().setContentsMargins(px(11), px(6), px(9), px(7))
        self.layout().setSpacing(px(3))
        self.header.setSpacing(px(4))
        for item, width in zip(self.header_buttons, (22, 18)):
            item.setFixedSize(px(width), px(17))
        self.setStyleSheet(re.sub(r"([0-9]+)px", lambda m: f"{px(int(m[1]))}px", CARD_STYLE))
        self.last_body_layout = None

    def wrap_activity(self, body, width):
        flow = QTextLayout(body, self.activity.font(), self.activity)
        options = QTextOption()
        options.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        flow.setTextOption(options)
        encoded = body.encode("utf-16-le")
        lines = []
        flow.beginLayout()
        while len(lines) <= 3:
            line = flow.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start = line.textStart() * 2
            end = start + line.textLength() * 2
            lines.append(encoded[start:end].decode("utf-16-le").rstrip())
        flow.endLayout()
        return lines if len(lines) <= 3 else []

    def fit_activity(self, ai, local):
        self.activity.ensurePolished()
        margins = self.layout().contentsMargins()
        width = self.width() - margins.left() - margins.right() - 2
        key = (ai, local, width, self.activity.font().toString(), self.activity.logicalDpiY())
        if self.last_body_layout == key:
            return self.showing_ai
        self.last_body_layout = key
        for candidates, is_ai in ((ai, True), (local, False)):
            for body in candidates:
                lines = self.wrap_activity(body, width)
                if lines:
                    self.showing_ai = is_ai
                    self.set_activity(lines)
                    return is_ai
        self.showing_ai = False
        self.set_activity(["请查看任务详情。"])
        return False

    def set_activity(self, lines):
        self.activity.setText("\n".join(lines))
        self.layout().activate()
        height = self.layout().sizeHint().height()
        self.setFixedHeight(height)

    def render_header(self, agent, phase, source, color):
        badge = {"AI 摘要": "AI", "近期 AI 摘要": "AI",
                 "本地进展": "本地", "正在生成": "生成中"}.get(source, "")
        self.summary_source.setText(badge)
        self.summary_source.setToolTip(source)
        self.summary_source.setAccessibleName(source)
        self.summary_source.setVisible(bool(badge))
        suffix = f" · {phase}" if agent else phase
        marker = "✓ " if self.done else "● "
        status = marker + agent + suffix
        self.status.setAccessibleName(status)
        if agent:
            self.status.ensurePolished()
            self.summary_source.ensurePolished()
            metrics = self.status.fontMetrics()
            margins = self.layout().contentsMargins()
            width = self.width() - margins.left() - margins.right() - 2
            width -= sum(button.width() for button in self.header_buttons)
            width -= self.header.spacing() * (len(self.header_buttons) + bool(badge))
            if badge:
                width -= self.summary_source.sizeHint().width()
            agent_width = max(0, width - metrics.horizontalAdvance(marker + suffix))
            shown_agent = metrics.elidedText(agent, Qt.ElideRight, agent_width)
            status = marker + (shown_agent + suffix if shown_agent else phase)
        self.status.setText(status)
        if self.status.styleSheet() != "color:" + color:
            self.status.setStyleSheet("color:" + color)

    def render(self, row, now):
        pet = self.pet
        self.turn = row.turn if row else 0
        clock = time.monotonic()
        phase, body, project, foot = "连接中", "正在读取本地 Agent 会话…", "选择项目", ""
        tip = pet.problem
        source, candidate_summary = "", ""
        api_allowed = row and pet.api_enabled
        scope = (pet.generation, row.id, row.turn, row.display_phase(now)) if api_allowed else None
        if scope != self.api_scope:
            self.api_scope, self.api_token, self.summary_token = scope, None, None
            self.summary, self.api_error = "", ""
        if row:
            phase, body, project = row.display_phase(now), local_progress(row, now), row.project
            foot = " · ".join(x for x in (row.progress, age(row.stamp)) if x)
            if scope and phase != "空闲" and pet.stack_open and pet.isVisible():
                facts = row.summary_context(now)
                token = (scope, tuple(facts.items()))
                if (not pet.requesting and clock >= self.next_request
                        and (token != self.api_token or self.api_error)):
                    self.api_token = token
                    self.next_request = clock + 15
                    pet.ask_api(token, facts)
                # Keep a fresh summary during tool bursts and slow requests in the same turn.
                show_summary = bool(self.summary and
                                    (self.summary_token == token or clock - self.summary_at < 30))
                if show_summary:
                    candidate_summary = self.summary
                    source = "AI 摘要" if self.summary_token == token else "近期 AI 摘要"
                else:
                    source = "本地进展" if self.api_error else "正在生成"
            tip = "\n".join(brief(x, 75) for x in (row.cwd, pet.problem, self.api_error) if x)
            if self.api_error and not candidate_summary:
                foot = "本地摘要 · " + age(row.stamp)
            if row.agent == "Claude Code" and row.request and body != row.request:
                goal = brief(row.request, 22)
                if goal not in body:
                    body = f"{goal}。{body}"
        elif pet.loaded:
            phase = "等待会话"
            body = pet.problem or ("所选会话已移出目录，点下方切换项目。" if pet.selected
                                    else "启动一个 Agent 任务后，进展会显示在这里。")
        color = {"出错": "#a43727", "等待确认": "#895816", "等待答复": "#895816",
                 "暂无新事件": "#756055", "本轮完成": "#346132"}.get(phase, "#98522e")
        done = phase == "本轮完成"
        if self.done != done:
            self.done = done
            self.setProperty("done", done)
            self.scale(self.pet.sizes[1])
        self.age_label.setText(foot)
        self.render_header(row.agent if row else "", phase, source, color)
        showing_ai = self.fit_activity(tuple(ai_options(candidate_summary)), tuple(local_options(row, body, phase)))
        if candidate_summary and not showing_ai:
            self.render_header(row.agent, phase, "本地进展", color)
        self.project.ensurePolished()
        margins = self.layout().contentsMargins()
        footer_space = self.width() - margins.left() - margins.right() - self.age_label.sizeHint().width() - 8
        full_name = project + "  ▾"
        metrics = self.project.fontMetrics()
        chip_width = min(footer_space, metrics.horizontalAdvance(full_name) + 12)
        self.project.setFixedWidth(chip_width)
        name = metrics.elidedText(project, Qt.ElideRight, chip_width - metrics.horizontalAdvance("  ▾") - 10)
        self.project.setText(name + "  ▾")
        self.project.setToolTip((tip + "\n" if tip else "") + "选择监控的项目或会话")


class Pet(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle(NAME)
        self.settings = QSettings("TidePet", "HarnessCompanion")
        self.directory_defaults = default_data_directories()
        self.directory_overrides = {key: str(self.settings.value(pref) or "") for key, pref in DIRECTORY_KEYS.items()}
        self.data_directories = self.resolve_directories(self.directory_overrides)
        try:
            self.custom = [tuple(entry) for entry in json.loads(self.settings.value("customAgents", "[]"))]
            validate_custom(self.custom)
        except (ValueError, TypeError, AttributeError, OSError, RuntimeError):
            self.custom = []
        self.selected = self.settings.value("session", "")
        self.base = self.settings.value("api/base", DEFAULT_BASE)
        self.model = self.settings.value("api/model", "")
        self.api_enabled = self.settings.value("api/enabled", False, type=bool)
        self.mail = queue.Queue()
        self.rows, self.problem = [], ""
        self.agent_catalog = AgentCatalog(self.data_directories, self.custom)
        self.scanning = self.requesting = False
        self.next_scan = 0
        self.generation = 0
        self.loaded = False
        self.picker = self.options = self.drag = None

        self.mascot = Youyou(self)
        self.mascot.move(PET_ORIGIN)
        self.bursts = {}
        self.spark_timer = QTimer(self, interval=16, timerType=Qt.PreciseTimer)
        self.spark_timer.timeout.connect(self.advance_sparks)
        self.last_scan = None
        self.press_pos = None
        self.dragging = False
        self.cards = {}
        self.visible_order = []
        self.dismissed = {}
        self.stack_open = True
        self.stack = QScrollArea(self, objectName="taskStack")
        self.stack.viewport().setObjectName("taskViewport")
        self.stack.verticalScrollBar().setObjectName("taskScroll")
        self.stack.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.stack.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.card_panel = QWidget(objectName="taskCards")
        self.card_layout = QVBoxLayout(self.card_panel)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(6)
        self.stack.setWidget(self.card_panel)
        self.apply_sizes(self.settings.value("size/pet", 100, type=int),
                         self.settings.value("size/bubble", 100, type=int), initial=True)

        self.icon = QIcon(str(Path(__file__).with_name("youyou.ico")))
        self.setWindowIcon(self.icon)
        self.tray = QSystemTrayIcon(self.icon, self)
        self.menu = QMenu(self)
        self.menu.addAction("选择监控项目…", self.pick)
        self.menu.addAction("设置…", self.preferences)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.menu.addAction("隐藏到托盘", self.hide)
        self.menu.addSeparator()
        self.menu.addAction("退出桌宠", self.quit)
        tray_menu = QMenu(self)
        tray_menu.addAction("显示桌宠", self.tray_reveal)
        tray_menu.addActions(self.menu.actions())
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self.tray_click)
        self.tray.show()
        self.setFixedSize(max(HALO, self.mascot.width()) + round(BUBBLE_WIDTH * self.sizes[1] / 100) + HALO,
                          max(148, self.mascot.height()))
        self.shortcut = QShortcut(QKeySequence("Esc"), self, activated=self.hide_bubble)
        screen = QApplication.primaryScreen().availableGeometry()
        pos = self.settings.value("position")
        if not isinstance(pos, QPoint) or not any(
            s.availableGeometry().contains(pos + self.rect().center()) for s in QApplication.screens()):
            pos = QPoint(screen.right() - self.width() - 20, screen.bottom() - self.height() - 18)
        self.move(pos)
        self.timer = QTimer(self, interval=220)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.tick()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.press_pos = event.globalPosition().toPoint()
            self.drag = self.press_pos - self.pos()
            self.dragging = False

    def mouseMoveEvent(self, event):
        if self.drag is not None and event.buttons() & Qt.LeftButton:
            point = event.globalPosition().toPoint()
            if (point - self.press_pos).manhattanLength() >= QApplication.startDragDistance():
                self.dragging = True
            if self.dragging:
                self.move(point - self.drag)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.drag is not None:
            if self.dragging:
                self.settings.setValue("position", self.expanded_position())
            elif (self.mascot.geometry().contains(self.drag)
                  and self.mascot.geometry().contains(event.position().toPoint())):
                if self.stack.isHidden():
                    self.show_bubble()
                else:
                    self.hide_bubble()
            self.drag = None
            self.press_pos = None
            self.dragging = False

    def expanded_position(self):
        return self.pos() + self.mascot.pos() - PET_ORIGIN

    def hide_bubble(self):
        self.stack_open = False
        self.layout_stack()

    def show_bubble(self):
        if self.stack_open and not self.stack.isHidden():
            return
        self.restore_cards()

    def restore_cards(self):
        self.dismissed.clear()
        self.stack_open = True
        self.render()

    def dismiss(self, key):
        card = self.cards.get(key)
        if card:
            self.dismissed[key] = card.turn
            self.render()

    def apply_sizes(self, pet, bubble, initial=False):
        pet, bubble = (value if low <= value <= high else 100
                       for value, (low, high) in zip((pet, bubble), SIZE_RANGES))
        if not initial:
            if self.sizes == (pet, bubble):
                return
            if self.sizes[0] != pet:
                self.settings.setValue("size/pet", pet)
            if self.sizes[1] != bubble:
                self.settings.setValue("size/bubble", bubble)
                for card in self.cards.values():
                    card.scale(bubble)
        self.sizes = (pet, bubble)
        self.mascot.setFixedSize(round(112 * pet / 100), round(144 * pet / 100))
        self.mascot.setVisible(bool(pet))
        if not initial:
            if not pet and (not self.stack_open or not self.visible_order):
                self.restore_cards()
            else:
                self.render()

    def layout_stack(self):
        anchor = self.pos() + self.mascot.pos()
        screen = QApplication.screenAt(anchor + self.mascot.rect().center()) or self.screen()
        bounds = screen.availableGeometry()
        show = self.stack_open and bool(self.visible_order)
        self.stack.setVisible(show)
        if not show:
            self.mascot.move(0, 0)
            self.setFixedSize(self.mascot.size())
            self.move(anchor)
            return
        cards = [self.cards[key] for key in self.visible_order]
        content = sum(card.height() for card in cards) + self.card_layout.spacing() * (len(cards) - 1)
        viewport = min(content, bounds.height() - 2 * HALO)
        scrolling = content > viewport
        bar = self.stack.verticalScrollBar()
        self.stack.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if scrolling else Qt.ScrollBarAlwaysOff)
        width = cards[0].width()
        x = max(HALO, self.mascot.width())
        y = (self.mascot.height() - cards[-1].height()) // 2
        mascot_y = max(0, HALO + viewport - cards[-1].height() - y)
        stack_y = mascot_y + y + cards[-1].height() - viewport
        if not self.sizes[0]:
            stack_y, mascot_y = HALO, HALO + viewport - cards[-1].height()
        self.card_panel.resize(width, content)
        self.stack.setGeometry(x, stack_y, width + (bar.sizeHint().width() + 2 if scrolling else 0), viewport)
        self.setFixedSize(x + self.stack.width() + HALO,
                          max(mascot_y + self.mascot.height(), stack_y + viewport + HALO))
        self.mascot.move(0, mascot_y)
        pos = anchor - QPoint(0, mascot_y)
        self.move(max(bounds.left(), min(pos.x(), bounds.right() - self.width() + 1)),
                  max(bounds.top(), min(pos.y(), bounds.bottom() - self.height() + 1)))

    def completed(self, rows, now):
        # Include short turns that started and finished between consecutive scans.
        finished = set()
        if self.last_scan is not None:
            previous = {row.id: row for row in self.rows}
            for row in rows:
                if row.phase != "本轮完成" or row.depth:
                    continue
                old = previous.get(row.id)
                if (old and (old.active or row.turn > old.turn)) or (not old and row.stamp >= self.last_scan):
                    finished.add(row.id)
        self.last_scan = now
        return finished

    def advance_sparks(self):
        now = time.monotonic()
        self.bursts = {key: start for key, start in self.bursts.items()
                       if now - start < 1.25 and key in self.cards and self.cards[key].done
                       and self.stack.isVisible()}
        if not self.bursts:
            self.spark_timer.stop()
        self.update()

    def paintEvent(self, event):
        if not self.bursts:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        now = time.monotonic()
        for key, start in self.bursts.items():
            card = self.cards.get(key)
            if not card or not card.done or card.visibleRegion().isEmpty():
                continue
            rect = card.rect().translated(card.mapTo(self, QPoint()))
            for i in range(22):
                t = (now - start - (i % 4) * .055) / 1.08
                if not 0 < t < 1:
                    continue
                angle = math.tau * (i + .32) / 22
                dx, dy = math.cos(angle), math.sin(angle)
                distance = (17 + (i * 7) % 11) * (1 - (1 - t) ** 3)
                edge = max(abs(dx), abs(dy))
                x = rect.center().x() + dx * (rect.width() / 2 + distance) / edge
                y = rect.center().y() + dy * (rect.height() / 2 + distance) / edge + 4*t*t
                painter.setOpacity(min(1, 12*t, (1-t)*1.7))
                painter.setBrush(QColor(("#ffc457", "#a6ce79", "#ff9964")[i % 3]))
                painter.setPen(QPen(QColor("#fff4ce"), 1))
                radius = (1 - t * .55) * (2.8 if i % 2 else 6)
                if i % 2:
                    painter.drawEllipse(QPointF(x, y), radius, radius)
                else:
                    painter.drawPolygon(QPolygonF([QPointF(x + radius*a, y + radius*b)
                        for a, b in ((0,-1),(.26,-.26),(1,0),(.26,.26),(0,1),(-.26,.26),(-1,0),(-.26,-.26))]))
        painter.end()

    def contextMenuEvent(self, event):
        self.menu.popup(event.globalPos())

    def reveal(self):
        self.showNormal()
        self.show_bubble()
        self.raise_()
        self.activateWindow()

    def tray_reveal(self):
        self.dismissed.clear()
        self.reveal()
        self.render()

    def tray_click(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.tray_reveal()

    def pick(self):
        self.reveal()
        if self.picker is None:
            self.picker = Picker(self)
        self.picker.refresh()
        self.picker.show()
        self.picker.raise_()
        self.picker.activateWindow()

    def preferences(self):
        self.reveal()
        if self.options is None:
            self.options = Settings(self)
            self.options.finished.connect(self.options_closed)
            bounds = self.screen().availableGeometry()
            # Keep the live preview visible when the pet is near the screen center.
            rect = self.options.rect()
            rect.moveCenter(bounds.center())
            if rect.intersects(self.geometry()):
                if self.x() - bounds.left() > rect.width():
                    rect.moveRight(self.x() - 1)
                elif bounds.right() - self.geometry().right() > rect.width():
                    rect.moveLeft(self.geometry().right() + 1)
                elif self.y() - bounds.top() > rect.height() + 40:
                    rect.moveBottom(self.y() - 40)
                elif bounds.bottom() - self.geometry().bottom() > rect.height() + 40:
                    rect.moveTop(self.geometry().bottom() + 1)
            self.options.move(rect.topLeft())
        self.options.show()
        self.options.raise_()
        self.options.activateWindow()

    def options_closed(self):
        self.options = None

    def select(self, sid):
        self.selected = sid
        self.settings.setValue("session", sid)
        self.dismissed.pop(sid, None)
        self.stack_open = True
        self.generation += 1
        self.render()

    def resolve_directories(self, overrides):
        return {key: data_path(overrides[key]) if overrides[key] else default
                for key, default in self.directory_defaults.items()}

    def configure_directories(self, overrides, custom):
        directories = self.resolve_directories(overrides)
        changed = {agent for key, agent, _, _, _ in DATA_SOURCES if directories[key] != self.data_directories[key]}
        changed.update(name for name, *_ in set(self.custom) ^ set(custom))
        self.settings.setValue("customAgents", json.dumps(custom, ensure_ascii=False))
        self.custom = custom
        for key, pref in DIRECTORY_KEYS.items():
            if overrides[key]:
                self.settings.setValue(pref, overrides[key])
            else:
                self.settings.remove(pref)
        self.directory_overrides = overrides
        if not changed:
            return
        self.data_directories = directories
        self.agent_catalog = AgentCatalog(directories, custom)
        for row in self.rows:
            if row.agent in changed:
                self.dismissed.pop(row.id, None)
        self.rows = [row for row in self.rows if row.agent not in changed]
        self.loaded = bool(self.rows)
        self.problem = ""
        selected_agent = self.selected.split(":", 1)[0] if ":" in self.selected else "DeepSeek"
        if selected_agent in changed:
            self.selected = ""
            self.settings.remove("session")
        self.next_scan = 0
        self.generation += 1
        if self.picker and self.picker.isVisible():
            self.picker.refresh()

    def configure(self, enabled, base, model, key_changed):
        if (enabled, base, model) == (self.api_enabled, self.base, self.model) and not key_changed:
            self.render()
            return
        self.api_enabled, self.base, self.model = enabled, base, model
        for key, value in (("api/enabled", enabled), ("api/base", base), ("api/model", model)):
            self.settings.setValue(key, value)
        self.generation += 1
        for card in self.cards.values():
            card.next_request = 0
        self.render()

    def scan(self):
        self.scanning = True
        agents = self.agent_catalog

        def work():
            try:
                rows, failures = agents.scan()
                rows.sort(key=lambda row: row.stamp, reverse=True)
                problem = f"{failures} 项会话记录暂时无法读取" if failures else ""
            except Exception:
                rows, problem = [], "暂时无法读取 Agent 会话。"
            self.mail.put(("scan", (agents, rows, problem)))
        threading.Thread(target=work, daemon=True).start()

    def ask_api(self, token, facts):
        self.requesting = True
        base, model = self.base, self.model
        direct = base == self.settings.value("api/directBase", "")
        disable_thinking = self.settings.value("api/disableThinkingFor") == [base, model]

        def work():
            try:
                result, problem = summarize(base, model, facts, direct=direct, disable_thinking=disable_thinking), ""
            except ValueError as exc:
                result, problem = "", str(exc)
            except Exception:
                result, problem = "", "API 连接失败，请检查地址和凭据"
            self.mail.put(("api", (token, result, problem)))
        threading.Thread(target=work, daemon=True).start()

    def tick(self):
        finished = set()
        while not self.mail.empty():
            kind, payload = self.mail.get_nowait()
            if kind == "scan":
                self.scanning = False
                agents, rows, problem = payload
                if agents is self.agent_catalog:
                    finished = self.completed(rows, time.time())
                    self.rows, self.problem, self.loaded = rows, problem, True
                    self.next_scan = time.monotonic() + 2
                if self.picker and self.picker.isVisible():
                    self.picker.refresh()
            else:
                self.requesting = False
                token, result, problem = payload
                card = self.cards.get(token[0][1])
                if card and token == card.api_token:
                    card.api_error = problem
                    if problem:
                        card.next_request = time.monotonic() + 60
                    else:
                        card.summary, card.summary_token = result, token
                        card.summary_at = time.monotonic()
        if not self.scanning and time.monotonic() >= self.next_scan:
            self.scan()
        self.render(finished)
        if finished and self.stack.isVisible():
            for key in finished & self.cards.keys():
                self.bursts[key] = time.monotonic()
            if self.bursts:
                self.spark_timer.start()

    def render(self, finished=()):
        now = time.time()
        pinned = next((row for row in self.rows if row.id == self.selected), None)
        running = [row for row in self.rows if row.depth == 0 and row.active and (
            now - row.stamp < 300 or (row.id in self.visible_order and now - row.stamp < 1800))]
        recent = [row for row in self.rows if row.id in finished or (row.id in self.visible_order and now - row.stamp < 90)]
        chosen = {row.id: row for row in (*running, *recent)}
        if pinned:
            chosen[pinned.id] = pinned
        if not chosen and not self.selected:
            latest = next((row for row in self.rows if not row.depth), None)
            if latest:
                chosen[latest.id] = latest
        if not chosen:
            chosen[""] = None
        current_turns = {row.id: row.turn for row in self.rows}
        current_turns[""] = 0
        self.dismissed = {key: turn for key, turn in self.dismissed.items() if current_turns.get(key) == turn}
        order = [key for key in self.visible_order if key in chosen and key not in self.dismissed]
        order.extend(key for key in chosen if key not in order and key not in self.dismissed)
        if order != self.visible_order:
            for key in self.cards.keys() - set(order):
                card = self.cards.pop(key)
                self.card_layout.removeWidget(card)
                card.hide()
                card.deleteLater()
            for index, key in enumerate(order):
                if key not in self.cards:
                    self.cards[key] = TaskCard(self, key)
                card = self.cards[key]
                self.card_layout.removeWidget(card)
                self.card_layout.insertWidget(index, card)
                card.show()
            self.visible_order = order
        for key in self.visible_order:
            self.cards[key].render(chosen[key], now)
        self.layout_stack()
        count = len(running)
        self.tray.setToolTip(f"{NAME} · {count} 个任务正在工作" if count else NAME)

    def quit(self):
        self.settings.setValue("position", self.expanded_position())
        self.settings.sync()
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event):
        self.quit()
        event.accept()


class SingleInstance:
    """Guarantee at most one desktop pet process per Windows user session."""
    ERROR_ALREADY_EXISTS = 183

    def __init__(self, name):
        self.name = name
        self.mutex = None
        self.lock = None

    def acquire(self):
        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            handle = kernel32.CreateMutexW(None, False, "Local\\" + self.name)
            err = ctypes.get_last_error()
            if not handle:
                return False
            if err == self.ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return False
            self.mutex = handle
            return True
        lock_dir = Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)) / "潮汐桌宠"
        lock_dir.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(lock_dir / "companion.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            return False
        self.lock = lock
        return True

    def release(self):
        if self.mutex is not None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            kernel32.CloseHandle(self.mutex)
            self.mutex = None
        if self.lock is not None:
            self.lock.unlock()
            self.lock = None


def wake_existing(address, retries=15):
    for _ in range(retries):
        socket = QLocalSocket()
        socket.connectToServer(address)
        if socket.waitForConnected(200):
            socket.write(b"wake\n")
            socket.flush()
            socket.waitForBytesWritten(200)
            socket.disconnectFromServer()
            return True
        time.sleep(.1)
    return False


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(NAME)
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in ((QPalette.Highlight, "#955337"), (QPalette.HighlightedText, "#fffaf1"),
                        (QPalette.Accent, "#955337"), (QPalette.PlaceholderText, "#836b5a"),
                        (QPalette.Base, "#fffbf5"), (QPalette.Text, "#4a3029"),
                        (QPalette.Window, "#fff3e2"), (QPalette.WindowText, "#4a3029"),
                        (QPalette.Button, "#f4dfc6"), (QPalette.ButtonText, "#69412d")):
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(STYLE)
    app.setQuitOnLastWindowClosed(False)
    address = "TidePet-Harness-" + getpass.getuser()
    instance = SingleInstance(address)
    if not instance.acquire():
        if wake_existing(address):
            return 0
        QMessageBox.warning(None, NAME, "现有桌宠暂未响应，请稍后重新打开。")
        return 1
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(address)
    if not server.listen(address):
        instance.release()
        QMessageBox.warning(None, NAME, "桌宠实例无法启动：" + server.errorString())
        return 1
    try:
        pet = Pet()
        def wake():
            while server.hasPendingConnections():
                peer = server.nextPendingConnection()
                peer.deleteLater()
            pet.reveal()
        server.newConnection.connect(wake)
        pet.show()
        return app.exec()
    finally:
        server.close()
        instance.release()


if __name__ == "__main__":
    sys.exit(main())
