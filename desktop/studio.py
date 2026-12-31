"""Qt presentation for the studio, reading theme and full-script views."""
import sys
from html import escape
from functools import lru_cache
from pathlib import Path

from PyQt5.QtCore import Qt, QSize, QPointF, QRect, QSignalBlocker, QTimer
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPixmap, QTextLayout, QTextOption
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMainWindow, QPushButton, QScrollArea, QScrollBar,
    QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QTextEdit,
    QVBoxLayout, QWidget,
)
import pyqtgraph as pg


DARK = dict(bg='#17181b', side='#202125', field='#282a2f', plot='#101114',
            ink='#f5f4f2', sub='#c2c4ca', muted='#a1a6b0', border='#36383e',
            hover='#303238', selected='#3b3129', accent='#ff982d', accentInk='#221307',
            wave='#66e4b1', ok='#76dfb9', warn='#ffb64c', red='#ff6456', thumb='#555861')
LIGHT = dict(bg='#fbfcfc', side='#f1f3f3', field='#fff', plot='#edf2f2',
             ink='#181d20', sub='#464e54', muted='#5e686e', border='#d5dbdd',
             hover='#e3e9e9', selected='#d5ece8', accent='#006c62', accentInk='#fff',
             wave='#057b6f', ok='#007660', warn='#a75400', red='#c83322', thumb='#b3bec1')

# Keep graphic assets independent of the mutable configuration directory.
ASSETS = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1] / 'assets'))


@lru_cache(maxsize=128)
def icon(name, color):
    data = (ASSETS / 'lucide' / 'icons' / (name + '.svg')).read_bytes()
    svg = data.replace(b'currentColor', color.encode())
    if name in ('circle', 'square', 'play'):
        svg = svg.replace(b'fill="none"', b'fill="' + color.encode() + b'"')
    pix = QPixmap(80, 80)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg).render(painter)
    painter.end()
    return QIcon(pix)


def font(px, bold=False, family='Microsoft YaHei UI'):
    result = QFont(family)
    result.setPixelSize(px)
    result.setBold(bold)
    return result


def label(text='', name=''):
    obj = QLabel(text)
    obj.setTextFormat(Qt.PlainText)
    if name:
        obj.setObjectName(name)
    return obj


def box(parent, horizontal=False, margins=(0, 0, 0, 0), gap=0):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    return layout


def frame(name):
    obj = QFrame()
    obj.setObjectName(name)
    return obj


class ShortLabel(QLabel):
    """Keep long book, chapter and role names out of layout minimum widths."""
    def __init__(self, name=''):
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.full = ''

    def setText(self, text):
        self.full = text
        self.setToolTip(text)
        super().setText(self.fontMetrics().elidedText(text, Qt.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.full)


class TransportButton(QPushButton):
    """A native clickable button with an optional, separately styled key hint."""
    def __init__(self, slot):
        super().__init__()
        self.slot = slot
        self.setObjectName('save' if slot == 'stop' else 'transport')
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def present(self, window, name, text, key):
        self.setAccessibleName(text)
        self.setToolTip(text + (f'  [{key}]' if key else ''))
        self.symbol = name
        self.caption = text
        self.key = key if not window.compact and len(key) <= 7 else ''
        self.p = window.colors
        self.unit = min(window.scaled(16), 21) if not window.compact else 15
        key_width = QFontMetrics(font(self.unit - 3)).horizontalAdvance(self.key) + 24 if self.key else 0
        words = 6 if self.slot == 'stop' else 2
        self.setFixedSize(self.unit * (words + 2) + 20 + key_width, self.unit + 28)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not hasattr(self, 'symbol'):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        p, size = self.p, self.unit
        fg = p['accentInk'] if self.slot == 'stop' else p['ink']
        if not self.isEnabled():
            fg = p['muted']
            painter.setOpacity(0.7)
        glyph = p['red'] if self.isEnabled() and self.slot == 'rec' else fg
        fm = QFontMetrics(font(size, True))
        tw = fm.horizontalAdvance(self.caption)
        keyfont = font(size - 3)
        kw = QFontMetrics(keyfont).horizontalAdvance(self.key) + 12 if self.key else 0
        x = (self.width() - size - 10 - tw - (kw + 10 if kw else 0)) // 2
        cy = self.height() // 2 + int(self.isDown())
        icon(self.symbol, glyph).paint(painter, x, cy - size // 2, size, size)
        x += size + 10
        painter.setPen(QColor(fg))
        painter.setFont(font(size, True))
        painter.drawText(QRect(x, cy - size, tw + 2, size * 2), Qt.AlignCenter, self.caption)
        if kw:
            rect = QRect(x + tw + 10, cy - (size + 6) // 2, kw, size + 6)
            painter.setOpacity(0.46 if self.isEnabled() else 0.3)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setOpacity(0.88 if self.isEnabled() else 0.5)
            painter.setFont(keyfont)
            painter.drawText(rect, Qt.AlignCenter, self.key)


def wrapped(text, face, width):
    layout = QTextLayout(text.replace('\n', '\u2028'), face)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    height = 0
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1, width))
        line.setPosition(QPointF(0, height))
        height += int(line.height() * 1.24)
    layout.endLayout()
    return layout, height


class CueDelegate(QStyledItemDelegate):
    """The navigator and manuscript use the same line IDs and take states."""
    def __init__(self, window, view, compact):
        super().__init__(view)
        self.window, self.view, self.compact = window, view, compact

    def metrics(self, index):
        w = self.window
        row = index.data(Qt.UserRole)
        size = min(w.scaled(14), 22) if self.compact else w.scaled(17)
        number = max(size * 3, len(str(len(w.script_lines))) * size)
        role = 0 if self.compact else size * 5
        end = size * (3 if self.compact else 6)
        width = self.view.viewport().width() - number - role - end - 12
        return row, size, number, role, width

    def sizeHint(self, option, index):
        if not index.isValid():
            return QSize()
        row, size, number, role, width = self.metrics(index)
        if row is None or not 0 <= row < len(self.window.script_lines):
            return QSize()
        if self.compact:
            return QSize(0, size + 24)
        _, height = wrapped(self.window.script_lines[row]['text'], font(size), width)
        return QSize(0, height + 26)

    def paint(self, painter, option, index):
        w, rect = self.window, option.rect
        row, size, number, role, width = self.metrics(index)
        if row is None or not 0 <= row < len(w.script_lines) or 'is_target' not in w.script_lines[row]:
            return
        p = w.colors
        line = w.script_lines[row]
        selected = row == w.current_line_idx
        painter.save()
        painter.setClipRect(rect)
        if selected:
            painter.fillRect(rect, QColor(p['selected']))
            painter.fillRect(rect.left(), rect.top() + 3, 3, rect.height() - 6, QColor(p['accent']))
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor(p['hover']))
        painter.setFont(font(size - 1, selected, 'Consolas'))
        painter.setPen(QColor(p['accent'] if selected else p['muted']))
        x, y = rect.left() + 8, rect.top()
        painter.drawText(QRect(x, y, number - 10, rect.height()), Qt.AlignCenter, str(row + 1).zfill(2))
        x += number
        if self.compact:
            painter.setFont(font(size, selected))
            painter.setPen(QColor(p['ink']))
            painter.drawText(QRect(x, y, width, rect.height()), Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(line['text'], Qt.ElideRight, width))
        else:
            painter.setFont(font(size - 1, True))
            painter.setPen(QColor(p['accent'] if selected else p['ok'] if line['is_target'] else p['muted']))
            painter.drawText(QRect(x, y, role, rect.height()), Qt.AlignVCenter,
                             painter.fontMetrics().elidedText(line['role'], Qt.ElideRight, role - 10))
            painter.setPen(QColor(p['ink'] if selected or line['is_target'] else p['sub']))
            layout, height = wrapped(line['text'], font(size), width)
            layout.draw(painter, QPointF(x + role, y + (rect.height() - height) / 2))
        caption, tone, symbol = w.cue_status(row)
        if symbol:
            if self.compact:
                icon(symbol, p[tone]).paint(painter, rect.right() - size - 14,
                                            rect.center().y() - size // 2, size, size)
            else:
                painter.setFont(font(size - 3))
                painter.setPen(QColor(p[tone]))
                painter.drawText(rect.adjusted(0, 0, -16, 0), Qt.AlignVCenter | Qt.AlignRight, caption)
        painter.restore()


class ScriptList(QListWidget):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scheduleDelayedItemsLayout()


class Passage(QWidget):
    """Line layout is height-for-width so long takes remain scrollable."""
    def __init__(self):
        super().__init__()
        self.message = ''
        self.face = font(32, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def display(self, message, face, ink):
        self.message, self.face, self.ink = message, face, ink
        self.setAccessibleName(message)
        self.reflow()

    def reflow(self):
        self.lines, height = wrapped(self.message, self.face, self.width())
        self.setFixedHeight(height)
        self.update()

    def resizeEvent(self, event):
        if event.oldSize().width() != self.width():
            self.reflow()

    def paintEvent(self, event):
        if self.message:
            painter = QPainter(self)
            painter.setPen(QColor(self.ink))
            self.lines.draw(painter, QPointF(0, 0))


class StudioWindow(QMainWindow):
    def tool(self, name, tooltip, callback, text=''):
        btn = QPushButton(text)
        btn.setToolTip(tooltip)
        btn.setAccessibleName(tooltip)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(callback)
        self.tools[btn] = name
        return btn

    def setup_ui(self):
        self.colors = LIGHT if self.light else DARK
        self.compact = False
        self.connected = False
        self.input_error = ''
        self.exported = set()
        self.saved_rows = {}
        self.target_rows = {}
        self.tools = {}
        self.sidebar_open = True
        self.root = frame('root')
        self.setCentralWidget(self.root)
        outer = box(self.root)
        bar = frame('bar')
        top = box(bar, True, (18, 7, 14, 7), 7)
        brand = label()
        brand.setPixmap(self.windowIcon().pixmap(32, 32))
        top.addWidget(brand)
        self.brand = label('有声喵 Pro', 'brand')
        top.addWidget(self.brand)
        top.addSpacing(12)
        self.views = QButtonGroup(self)
        self.studio = self.tool('audio-lines', '录音室视图', lambda: self.switch_view(False), '录音室')
        self.full = self.tool('list', '全剧本视图', lambda: self.switch_view(True), '全剧本')
        for button in (self.studio, self.full):
            button.setCheckable(True)
            self.views.addButton(button)
            top.addWidget(button)
        top.addStretch()
        self.connection_label = label()
        top.addWidget(self.connection_label)
        top.addSpacing(8)
        self.theme_button = self.tool('sun', '切换主题', self.toggle_theme)
        self.log_button = self.tool('logs', '工作台日志', self.show_logs)
        self.btn_sponsor = self.tool('heart', '赞赏与支持', self.action_show_sponsor)
        self.btn_settings = self.tool('settings', '设置', self.action_open_settings)
        for button in (self.theme_button, self.log_button, self.btn_sponsor, self.btn_settings):
            top.addWidget(button)
        outer.addWidget(bar)
        self.alert = label('', 'alert')
        self.alert.setWordWrap(True)
        self.alert.hide()
        outer.addWidget(self.alert)
        center = QWidget()
        mid = box(center, True)
        self.side = frame('side')
        side = box(self.side, margins=(14, 18, 14, 12), gap=6)
        self.book = ShortLabel('book')
        self.chapter = ShortLabel('chapter')
        self.loaded = label('', 'loaded')
        side.addWidget(self.book)
        side.addWidget(self.chapter)
        side.addWidget(self.loaded)
        side.addSpacing(8)
        self.cv_selector = QComboBox()
        self.cv_selector.setAccessibleName('当前录制 CV')
        self.cv_selector.setFocusPolicy(Qt.NoFocus)
        self.cv_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cv_selector.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.cv_selector.setPlaceholderText('等待剧本')
        self.cv_selector.currentTextChanged.connect(self.on_cv_changed)
        self.cv_box = frame('cv')
        cv = box(self.cv_box, True, (10, 0, 2, 0), 4)
        cv.addWidget(label('当前 CV', 'muted'))
        cv.addWidget(self.cv_selector, 1)
        self.cv_slot = box(None)
        side.addLayout(self.cv_slot)
        side.addSpacing(10)
        self.cue_title = label('我的台词', 'section')
        side.addWidget(self.cue_title)
        self.cues = self.make_list(True)
        self.cues.currentItemChanged.connect(self.select_cue)
        side.addWidget(self.cues, 1)
        mid.addWidget(self.side)
        main = QWidget()
        right = box(main)
        self.head = QWidget()
        head = box(self.head, True, (14, 10, 18, 8), 7)
        self.side_button = self.tool('panel-left', '显示或隐藏我的台词', self.toggle_sidebar)
        head.addWidget(self.side_button)
        self.position = label('剧本', 'position')
        head.addWidget(self.position)
        self.info_label = ShortLabel('chapter')
        head.addWidget(self.info_label, 1)
        self.chapter_button = self.tool('book-open', '书名与跳章设置', self.chapter_options, '章节')
        head.addWidget(self.chapter_button)
        self.cv_inline = box(None)
        head.addLayout(self.cv_inline)
        self.btn_merge = self.tool('merge', '合并 WAV', self.action_merge_audios, '合并')
        self.btn_export = self.tool('upload', '导出分轨', self.action_export, '导出')
        head.addWidget(self.btn_merge)
        head.addWidget(self.btn_export)
        right.addWidget(self.head)
        self.nav_box = QWidget()
        nav = box(self.nav_box, True, (14, 0, 14, 4), 6)
        self.nav_status = label('', 'guide')
        self.nav_status.setWordWrap(True)
        nav.addWidget(self.nav_status, 1)
        self.cancel_nav = self.tool('square', '停止查找并保留当前章', lambda: self.cancel_navigation('已停止查找，工作台保留原章。'), '取消')
        nav.addWidget(self.cancel_nav)
        self.nav_box.hide()
        right.addWidget(self.nav_box)
        self.guide = label('', 'guide')
        self.guide.setWordWrap(True)
        self.guide.hide()
        right.addWidget(self.guide)
        self.stack = QStackedWidget()
        self.reader = self.make_reader()
        self.script_list = self.make_list(False)
        self.script_list.currentItemChanged.connect(self.on_line_selection_changed)
        self.stack.addWidget(self.reader)
        self.stack.addWidget(self.script_list)
        self.stack.addWidget(self.make_welcome())
        right.addWidget(self.stack, 1)
        mid.addWidget(main, 1)
        outer.addWidget(center, 5)
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(100)
        self.log_box.hide()
        self.log_button.setCheckable(True)
        outer.addWidget(self.log_box)
        self.make_waveform(outer)
        self.make_transport(outer)
        self.update_connection(False)

    def make_list(self, compact):
        view = ScriptList()
        view.setObjectName('cues' if compact else 'script')
        view.setItemDelegate(CueDelegate(self, view, compact))
        view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        view.setMouseTracking(True)
        view.setUniformItemSizes(compact)
        view.setMinimumSize(0, 0)
        view.installEventFilter(self)
        return view

    def make_welcome(self):
        page = QWidget()
        content = box(page, margins=(34, 4, 32, 12), gap=14)
        content.addStretch()
        self.welcome_title = label('', 'welcome')
        content.addWidget(self.welcome_title)
        self.instructions = label('', 'context')
        self.instructions.setWordWrap(True)
        content.addWidget(self.instructions)
        content.addStretch()
        return page

    def make_reader(self):
        reader = QWidget()
        reader.setFocusPolicy(Qt.StrongFocus)
        reader.installEventFilter(self)
        layout = box(reader, True, (28, 2, 14, 10), 10)
        self.scroller = QScrollArea()
        self.scroller.setWidgetResizable(True)
        self.scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroller.setFocusPolicy(Qt.NoFocus)
        body = QWidget()
        lines = box(body, margins=(0, 10, 0, 8), gap=18)
        lines.addStretch(2)
        self.context = [ShortLabel('context') for _ in range(3)]
        lines.addWidget(self.context[0])
        self.active = frame('active')
        block = box(self.active, True, gap=16)
        marker = frame('marker')
        marker.setFixedWidth(4)
        block.addWidget(marker)
        current = box(None, margins=(0, 3, 0, 0), gap=8)
        block.addLayout(current, 1)
        line = QHBoxLayout()
        self.speaker = ShortLabel('speaker')
        self.speaker.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.status = label()
        line.addWidget(self.speaker)
        line.addSpacing(12)
        line.addWidget(self.status)
        line.addStretch()
        current.addLayout(line)
        self.words = Passage()
        current.addWidget(self.words)
        lines.addWidget(self.active)
        lines.addWidget(self.context[1])
        lines.addWidget(self.context[2])
        lines.addStretch(3)
        self.scroller.setWidget(body)
        layout.addWidget(self.scroller, 1)
        arrows = QVBoxLayout()
        arrows.addStretch()
        self.prev = self.tool('arrow-up', '上一句  ↑', self.action_jump_prev_cv)
        self.next = self.tool('arrow-down', '下一句  ↓', self.action_jump_next_cv)
        arrows.addWidget(self.prev)
        arrows.addSpacing(10)
        arrows.addWidget(self.next)
        arrows.addStretch()
        layout.addLayout(arrows)
        return reader

    def make_waveform(self, outer):
        panel = frame('deck')
        layout = box(panel, margins=(14, 6, 14, 3))
        self.plot_widget = pg.PlotWidget()
        plot = self.plot_widget
        plot.setMinimumHeight(90)
        plot.hideButtons()
        plot.hideAxis('bottom')
        plot.hideAxis('left')
        plot.showAxis('top')
        plot.showAxis('right')
        plot.setMouseEnabled(x=True, y=False)
        plot.setMenuEnabled(False)
        plot.setYRange(-1.18, 1.18, padding=0)
        plot.setXRange(0, 5, padding=0)
        plot.setLimits(yMin=-1.18, yMax=1.18, xMin=0)
        top = plot.getAxis('top')
        top.setGrid(60)
        top.tickStrings = lambda values, scale, spacing: [f'{v:g} s' for v in values]
        right = plot.getAxis('right')
        right.setWidth(58)
        right.setTicks([[(1, '0 dB'), (0.50, '-6'), (0, '-∞'), (-0.50, '-6'), (-1, '0 dB')]])
        self.baseline = pg.InfiniteLine(angle=0, movable=False)
        plot.addItem(self.baseline)
        self.curve = plot.plot()
        self.curve.setFillLevel(0)
        self.ui_sample_rate = 2000
        self.region = pg.LinearRegionItem()
        self.region.setZValue(10)
        self.region.hide()
        plot.addItem(self.region)
        self.play_line = pg.InfiniteLine(angle=90, movable=False)
        self.play_line.setZValue(20)
        self.play_line.addMarker('v', position=0.985, size=9)
        plot.addItem(self.play_line)
        plot.installEventFilter(self)
        plot.viewport().installEventFilter(self)
        layout.addWidget(plot)
        self.scrollbar = QScrollBar(Qt.Horizontal)
        self.scrollbar.hide()
        self.scrollbar.rangeChanged.connect(lambda low, high: self.scrollbar.setVisible(high > low))
        layout.addWidget(self.scrollbar)
        self._updating_scroll = False
        plot.sigXRangeChanged.connect(self.update_scrollbar_from_plot)
        self.scrollbar.valueChanged.connect(self.update_plot_from_scrollbar)
        self.play_line.sigPositionChanged.connect(self.update_time)
        outer.addWidget(panel, 2)

    def make_transport(self, outer):
        transport = frame('transportBar')
        layout = box(transport, True, (20, 12, 20, 12), 8)
        self.counter = label('00:00.000', 'counter')
        self.format_label = label('', 'format')
        layout.addWidget(self.counter)
        layout.addSpacing(8)
        layout.addWidget(self.format_label)
        layout.addStretch()
        self.btn_undo = self.tool('undo-2', '撤回', self.action_undo)
        self.btn_delete = self.tool('trash-2', '删除', self.action_delete)
        layout.addWidget(self.btn_undo)
        layout.addWidget(self.btn_delete)
        layout.addSpacing(12)
        self.btn_rec = TransportButton('rec')
        self.btn_play_current = TransportButton('play')
        self.btn_stop = TransportButton('stop')
        self.btn_rec.clicked.connect(self.action_toggle_record)
        self.btn_play_current.clicked.connect(self.action_play_current)
        self.btn_stop.clicked.connect(self.action_save_and_next)
        layout.addWidget(self.btn_rec)
        layout.addWidget(self.btn_play_current)
        layout.addSpacing(12)
        layout.addWidget(self.btn_stop)
        outer.addWidget(transport)

    def update_time(self):
        ms = max(0, int(round(self.play_line.value() * 1000)))
        self.counter.setText(f'{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}')

    def update_connection(self, connected):
        self.connected = connected
        self.connection_label.setText('●  浏览器已连接' if connected else '○  浏览器未连接')
        color = self.colors['ok' if connected else 'muted']
        self.connection_label.setStyleSheet(f'color:{color}')
        self.welcome_title.setText('等待剧本推送' if connected else '连接剧本输送机')
        self.instructions.setText(
            '在阅读页点击「提取剧本并发送」，载入后请核对章节和 CV。'
            if connected else
            '在浏览器的 Tampermonkey 中导入包内的 .user.js，打开有声喵阅读页，'
            '点击「连接本地录音台」。')

    def show_logs(self, visible):
        self.log_box.setVisible(visible)
        if visible:
            self.log_box.verticalScrollBar().setValue(self.log_box.verticalScrollBar().maximum())

    def toggle_theme(self):
        self.light = not self.light
        self.apply_ui_preferences()
        self.save_config()

    def switch_view(self, full):
        self.full_script = full
        self.layout_view()
        self.save_config()

    def toggle_sidebar(self):
        self.sidebar_open = not self.sidebar_open
        self.layout_view()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'counter'):
            self.layout_view(focus=False)

    def layout_view(self, focus=True):
        self.compact = self.width() < max(1050, self.scaled(880))
        self.brand.setVisible(self.width() >= 860)
        self.format_label.setVisible(not self.compact)
        self.btn_sponsor.setVisible(self.width() >= 810)
        can_expand = bool(self.script_lines) and not self.full_script and self.width() >= 890
        self.side_button.setVisible(can_expand)
        sidebar = self.sidebar_open and can_expand
        self.side.setFixedWidth(min(self.scaled(244), int(self.width() * .27)))
        self.side.setVisible(sidebar)
        name = self.book_name or '未识别书名'
        self.book.setText(name)
        self.info_label.setText('' if sidebar else f'{name}  /  {self.current_chapter}' if self.script_lines else '')
        self.chapter_button.setVisible(bool(self.script_lines))
        self.chapter_button.setText('' if self.width() < 950 else '章节' if self.book_name else '填写书名')
        if sidebar:
            self.cv_box.setMinimumWidth(0)
            self.cv_box.setMaximumWidth(16777215)
        else:
            self.cv_box.setFixedWidth(208 if self.compact else 246)
        slot = self.cv_slot if sidebar else self.cv_inline
        if slot.indexOf(self.cv_box) < 0:
            slot.addWidget(self.cv_box)
        self.cv_box.setVisible(bool(self.script_lines))
        self.studio.setChecked(not self.full_script)
        self.full.setChecked(self.full_script)
        self.stack.setCurrentIndex(2 if not self.script_lines else int(self.full_script or not self.active_cv or self.current_line_idx < 0))
        self.sync_selection()
        self.refresh_status()
        if focus:
            self.stack.currentWidget().setFocus()
            self.reveal_current()

    def reveal_current(self):
        if self.stack.currentWidget() == self.reader:
            top = self.active.y()
            scrollbar = self.scroller.verticalScrollBar()
            scrollbar.setValue(max(0, top - 15) if self.active.height() > self.scroller.height() * .65 else 0)
        elif self.script_list.currentItem():
            self.script_list.scrollToItem(self.script_list.currentItem(), QAbstractItemView.PositionAtCenter)

    def select_cue(self, item, previous):
        if item:
            self.script_list.setCurrentRow(item.data(Qt.UserRole))
            self.sync_selection()

    def sync_selection(self):
        with QSignalBlocker(self.cues):
            row = self.target_rows.get(self.current_line_idx, -1) if self.script_lines else -1
            self.cues.setCurrentRow(row)
            if row >= 0:
                self.cues.scrollToItem(self.cues.item(row), QAbstractItemView.EnsureVisible)

    def populate_lists(self):
        self.target_rows = {}
        with QSignalBlocker(self.cues), QSignalBlocker(self.script_list):
            self.cues.clear()
            self.script_list.clear()
            for i, line in enumerate(self.script_lines):
                line['is_target'] = bool(self.active_cv and line['cv'] == self.active_cv and line['role'] != '旁白')
                targets = [self.script_list]
                if line['is_target']:
                    self.target_rows[i] = self.cues.count()
                    targets.append(self.cues)
                for view in targets:
                    item = QListWidgetItem(line['text'])
                    item.setData(Qt.UserRole, i)
                    item.setToolTip(escape(f"{line['role']}  {line['text']}"))
                    view.addItem(item)
        self.cv_selector.setToolTip(self.active_cv or '选择 CV')
        self.chapter.setText(self.current_chapter)
        self.loaded.setText(f'已载入 {len(self.script_lines)} 句')
        self.rebuild_status()
        self.layout_view()

    def rebuild_status(self):
        self.saved_rows = {take['line_idx']: take for take in self.recorded_takes
                           if self.matches_line(take, take['line_idx'])}
        self.refresh_status()

    @staticmethod
    def take_key(take):
        return tuple(take[k] for k in ('book', 'chapter', 'line_idx', 'cv', 'role', 'line_text'))

    def cue_status(self, row):
        if not 0 <= row < len(self.script_lines):
            return '', 'muted', ''
        if row == self.current_line_idx:
            if self.state.startswith('RECORDING'):
                return '录制中', 'red', 'circle'
            if self.dirty:
                return '待保存', 'warn', 'circle-dot'
        if row in self.saved_rows:
            if not self.saved_rows[row].get('cached'):
                return '仅内存', 'warn', 'circle-dot'
            return '已保存', 'ok', 'check'
        line = self.script_lines[row]
        if (self.book_id, self.current_chapter, row, line['cv'], line['role'], line['text']) in self.exported:
            return '已导出', 'ok', 'check-check'
        return ('待录制' if line.get('is_target') else '上下文'), 'muted', ''

    def display_line(self):
        i = self.current_line_idx
        if not 0 <= i < len(self.script_lines):
            self.position.setText(f'剧本   共 {len(self.script_lines)} 句' if self.script_lines else '剧本')
            return
        current = self.script_lines[i]
        self.position.setText(f'剧本   {i + 1} / {len(self.script_lines)}')
        self.speaker.setFixedWidth(min(self.speaker.fontMetrics().horizontalAdvance(current['role']) + 6, max(82, self.width() // 5)))
        self.speaker.setText(current['role'])
        self.speaker.setToolTip(current['role'])
        self.words.display(current['text'], font(self.scaled(31), True, 'SimSun' if self.light else 'Microsoft YaHei UI'),
                           self.colors['ink'])
        for obj, idx in zip(self.context, (i - 1, i + 1, i + 2)):
            obj.setVisible(0 <= idx < len(self.script_lines))
            if not obj.isHidden():
                line = self.script_lines[idx]
                obj.setText(f"{line['role']}     {line['text']}")
        self.stack.setCurrentIndex(int(self.full_script or not self.active_cv))
        self.sync_selection()
        self.refresh_status()
        QTimer.singleShot(0, self.reveal_current)

    def is_punch_in(self):
        if self.state != 'EDITING':
            return False
        start, end = self.region.getRegion()
        return ((self.region.isVisible() and end - start >= 0.02)
                or (not self.is_playing and self.play_line.value() > 0))

    def refresh_status(self):
        p = self.colors
        i = self.current_line_idx
        target = 0 <= i < len(self.script_lines) and self.script_lines[i]['is_target']
        caption, tone, symbol = self.cue_status(i)
        recording = self.state.startswith('RECORDING')
        if self.active_cv and not (recording or self.dirty):
            self.guide.hide()
        audio = len(getattr(self, 'current_audio_array', ())) > 0
        self.status.setText(('●  ' if recording else '○  ' if self.dirty else '') + caption)
        self.status.setStyleSheet('color:' + p[tone])
        self.format_label.setText(f'{self.sample_rate / 1000:g} kHz   单声道')
        self.btn_rec.setEnabled(target and not self.input_error)
        self.btn_stop.setEnabled(target and audio and not recording and self.dirty)
        self.btn_play_current.setEnabled(audio and not recording)
        self.btn_delete.setEnabled(audio and not recording and target)
        self.btn_undo.setEnabled(bool(self.undo_stack) and not recording and target)
        self.btn_settings.setEnabled(not recording)
        self.btn_merge.setEnabled(not recording)
        self.btn_export.setEnabled(bool(self.recorded_takes or self.dirty or recording))
        self.cv_selector.setEnabled(not self.navigation)
        self.chapter_button.setEnabled(not self.navigation and not recording)
        if self.navigation:
            for button in (self.btn_rec, self.btn_stop, self.btn_delete, self.btn_undo, self.btn_export,
                           self.btn_merge, self.btn_settings, self.btn_sponsor, self.btn_play_current):
                button.setEnabled(False)
        self.btn_export.setText(f'导出 · {len(self.recorded_takes)}' if self.recorded_takes else '导出')
        self.prev.setEnabled(any(r < i for r in self.target_rows))
        self.next.setEnabled(any(r > i for r in self.target_rows))
        self.cues.viewport().update()
        self.script_list.viewport().update()
        operation = '补录' if self.is_punch_in() else '重录' if audio else '录制'
        self.btn_rec.present(self, 'circle-stop' if recording else 'circle',
                             '停止' if recording else operation, self.shortcuts['rec'])
        self.btn_play_current.present(self, 'square' if self.is_playing else 'play',
                                      '停止' if self.is_playing else '回听', self.shortcuts['play'])
        key = self.shortcuts['stop']
        self.btn_stop.present(self, 'check', '保存并下一句', 'Enter' if key == 'Return' else key)

    def apply_ui_preferences(self, resize_window=False):
        self.colors = p = LIGHT if self.light else DARK
        if resize_window:
            bounds = self.screen().availableGeometry()
            self.resize(min(self.window_width, bounds.width()), min(self.window_height, bounds.height() - 46))
        self.setMinimumSize(760, 520)
        self.root.setStyleSheet(style(p, self.scaled))
        self.tools[self.theme_button] = 'moon' if self.light else 'sun'
        self.theme_button.setToolTip('切换深色主题' if self.light else '切换浅色主题')
        self.theme_button.setAccessibleName(self.theme_button.toolTip())
        for button, name in self.tools.items():
            button.setIcon(icon(name, p['ink']))
            size = min(self.scaled(17), 22)
            button.setIconSize(QSize(size, size))
        self.plot_widget.setBackground(p['plot'])
        for side in ('top', 'right'):
            axis = self.plot_widget.getAxis(side)
            axis.setPen(p['thumb'])
            axis.setTextPen(p['sub'])
            axis.setTickFont(font(min(self.scaled(11), 16), family='Consolas'))
        self.baseline.setPen(pg.mkPen(p['thumb']))
        self.curve.setPen(pg.mkPen(p['wave'], width=1))
        self.curve.setBrush(pg.mkBrush(p['wave']))
        self.play_line.setPen(pg.mkPen('#fa882d', width=2))
        color = QColor(p['accent'])
        color.setAlpha(52)
        self.region.setBrush(pg.mkBrush(color))
        for edge in self.region.lines:
            edge.setPen(pg.mkPen(p['accent']))
        self.update_connection(self.connected)
        self.script_list.doItemsLayout()
        self.cues.doItemsLayout()
        self.layout_view()
        self.display_line()


def style(p, scale):
    text = min(scale(13), 18)
    return f"""
        QWidget {{ font-family:'Microsoft YaHei UI'; font-size:{text}px; color:{p['ink']}; }}
        #root, QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
            background:{p['bg']}; border:0;
        }}
        #bar {{ background:{p['side']}; border-bottom:1px solid {p['border']}; }}
        #side {{ background:{p['side']}; border-right:1px solid {p['border']}; }}
        #deck {{ background:{p['plot']}; border-top:1px solid {p['border']}; }}
        #transportBar {{ background:{p['side']}; border-top:1px solid {p['border']}; }}
        #brand, #book {{ font-size:{min(scale(18), 24)}px; font-weight:700; }}
        #section, #position {{ font-size:{min(scale(15), 20)}px; font-weight:600; }}
        #position, #loaded {{ color:{p['ok']}; }}
        #chapter, #muted, #format {{ color:{p['sub']}; }}
        #speaker {{ color:{p['accent']}; font-weight:700; font-size:{scale(19)}px; }}
        #marker {{ background:{p['accent']}; }}
        #welcome {{ font-size:{min(scale(25), 36)}px; font-weight:700; }}
        #context {{ font-size:{scale(17)}px; color:{p['sub']}; }}
        #counter {{ font-family:Consolas; font-weight:700; font-size:{min(scale(24), 32)}px; }}
        #guide, #alert {{ background:{p['selected']}; color:{p['warn']}; padding:7px 18px; }}
        #cv {{ border:1px solid {p['thumb']}; border-radius:6px; background:{p['field']}; }}
        QComboBox {{ background:transparent; border:0; padding:7px 4px; font-weight:600; }}
        QComboBox QAbstractItemView {{ background:{p['field']}; color:{p['ink']};
            selection-background-color:{p['selected']}; selection-color:{p['accent']}; }}
        QListWidget, QTextEdit {{ border:0; background:transparent; outline:none; }}
        QTextEdit {{ background:{p['field']}; color:{p['sub']}; padding:6px; }}
        QPushButton {{ background:transparent; border:1px solid transparent; border-radius:6px;
                      padding:6px 8px; font-size:{text}px; }}
        QPushButton:hover {{ background:{p['hover']}; }}
        QPushButton:pressed {{ background:{p['thumb']}; }}
        QPushButton:checked {{ background:{p['selected']}; color:{p['accent']}; }}
        QPushButton:disabled {{ color:{p['muted']}; }}
        QPushButton#save {{ background:{p['accent']}; }}
        QPushButton#save:hover {{ border:1px solid {p['ink']}; }}
        QPushButton#save:disabled {{ background:{p['hover']}; }}
        QScrollBar {{ background:transparent; border:0; }}
        QScrollBar:vertical {{ width:9px; }}
        QScrollBar:horizontal {{ height:9px; }}
        QScrollBar::handle {{ background:{p['thumb']}; border-radius:4px; min-height:24px; min-width:24px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background:none; }}
        QToolTip {{ background:{p['field']}; color:{p['ink']}; border:1px solid {p['border']}; }}
    """
