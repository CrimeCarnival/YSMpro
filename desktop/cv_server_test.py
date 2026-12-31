import sys
import os
import json
import re
from concurrent.futures import Future
from collections import defaultdict
from uuid import uuid4
from html import escape

if __package__:
    from .studio import StudioWindow
    from .audio_files import cache_path, write_wav, merge_wavs, export_group
else:
    from studio import StudioWindow
    from audio_files import cache_path, write_wav, merge_wavs, export_group
import asyncio
import websockets
import numpy as np
import sounddevice as sd
import time
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *

VERSION = "2.3"


def startup_screen():
    background = QPixmap(510, 186)
    background.fill(QColor("#17181b"))
    screen = QSplashScreen(background, Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
    layout = QHBoxLayout(screen)
    layout.setContentsMargins(38, 28, 38, 28)
    layout.setSpacing(24)
    logo = QLabel()
    logo.setPixmap(QIcon(resource_path("icon.png")).pixmap(96, 96))
    layout.addWidget(logo)
    text = QVBoxLayout()
    name = QLabel("有声喵 Pro")
    name.setStyleSheet("color:#f5f4f2; font: bold 30px 'Microsoft YaHei UI'")
    version = QLabel(f"专业录音工作台    v{VERSION}")
    version.setStyleSheet("color:#ff982d; font: 16px 'Microsoft YaHei UI'")
    status = QLabel("正在初始化音频设备与本地连接…")
    status.setStyleSheet("color:#c2c4ca; font: 14px 'Microsoft YaHei UI'")
    text.addStretch()
    text.addWidget(name)
    text.addWidget(version)
    text.addSpacing(8)
    text.addWidget(status)
    text.addStretch()
    layout.addLayout(text, 1)
    return screen


def app_dir():
    """Return the directory where user-writable app files should live."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def resource_path(relative_path):
    """Return a bundled resource path that works in PyInstaller builds."""
    base_dir = getattr(sys, '_MEIPASS', os.path.join(app_dir(), 'assets'))
    return os.path.join(base_dir, relative_path)

UI_SCALE_OPTIONS = [
    ("100% 标准", 1.00),
    ("125% 高分辨率", 1.25),
    ("150% 4K 推荐", 1.50),
    ("175% 超大", 1.75),
    ("200% 最大", 2.00),
]

WINDOW_PRESETS = [
    ("1200 x 850 标准", 1200, 850),
    ("1440 x 1000 高分辨率", 1440, 1000),
    ("1600 x 1050 大窗口", 1600, 1050),
    ("1920 x 1200 4K 推荐", 1920, 1200),
]

class WSServerThread(QThread):
    log_signal = pyqtSignal(str)
    command_signal = pyqtSignal(dict, object)
    connected = pyqtSignal(bool)
    reader_left = pyqtSignal(str)

    def __init__(self, port=8766):
        super().__init__()
        self.port = port
        self.readers = {}
        self.loop = None

    def send_to_reader(self, peer, command):
        # Sockets belong to the server event loop, never to the Qt thread.
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self._send(peer, command), self.loop)

    async def _send(self, peer, command):
        socket = self.readers.get(peer)
        if socket:
            try:
                await socket.send(json.dumps(command))
                return
            except websockets.exceptions.ConnectionClosed:
                pass
        self.reader_left.emit(peer)

    async def handler(self, websocket, *args):
        peer = uuid4().hex
        self.readers[peer] = websocket
        self.connected.emit(True)
        try:
            async for message in websocket:
                try:
                    data = json.loads(message)
                except (ValueError, UnicodeError):
                    data = None
                if not isinstance(data, dict):
                    await websocket.send(json.dumps({"status": "error", "msg": "无效消息"}))
                    continue
                if data.get("action") == "ping":
                    await websocket.send(json.dumps({"status": "ready", "protocol": 2}))
                elif data.get("action") in ("sync_full_script", "chapter_progress", "chapter_error"):
                    # Only the Qt thread can confirm that the script has been displayed.
                    result = Future()
                    payload = dict(data)
                    payload['_peer'] = peer
                    if 'book_id' not in data and 'request_id' not in data:
                        payload['book_id'] = '旧版单章-' + uuid4().hex[:10]
                    self.command_signal.emit(payload, result)
                    try:
                        reply = await asyncio.wait_for(asyncio.wrap_future(result), 12)
                    except asyncio.TimeoutError:
                        reply = {"status": "error", "msg": "工作台响应超时，请核对当前章节"}
                    if data['action'] == 'sync_full_script':
                        reply['request_id'] = data.get('request_id')
                        await websocket.send(json.dumps(reply))
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.readers.pop(peer, None)
            self.reader_left.emit(peer)
            self.connected.emit(bool(self.readers))

    async def _start_server(self):
        self.loop = asyncio.get_running_loop()
        try:
            async with websockets.serve(self.handler, "127.0.0.1", self.port):
                self.log_signal.emit(f"🚀 WebSocket 服务已启动，正在监听 {self.port} 端口。")
                await asyncio.Future()  
        except Exception as e:
            self.log_signal.emit(f"❌ WebSocket 发生错误: {e}")

    def run(self):
        asyncio.run(self._start_server())

# ================= 3. 设置与赞赏弹窗 =================
class AudioSettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("有声喵 Pro 设置")
        self.setMinimumSize(560, 460)
        p = parent.colors
        self.setStyleSheet(f"""
            QWidget {{ font:14px 'Microsoft YaHei UI'; color:{p['ink']}; }}
            QDialog, QTabWidget::pane {{ background:{p['bg']}; }}
            QComboBox, QKeySequenceEdit, QLineEdit, QAbstractItemView {{
                background:{p['field']}; border:1px solid {p['thumb']}; padding:6px; border-radius:4px; }}
            QKeySequenceEdit QLineEdit {{ border:0; padding:0; }}
            QPushButton {{ background:{p['field']}; border:1px solid {p['thumb']}; padding:7px 16px; border-radius:5px; }}
            QPushButton:default {{ background:{p['accent']}; color:{p['accentInk']}; }}
            QPushButton:hover {{ border-color:{p['accent']}; }}
            QTabWidget::pane {{ border:1px solid {p['border']}; }}
            QTabBar::tab {{ background:{p['side']}; color:{p['sub']}; padding:10px 18px; }}
            QTabBar::tab:selected {{ background:{p['selected']}; color:{p['accent']}; font-weight:bold; }}
        """)
        
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        
        # --- 选项卡 1：音频硬件 ---
        tab_audio = QWidget()
        layout_audio = QFormLayout(tab_audio)
        self.cb_in = QComboBox()
        self.cb_out = QComboBox()
        self.cb_sr = QComboBox()
        self.cb_buf = QComboBox()

        self.devices = sd.query_devices()
        for i, dev in enumerate(self.devices):
            if dev['max_input_channels'] > 0: self.cb_in.addItem(f"{dev['name']}", i)
            if dev['max_output_channels'] > 0: self.cb_out.addItem(f"{dev['name']}", i)

        for sr in ['44100', '48000', '88200', '96000']: self.cb_sr.addItem(sr)
        for buf in ['128', '256', '512', '1024', '2048', '4096']: self.cb_buf.addItem(buf)

        if parent:
            idx_in = self.cb_in.findData(parent.in_device)
            if idx_in >= 0: self.cb_in.setCurrentIndex(idx_in)
            idx_out = self.cb_out.findData(parent.out_device)
            if idx_out >= 0: self.cb_out.setCurrentIndex(idx_out)
            self.cb_sr.setCurrentText(str(parent.sample_rate))
            self.cb_buf.setCurrentText(str(parent.buffer_size))

        layout_audio.addRow("音频输入:", self.cb_in)
        layout_audio.addRow("音频输出:", self.cb_out)
        layout_audio.addRow("采样率:", self.cb_sr)
        layout_audio.addRow("缓冲区:", self.cb_buf)
        
        # --- 选项卡 2：快捷键设置 ---
        tab_keys = QWidget()
        layout_keys = QFormLayout(tab_keys)
        
        self.key_rec = QKeySequenceEdit(self)
        self.key_play = QKeySequenceEdit(self)
        self.key_del = QKeySequenceEdit(self)
        self.key_save = QKeySequenceEdit(self)
        self.key_export = QKeySequenceEdit(self)
        self.key_undo = QKeySequenceEdit(self)
        
        if parent:
            self.key_rec.setKeySequence(QKeySequence(parent.shortcuts.get('rec', 'R')))
            self.key_play.setKeySequence(QKeySequence(parent.shortcuts.get('play', 'Space')))
            self.key_del.setKeySequence(QKeySequence(parent.shortcuts.get('delete', 'Delete')))
            self.key_save.setKeySequence(QKeySequence(parent.shortcuts.get('stop', 'Return')))
            self.key_export.setKeySequence(QKeySequence(parent.shortcuts.get('export', 'Ctrl+S')))
            self.key_undo.setKeySequence(QKeySequence(parent.shortcuts.get('undo', 'Ctrl+Z')))

        layout_keys.addRow("录制 / 停止:", self.key_rec)
        layout_keys.addRow("回听 / 停止:", self.key_play)
        layout_keys.addRow("删除选区或整句:", self.key_del)
        layout_keys.addRow("撤回上一步:", self.key_undo)
        layout_keys.addRow("保存并下一句:", self.key_save)
        layout_keys.addRow("导出分轨:", self.key_export)

        # --- 选项卡 3：导出与缓存设置 ---
        tab_export = QWidget()
        layout_export = QFormLayout(tab_export)
        self.cb_format = QComboBox()
        self.cb_format.addItems(["WAV (推荐，支持标记)", "MP3 (需安装 ffmpeg)"])
        self.cb_naming = QComboBox()
        self.cb_naming.addItems(["自动命名 (作品_章节_角色_CV)", "自定义名称"])
        
        self.le_cache = QLineEdit()
        if parent: 
            self.cb_format.setCurrentIndex(0 if parent.export_format == "WAV" else 1)
            self.cb_naming.setCurrentIndex(0 if parent.export_naming == "Auto" else 1)
            self.le_cache.setText(parent.cache_dir)
            
        btn_browse = QPushButton("浏览")
        btn_browse.clicked.connect(self.browse_cache)
        cache_layout = QHBoxLayout()
        cache_layout.addWidget(self.le_cache)
        cache_layout.addWidget(btn_browse)

        layout_export.addRow("音频格式:", self.cb_format)
        layout_export.addRow("文件命名:", self.cb_naming)
        layout_export.addRow("录音缓存目录:", cache_layout)

        # --- 选项卡 4：界面与窗口 ---
        tab_ui = QWidget()
        layout_ui = QFormLayout(tab_ui)
        self.cb_ui_scale = QComboBox()
        self.cb_window_size = QComboBox()

        for label, scale in UI_SCALE_OPTIONS:
            self.cb_ui_scale.addItem(label, scale)

        for label, width, height in WINDOW_PRESETS:
            self.cb_window_size.addItem(label, (width, height))

        if parent:
            scale_idx = self.cb_ui_scale.findData(parent.ui_scale)
            if scale_idx >= 0:
                self.cb_ui_scale.setCurrentIndex(scale_idx)

            current_size = (parent.window_width, parent.window_height)
            size_idx = self.cb_window_size.findData(current_size)
            if size_idx >= 0:
                self.cb_window_size.setCurrentIndex(size_idx)
            else:
                self.cb_window_size.addItem(f"{current_size[0]} x {current_size[1]} 当前", current_size)
                self.cb_window_size.setCurrentIndex(self.cb_window_size.count() - 1)

        ui_hint = QLabel("4K 显示器建议使用 150% 缩放和 1920 x 1200 窗口。保存后立即生效。")
        ui_hint.setWordWrap(True)
        layout_ui.addRow("界面缩放:", self.cb_ui_scale)
        layout_ui.addRow("窗口尺寸:", self.cb_window_size)
        layout_ui.addRow("", ui_hint)

        self.tabs.addTab(tab_audio, "音频")
        self.tabs.addTab(tab_keys, "快捷键")
        self.tabs.addTab(tab_export, "导出与缓存")
        self.tabs.addTab(tab_ui, "界面")
        layout.addWidget(self.tabs)

        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn_box.button(QDialogButtonBox.Ok).setText("保存")
        btn_box.button(QDialogButtonBox.Cancel).setText("取消")
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def browse_cache(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择单句缓存存放目录", self.le_cache.text())
        if dir_path:
            self.le_cache.setText(dir_path)

    def get_settings(self):
        return {
            'in_device': self.cb_in.currentData(),
            'out_device': self.cb_out.currentData(),
            'sample_rate': int(self.cb_sr.currentText()),
            'buffer_size': int(self.cb_buf.currentText()),
            'shortcuts': {
                'rec': self.key_rec.keySequence().toString(),
                'play': self.key_play.keySequence().toString(),
                'delete': self.key_del.keySequence().toString(),
                'stop': self.key_save.keySequence().toString(),
                'export': self.key_export.keySequence().toString(),
                'undo': self.key_undo.keySequence().toString()
            },
            'export_format': "WAV" if self.cb_format.currentIndex() == 0 else "MP3",
            'export_naming': "Auto" if self.cb_naming.currentIndex() == 0 else "Custom",
            'cache_dir': self.le_cache.text(),
            'ui_scale': float(self.cb_ui_scale.currentData()),
            'window_size': self.cb_window_size.currentData()
        }

class SponsorDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("💖 赞赏与支持")
        self.setFixedSize(500, 380)
        self.setStyleSheet("""
            QDialog { background-color: #1a1a1c; color: #fff; border: 1px solid #333; }
            QLabel { color: #d1d1d1; font-family: "Microsoft YaHei", sans-serif; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(20)

        lbl_thanks = QLabel(
            "<h2 style='color: #ffb86c; text-align: center; margin-bottom: 5px;'>感谢您的使用！</h2>"
            "<p style='text-align: center; font-size: 14px; line-height: 1.5;'>"
            "有声喵 Pro 致力于打造最纯粹、最高效的配音工作流。<br>"
            "如果这款工具极大地提升了你的工作效率，帮你省下了宝贵的时间，<br>"
            "欢迎请作者喝杯咖啡 ☕ 你的支持是我持续维护更新的最大动力！"
            "</p>"
        )
        lbl_thanks.setAlignment(Qt.AlignCenter)
        layout.addWidget(lbl_thanks)

        qr_layout = QHBoxLayout()
        qr_layout.setSpacing(30)
        
        vbox_wx = QVBoxLayout()
        vbox_wx.setAlignment(Qt.AlignCenter)
        lbl_wx_img = QLabel()
        lbl_wx_img.setFixedSize(180, 180)
        lbl_wx_img.setStyleSheet("background-color: #232326; border: 2px solid #2b9b8b; border-radius: 8px;")
        lbl_wx_img.setAlignment(Qt.AlignCenter)
        
        wechat_image = resource_path("wechat.png")
        if os.path.exists(wechat_image):
            lbl_wx_img.setPixmap(QPixmap(wechat_image).scaled(176, 176, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            lbl_wx_img.setText("请在此处放入\n微信收款码\n(wechat.png)")
            
        lbl_wx_text = QLabel("🟢 微信赞赏")
        lbl_wx_text.setAlignment(Qt.AlignCenter)
        lbl_wx_text.setStyleSheet("font-size: 15px; font-weight: bold; margin-top: 10px;")
        vbox_wx.addWidget(lbl_wx_img)
        vbox_wx.addWidget(lbl_wx_text)

        vbox_ali = QVBoxLayout()
        vbox_ali.setAlignment(Qt.AlignCenter)
        lbl_ali_img = QLabel()
        lbl_ali_img.setFixedSize(180, 180)
        lbl_ali_img.setStyleSheet("background-color: #232326; border: 2px solid #0984e3; border-radius: 8px;")
        lbl_ali_img.setAlignment(Qt.AlignCenter)
        
        alipay_image = resource_path("alipay.png")
        if os.path.exists(alipay_image):
            lbl_ali_img.setPixmap(QPixmap(alipay_image).scaled(176, 176, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            lbl_ali_img.setText("请在此处放入\n支付宝收款码\n(alipay.png)")

        lbl_ali_text = QLabel("🔵 支付宝赞赏")
        lbl_ali_text.setAlignment(Qt.AlignCenter)
        lbl_ali_text.setStyleSheet("font-size: 15px; font-weight: bold; margin-top: 10px;")
        vbox_ali.addWidget(lbl_ali_img)
        vbox_ali.addWidget(lbl_ali_text)

        qr_layout.addStretch()
        qr_layout.addLayout(vbox_wx)
        qr_layout.addLayout(vbox_ali)
        qr_layout.addStretch()

        layout.addLayout(qr_layout)

# ================= 4. 主界面 =================
class YoushengmiaoProUI(StudioWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"有声喵 Pro v{VERSION}  |  专业录音工作台  |  绘可  QQ 群：1061336495")
        icon_image = resource_path("icon.png")
        if os.path.exists(icon_image):
            self.setWindowIcon(QIcon(icon_image))

        self.config_file = os.path.join(app_dir(), "yousheng_config.json")
        self.last_save_dir = os.path.expanduser("~")
        self.last_selected_cv = None 
        self.light = False
        self.full_script = False
        self.auto_next = False
        self.book_titles = {}
        self.book_name = ""
        self.reader_peer = None
        self.navigation = None
        self.chapter_timer = QTimer(self)
        self.chapter_timer.setSingleShot(True)
        self.chapter_timer.timeout.connect(lambda: self.cancel_navigation("跳章超时，请核对阅读页后重新推送。"))
        self.ui_scale = 1.25
        self.window_width = 1440
        self.window_height = 1000
        
        self.shortcuts = {
            "rec": "R", "play": "Space", "delete": "Delete", 
            "stop": "Return", "export": "Ctrl+S", "undo": "Ctrl+Z"
        }
        self.export_format = "WAV"
        self.export_naming = "Auto"
        # 默认缓存路径设为用户目录下的 YSM_Cache
        self.cache_dir = os.path.join(os.path.expanduser("~"), "YSM_Cache")
        self.undo_stack = []
        
        self.load_config()

        self.in_device = sd.default.device[0]
        self.out_device = sd.default.device[1]
        self.sample_rate = 48000
        self.buffer_size = 1024

        self.state = 'IDLE' 
        self.is_playing = False
        self.book_id = ""
        self.current_chapter = ""
        self.dirty = False
        self.active_cv = None
        self.script_lines = [] 
        self.current_line_idx = -1
        self.recorded_takes = [] 
        self.temp_buffer = []        
        self.stream = None

        self.setup_ui()
        self.apply_ui_preferences(resize_window=True)
        self.bind_shortcuts()
        self.init_audio_stream()
        
        self.ws_thread = WSServerThread(port=8766)
        self.ws_thread.log_signal.connect(self.log_msg)
        self.ws_thread.connected.connect(self.update_connection)
        self.ws_thread.reader_left.connect(self.reader_disconnected)
        self.ws_thread.command_signal.connect(self.handle_ws_command)
        self.ws_thread.start()

        self.timer = QTimer()
        self.timer.timeout.connect(self.update_waveform)
        self.timer.start(30)

    def load_config(self):
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    conf = json.load(f)
                    self.last_save_dir = conf.get("last_save_dir", self.last_save_dir)
                    self.last_selected_cv = conf.get("last_cv", None)
                    self.shortcuts.update(conf.get("shortcuts", {}))
                    self.export_format = conf.get("export_format", "WAV")
                    self.export_naming = conf.get("export_naming", "Auto")
                    self.cache_dir = conf.get("cache_dir", self.cache_dir)
                    self.light = conf.get("theme") == "light"
                    self.full_script = conf.get("view") == "script"
                    self.auto_next = conf.get("auto_next") is True
                    titles = conf.get("book_titles")
                    if isinstance(titles, dict):
                        self.book_titles = {k: v for k, v in titles.items() if isinstance(v, str) and v.strip()}
                    self.ui_scale = max(1.0, min(2.0, float(conf.get("ui_scale", self.ui_scale))))
                    self.window_width = int(conf.get("window_width", self.window_width))
                    self.window_height = int(conf.get("window_height", self.window_height))
            except: pass

    def save_config(self):
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump({
                    "last_save_dir": self.last_save_dir,
                    "last_cv": self.last_selected_cv,
                    "shortcuts": self.shortcuts,
                    "export_format": self.export_format,
                    "export_naming": self.export_naming,
                    "cache_dir": self.cache_dir,
                    "theme": "light" if self.light else "dark",
                    "view": "script" if self.full_script else "studio",
                    "auto_next": self.auto_next,
                    "book_titles": self.book_titles,
                    "ui_scale": self.ui_scale,
                    "window_width": self.window_width,
                    "window_height": self.window_height
                }, f)
        except: pass

    def scaled(self, value):
        return max(1, int(round(value * self.ui_scale)))

    def bind_shortcuts(self):
        if hasattr(self, 'sc_rec'):
            self.sc_rec.setKey(QKeySequence(self.shortcuts['rec']))
            self.sc_play.setKey(QKeySequence(self.shortcuts['play']))
            self.sc_del.setKey(QKeySequence(self.shortcuts['delete']))
            self.sc_stop.setKey(QKeySequence(self.shortcuts['stop']))
            self.sc_exp.setKey(QKeySequence(self.shortcuts['export']))
            self.sc_undo.setKey(QKeySequence(self.shortcuts['undo']))
        else:
            self.sc_rec = QShortcut(QKeySequence(self.shortcuts['rec']), self)
            self.sc_rec.activated.connect(self.action_toggle_record)
            
            self.sc_play = QShortcut(QKeySequence(self.shortcuts['play']), self)
            self.sc_play.activated.connect(self.action_play_current)
            
            self.sc_stop = QShortcut(QKeySequence(self.shortcuts['stop']), self)
            self.sc_stop.activated.connect(self.action_save_and_next)
            
            self.sc_exp = QShortcut(QKeySequence(self.shortcuts['export']), self)
            self.sc_exp.activated.connect(self.action_export)
            
            self.sc_del = QShortcut(QKeySequence(self.shortcuts['delete']), self)
            self.sc_del.activated.connect(self.action_delete)

            self.sc_undo = QShortcut(QKeySequence(self.shortcuts['undo']), self)
            self.sc_undo.activated.connect(self.action_undo)
            
        self.btn_rec.setToolTip(f"开始/停止覆盖录制 [{self.shortcuts['rec']}]")
        self.btn_play_current.setToolTip(f"播放/停止当前音频 [{self.shortcuts['play']}]")
        self.btn_delete.setToolTip(f"删除选区/整段音频 [{self.shortcuts['delete']}]")
        self.btn_undo.setToolTip(f"撤回上一步操作 [{self.shortcuts['undo']}]")
        self.btn_stop.setToolTip(f"保存并切入下一句 [{self.shortcuts['stop']}]")
        self.btn_export.setToolTip(f"导出分轨音频文件 [{self.shortcuts['export']}]")
        self.btn_merge.setToolTip("选择多个单章音频合并为一个文件")
        self.btn_settings.setToolTip("开启设置菜单")
        for shortcut in (self.sc_rec, self.sc_play, self.sc_del, self.sc_stop, self.sc_exp, self.sc_undo):
            shortcut.setAutoRepeat(False)
        self.refresh_status()

    def update_scrollbar_from_plot(self):
        if getattr(self, '_updating_scroll', False): return
        self._updating_scroll = True
        
        view_rect = self.plot_widget.viewRange()[0]
        x_min, x_max = view_rect
        view_width = x_max - x_min
        
        total_time = max(5.0, view_width)
        if hasattr(self, 'current_audio_array') and len(self.current_audio_array) > 0:
            total_time = max(total_time, len(self.current_audio_array) / self.sample_rate)
            
        max_scroll = max(0, total_time - view_width)
        
        self.scrollbar.setMinimum(0)
        self.scrollbar.setMaximum(int(max_scroll * 1000))
        self.scrollbar.setPageStep(int(view_width * 1000))
        self.scrollbar.setValue(int(x_min * 1000))
        self._updating_scroll = False

    def update_plot_from_scrollbar(self, value):
        if getattr(self, '_updating_scroll', False): return
        self._updating_scroll = True
        
        val = value / 1000.0
        view_rect = self.plot_widget.viewRange()[0]
        view_width = view_rect[1] - view_rect[0]
        
        self.plot_widget.setXRange(val, val + view_width, padding=0)
        self._updating_scroll = False

    def plot_samples(self, samples):
        step = max(1, self.sample_rate // self.ui_sample_rate)
        visual = samples[::step, 0]
        self.curve.setData(x=np.arange(len(visual)) * step / self.sample_rate, y=visual)

    def refresh_audio_plot(self):
        if not hasattr(self, 'current_audio_array') or len(self.current_audio_array) == 0:
            self.curve.setData(x=[], y=[])
            self.plot_widget.setXRange(0, 5.0, padding=0)
        else:
            self.plot_samples(self.current_audio_array)
        self.update_scrollbar_from_plot()

    # ================= 动态 CV 切换与记忆逻辑 =================
    def has_unsaved(self):
        return self.dirty or self.state in ('RECORDING', 'RECORDING_OVERWRITE')

    def chapter_finished(self):
        if not self.reader_peer:
            QMessageBox.information(self, "本章完成", "本章已录完。请在阅读页使用新版脚本连接并推送下一章。")
        elif self.auto_next and all(t.get('cached') for t in self.saved_rows.values()):
            self.request_chapter('cv')
        else:
            self.chapter_options(completed=True)

    def chapter_options(self, checked=False, *, completed=False):
        if not self.script_lines or self.navigation:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('本章完成' if completed else '书名与跳章')
        dialog.setMinimumWidth(450)
        dialog.setMaximumWidth(650)
        p = self.colors
        dialog.setStyleSheet(f"""
            QDialog {{ background:{p['bg']}; }}
            QWidget {{ color:{p['ink']}; font:15px 'Microsoft YaHei UI'; }}
            QLineEdit, QPushButton {{ background:{p['field']}; border:1px solid {p['thumb']};
                padding:8px 12px; border-radius:5px; }}
            QPushButton:hover {{ border-color:{p['accent']}; }}
            QPushButton:disabled {{ color:{p['muted']}; }}
            QPushButton#primary:enabled {{ background:{p['accent']}; color:{p['accentInk']}; }}
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        cv = self.active_cv or self.last_selected_cv
        def note(text):
            message = QLabel()
            message.setTextFormat(Qt.PlainText)
            message.setText(text)
            message.setWordWrap(True)
            layout.addWidget(message)
            return message

        if completed:
            heading = note(f"{cv} · 本章 {len(self.target_rows)} 句已录完")
            heading.setStyleSheet(f"color:{p['ok']}; font-size:19px; font-weight:bold;")
        note(self.current_chapter)
        title = QLineEdit(self.book_name)
        title.setMaxLength(150)
        title.setPlaceholderText("输入书名，按作品记忆")
        form = QFormLayout()
        form.addRow("书名", title)
        layout.addLayout(form)
        auto = QCheckBox("录完本章，自动跳到有当前 CV 台词的下一章")
        auto.setChecked(self.auto_next)
        layout.addWidget(auto)
        if not self.reader_peer:
            note("请用 v6.2 或更高版本的剧本输送机重新推送，启用跳章。")
        elif self.has_unsaved():
            note("请先保存当前录音。")
        elif any(not t.get('cached') for t in self.saved_rows.values()):
            note("本章有仅保存在内存里的录音，建议先导出。")
        else:
            note("已保存的录音留在待导出列表，跳章不会自动导出。")
        row = QHBoxLayout()
        layout.addLayout(row)
        stay = QPushButton("留在本章" if completed else "保存设置")
        next_one = QPushButton("下一章")
        next_cv = QPushButton("跳到我的下一章")
        next_cv.setObjectName("primary")
        for code, button in enumerate((stay, next_one, next_cv), 1):
            button.clicked.connect(lambda _, n=code: dialog.done(n))
            row.addWidget(button)
        stay.setDefault(True)
        next_one.setEnabled(bool(self.reader_peer and not self.has_unsaved()))
        next_cv.setEnabled(bool(cv and next_one.isEnabled()))
        choice = dialog.exec_()
        if not choice:
            return
        self.auto_next = auto.isChecked()
        self.book_name = title.text().strip()
        if self.book_name:
            self.book_titles[self.book_id] = self.book_name
        else:
            self.book_titles.pop(self.book_id, None)
        self.save_config()
        self.layout_view()
        if choice in (2, 3):
            self.request_chapter('cv' if choice == 3 else 'next')

    def request_chapter(self, mode):
        cv = self.active_cv or self.last_selected_cv
        if (not self.reader_peer or self.navigation or self.has_unsaved()
                or (mode == 'cv' and not cv)):
            return
        self.action_stop_playback_and_recording()
        self.rewind()
        self.navigation = dict(action='navigate_chapter', mode=mode, cv=cv,
                               book_id=self.book_id, chapter=self.current_chapter,
                               navigation_id=uuid4().hex)
        self.nav_status.setText(f'正在查找有 {cv} 台词的下一章…' if mode == 'cv' else '正在载入下一章…')
        self.cancel_nav.show()
        self.nav_box.show()
        self.chapter_timer.start(25000)
        self.refresh_status()
        self.ws_thread.send_to_reader(self.reader_peer, self.navigation)

    def matches_navigation(self, data):
        return (self.navigation is not None and self.reader_peer == data.get('_peer')
                and data.get('navigation_id') == self.navigation['navigation_id'])

    def navigation_update(self, data):
        if not self.matches_navigation(data):
            return
        message = str(data.get('msg') or '跳章失败，请检查阅读页。')[:180]
        if data['action'] == 'chapter_error':
            self.end_navigation(message)
        else:
            self.nav_status.setText(message)
            self.chapter_timer.start(25000)

    def reader_disconnected(self, peer):
        if self.reader_peer == peer:
            self.reader_peer = None
            if self.navigation:
                self.end_navigation("原阅读页已断开，工作台保留原章，请重新连接并推送。")

    def cancel_navigation(self, reason):
        if self.navigation:
            self.ws_thread.send_to_reader(self.reader_peer, {
                'action': 'cancel_navigation', 'navigation_id': self.navigation['navigation_id']})
            self.end_navigation(reason)

    def end_navigation(self, message=''):
        self.chapter_timer.stop()
        self.navigation = None
        self.nav_box.setVisible(bool(message))
        self.cancel_nav.hide()
        if message:
            self.nav_status.setText(message)
            self.log_msg(message)
        self.refresh_status()

    def handle_ws_command(self, data, result):
        if not result.set_running_or_notify_cancel():
            return
        try:
            if data.get('action') in ('chapter_error', 'chapter_progress'):
                self.navigation_update(data)
                reply = {}
            else:
                reply = self.load_script(data)
        except Exception as exc:
            if self.matches_navigation(data):
                self.end_navigation(str(exc))
            self.log_msg(f"未载入剧本：{exc}")
            reply = {"status": "error", "msg": str(exc)}
        result.set_result(reply)

    def load_script(self, data):
        if self.has_unsaved() or QApplication.activeModalWidget():
            raise ValueError("请先保存当前录音或关闭工作台对话框，再重试")
        book = data.get('book_id')
        chapter = data.get('chapter')
        lines = data.get('lines')
        if not all(isinstance(x, str) and x.strip() and len(x) <= 512 for x in (book, chapter)):
            raise ValueError("缺少有效的作品或章节标识")
        if not isinstance(lines, list) or not lines or not all(
            isinstance(line, dict) and all(isinstance(line.get(k), str) for k in ('cv','role','text'))
            and line['text'].strip() for line in lines
        ):
            raise ValueError("台词为空或格式错误")
        cvs = sorted({line['cv'] for line in lines if line['cv'] and line['role'] != '旁白'})
        if self.navigation or 'navigation_id' in data:
            if not self.matches_navigation(data):
                raise ValueError("换章请求已取消或其他阅读页正在换章，请重新推送。")
            if book != self.book_id or chapter == self.current_chapter:
                raise ValueError("作品或章节不匹配，已保留原章。")
            if self.navigation['mode'] == 'cv' and self.navigation['cv'] not in cvs:
                raise ValueError("未检测到指定 CV，已保留原章。")
        # One pending manuscript per book/chapter. Insertions also shift take positions.
        revision = tuple((line['role'], line['cv'], line['text']) for line in lines)
        pending = next((take for take in self.recorded_takes
                        if take['book'] == book and take['chapter'] == chapter), None)
        if pending and pending['revision'] != revision:
            raise ValueError(f"《{chapter}》已改稿，旧稿仍有待导出录音。请先导出旧稿，再推送新版。")
        self.action_stop_playback_and_recording()
        with QSignalBlocker(self.cues), QSignalBlocker(self.script_list):
            self.cues.clear()
            self.script_list.clear()
        self.current_line_idx = -1
        self.revision = pending['revision'] if pending else revision
        self.end_navigation()
        self.reader_peer = data.get('_peer') if data.get('can_navigate') is True else None
        title = data.get('book_name')
        if isinstance(title, str) and 0 < len(title.strip()) <= 150 and title.strip() != book:
            self.book_titles.setdefault(book, title.strip())
        self.book_name = self.book_titles.get(book, '')
        self.book_id, self.current_chapter, self.script_lines = book, chapter, lines
        preferred = self.last_selected_cv or (cvs[0] if cvs else None)
        with QSignalBlocker(self.cv_selector):
            self.cv_selector.clear()
            self.cv_selector.addItems(cvs)
            self.cv_selector.setCurrentIndex(cvs.index(preferred) if preferred in cvs else -1)
            self.cv_selector.setPlaceholderText("选择 CV" if cvs else "无可用 CV")
        self.on_cv_changed(self.cv_selector.currentText())
        if not self.active_cv and self.book_name:
            self.save_config()
        self.log_msg(f"已载入 {chapter}，{len(lines)} 句，{len(cvs)} 位 CV")
        return {"status": "loaded", "chapter": chapter, "book_id": book,
                "line_count": len(lines), "cv_count": len(cvs)}

    def on_cv_changed(self, selected_cv):
        if self.has_unsaved() or self.navigation:
            with QSignalBlocker(self.cv_selector):
                self.cv_selector.setCurrentIndex(self.cv_selector.findText(self.active_cv or ""))
            self.guide.setText("请先停止并保存当前录音，再切换 CV。")
            self.guide.show()
            return
        self.action_stop_playback_and_recording()
        self.active_cv = selected_cv
        self.current_line_idx = -1
        self.position.setText(f"剧本   共 {len(self.script_lines)} 句")
        self.load_take_for_line(-1)
        self.btn_rec.setEnabled(bool(selected_cv))
        self.guide.setVisible(not selected_cv)
        if selected_cv:
            self.last_selected_cv = selected_cv
            self.save_config()
        else:
            who = self.last_selected_cv or "可用 CV"
            self.guide.setText(f"本章没有 {who} 的台词，已暂停录制。可手动选择其他 CV。")
        self.populate_lists()
        self.log_msg(f"当前 CV：{selected_cv or '未选择'}，{self.cues.count()} 句")
        self.jump_to_next_target(0)
        self.stack.currentWidget().setFocus()

    def on_line_selection_changed(self, current_item, previous_item):
        if not current_item: return
        new_row = self.script_list.row(current_item)
        prev_row = self.script_list.row(previous_item) if previous_item else -1

        if self.has_unsaved():
            reply = QMessageBox.warning(
                self, "未保存提示", "录音未保存，切换将丢失数据！是否执意切换？", 
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                with QSignalBlocker(self.script_list):
                    self.script_list.setCurrentRow(prev_row)
                self.sync_selection()
                self.reveal_current()
                return

        self.action_stop_playback_and_recording()
        self.current_line_idx = new_row
        self.load_take_for_line(new_row)
        self.display_line()

    def matches_line(self, take, index):
        if not 0 <= index < len(self.script_lines):
            return False
        line = self.script_lines[index]
        return (take['book'] == self.book_id and take['chapter'] == self.current_chapter
                and take['line_idx'] == index and take['cv'] == line['cv']
                and take['role'] == line['role'] and take['line_text'] == line['text'])

    def remove_current_take(self):
        self.recorded_takes = [t for t in self.recorded_takes if not self.matches_line(t, self.current_line_idx)]

    def load_take_for_line(self, line_idx):
        self.dirty = False
        self.undo_stack.clear() 
        self.state = 'IDLE'
        self.temp_buffer = []
        self.play_line.hide()
        self.region.hide()
        self.is_dragging_region = False
        self.plot_widget.setXRange(0, 5.0, padding=0)

        take = next((t for t in self.recorded_takes if self.matches_line(t, line_idx)), None)
        
        if take:
            self.current_audio_array = take['audio']
            self.state = 'EDITING'
            self.refresh_audio_plot()
            self.play_line.setValue(0)
            self.play_line.show()
        else:
            if hasattr(self, 'current_audio_array'):
                del self.current_audio_array
            self.refresh_audio_plot()
            self.play_line.setValue(0)
            self.play_line.show()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress and obj in (
                self.script_list, self.cues, self.reader, self.plot_widget, self.plot_widget.viewport()):
            if event.key() == Qt.Key_Up:
                self.action_jump_prev_cv()
                return True 
            elif event.key() == Qt.Key_Down:
                self.action_jump_next_cv()
                return True 

        if hasattr(self, 'plot_widget') and obj == self.plot_widget.viewport() and self.state == 'EDITING':
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                scene_pos = self.plot_widget.mapToScene(event.pos())
                view_pos = self.plot_widget.plotItem.vb.mapSceneToView(scene_pos)
                self.drag_start_x = max(0, min(view_pos.x(), len(self.current_audio_array) / self.sample_rate))
                self.is_dragging_region = True
                self.region.setRegion([self.drag_start_x, self.drag_start_x])
                self.region.show()
                return True
            
            elif event.type() == QEvent.MouseMove and getattr(self, 'is_dragging_region', False):
                scene_pos = self.plot_widget.mapToScene(event.pos())
                view_pos = self.plot_widget.plotItem.vb.mapSceneToView(scene_pos)
                current_x = view_pos.x()
                
                max_time = len(getattr(self, 'current_audio_array', [])) / self.sample_rate
                start_x_clamp = max(0, min(max_time, self.drag_start_x))
                current_x_clamp = max(0, min(max_time, current_x))
                
                self.region.setRegion([min(start_x_clamp, current_x_clamp), max(start_x_clamp, current_x_clamp)])
                return True
            
            elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                self.is_dragging_region = False
                minX, maxX = self.region.getRegion()
                if (maxX - minX) < 0.02:
                    self.region.hide()
                    self.play_line.setValue(minX)
                    self.play_line.show()
                self.refresh_status()
                return True

        return super().eventFilter(obj, event)

    def action_jump_prev_cv(self):
        for i in range(self.current_line_idx - 1, -1, -1):
            if self.script_lines[i].get('is_target'):
                self.script_list.setCurrentRow(i)
                return

    def action_jump_next_cv(self):
        for i in range(self.current_line_idx + 1, len(self.script_lines)):
            if self.script_lines[i].get('is_target'):
                self.script_list.setCurrentRow(i)
                return

    def jump_to_next_target(self, start_idx):
        remaining = [i for i in self.target_rows if i not in self.saved_rows
                     and self.cue_status(i)[0] != '已导出']
        if start_idx and not remaining:
            self.chapter_finished()
            return
        if self.target_rows:
            candidates = remaining or list(self.target_rows)
            row = next((i for i in candidates if i >= start_idx), candidates[0])
            self.script_list.setCurrentRow(row)
            self.script_list.scrollToItem(self.script_list.item(row), QAbstractItemView.PositionAtCenter)

    def log_msg(self, msg):
        self.log_box.append(f"[{QTime.currentTime().toString('HH:mm:ss')}] {escape(str(msg))}")
        self.log_box.moveCursor(QTextCursor.End)

    def init_audio_stream(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
        self.input_error = ''
        try:
            sd.default.device = (self.in_device, self.out_device)
            sd.default.samplerate = self.sample_rate
            sd.default.blocksize = self.buffer_size
            self.stream = sd.InputStream(channels=1, callback=self.audio_callback)
            self.stream.start()
        except Exception as e:
            self.stream = None
            self.input_error = str(e)
            self.log_msg(f"硬件引擎启动失败: {e}")
        self.alert.setText("麦克风不可用，请在设置中检查输入设备和采样率。")
        self.alert.setToolTip(self.input_error)
        self.alert.setVisible(bool(self.input_error))
        self.refresh_status()

    def audio_callback(self, indata, frames, time, status):
        if self.state in ['RECORDING', 'RECORDING_OVERWRITE']:
            self.temp_buffer.append(indata.copy())

    def update_waveform(self):
        if self.state in ['RECORDING', 'RECORDING_OVERWRITE'] and self.temp_buffer:
            new_audio = np.concatenate(self.temp_buffer, axis=0)
            current_time = self.record_start_time + (len(new_audio) / self.sample_rate)
            
            if getattr(self, 'punch_end_time', None) and current_time >= self.punch_end_time:
                self.action_toggle_record() 
                return

            self.play_line.setValue(current_time)
            
            if self.state == 'RECORDING_OVERWRITE':
                start_idx = int(self.record_start_time * self.sample_rate)
                disp_audio = self.current_audio_array.copy()
                if start_idx + len(new_audio) > len(disp_audio):
                    pad = np.zeros((start_idx + len(new_audio) - len(disp_audio), 1), dtype=np.float32)
                    disp_audio = np.concatenate([disp_audio, pad])
                disp_audio[start_idx:start_idx+len(new_audio)] = new_audio
                self.plot_samples(disp_audio)
            else:
                self.plot_samples(new_audio)
            
            view_rect = self.plot_widget.viewRange()[0]
            x_min, x_max = view_rect
            if current_time > x_min + (x_max - x_min) * 0.9:
                shift = current_time - (x_min + (x_max - x_min) * 0.9)
                self.plot_widget.setXRange(x_min + shift, x_max + shift, padding=0)

        elif self.is_playing and getattr(self, 'play_start_time', 0) > 0:
            elapsed = time.time() - self.play_start_time
            current_x = self.play_start_x + elapsed
            if current_x >= self.play_end_x:
                self.play_line.hide()
                self.is_playing = False
                self.play_start_time = 0
                self.rewind()
                self.refresh_status()
            else:
                self.play_line.setValue(current_x)
                left, right = self.plot_widget.viewRange()[0]
                if current_x < left or current_x > right:
                    self.plot_widget.setXRange(current_x, current_x + right - left, padding=0)

    def rewind(self):
        self.play_line.setValue(0)
        self.play_line.show()
        left, right = self.plot_widget.viewRange()[0]
        self.plot_widget.setXRange(0, right - left, padding=0)

    def action_open_settings(self, *args):
        dialog = AudioSettingsDialog(self)
        if dialog.exec_():
            settings = dialog.get_settings()
            if settings['sample_rate'] != self.sample_rate and (self.recorded_takes or self.has_unsaved()):
                QMessageBox.warning(self, "采样率未修改", "请先导出待处理录音，再修改采样率。")
                return
            if settings['sample_rate'] != self.sample_rate:
                self.load_take_for_line(self.current_line_idx)
            self.in_device = settings['in_device']
            self.out_device = settings['out_device']
            self.sample_rate = settings['sample_rate']
            self.buffer_size = settings['buffer_size']
            self.shortcuts = settings['shortcuts']
            self.export_format = settings['export_format']
            self.export_naming = settings['export_naming']
            self.cache_dir = settings['cache_dir']
            self.ui_scale = settings['ui_scale']
            self.window_width, self.window_height = settings['window_size']
            self.save_config()
            self.apply_ui_preferences(resize_window=True)
            self.bind_shortcuts()
            self.init_audio_stream()

    def action_show_sponsor(self, *args):
        dialog = SponsorDialog(self)
        dialog.exec_()

    def action_stop_playback_and_recording(self):
        if self.is_playing:
            sd.stop()
            self.is_playing = False
        self.refresh_status()

    def action_delete(self, *args):
        if not self.btn_delete.isEnabled():
            return
        if self.state != 'EDITING' or not hasattr(self, 'current_audio_array'): return
        minX, maxX = self.region.getRegion()
        start_idx, end_idx = round(minX * self.sample_rate), round(maxX * self.sample_rate)
        partial = (self.region.isVisible() and maxX - minX >= 0.02 and
                   (start_idx > 0 or end_idx < len(self.current_audio_array)))
        if not partial:
            answer = QMessageBox.warning(
                self, "删除整句录音", "删除本句全部音频并从待导出列表移除？换句后无法撤回。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.action_stop_playback_and_recording()
        self.undo_stack.append(self.current_audio_array.copy())
        self.region.hide()
        if partial:
            self.current_audio_array = np.concatenate([self.current_audio_array[:start_idx], self.current_audio_array[end_idx:]], axis=0)
            self.refresh_audio_plot()
            self.play_line.setValue(minX)
            self.play_line.show()
            self.dirty = True
            self.log_msg("✂️ 已删除选区音频。")
        else:
            self.current_audio_array = np.array([], dtype=np.float32).reshape(0, 1)
            self.refresh_audio_plot()
            self.state = 'IDLE'
            self.play_line.setValue(0)
            self.play_line.show()
            
            self.remove_current_take()
            self.dirty = False
            self.log_msg("🗑️ 已清空整段音频。")

        self.rebuild_status()

    def action_undo(self, *args):
        if not self.btn_undo.isEnabled():
            return
        if not self.undo_stack:
            self.log_msg("⚠️ 没有可以撤回的操作。")
            return
        
        self.action_stop_playback_and_recording()
        previous_audio = self.undo_stack.pop()
        self.current_audio_array = previous_audio
        self.dirty = bool(len(previous_audio))
        if not self.dirty:
            self.state = 'IDLE'
            self.play_line.setValue(0)
            self.remove_current_take()
        else:
            self.state = 'EDITING'

        self.refresh_audio_plot()
        self.region.hide()
        self.rewind()
        self.log_msg("↩️ 已撤回上一步操作。")
        self.rebuild_status()

    def action_toggle_record(self, *args):
        if self.input_error or self.navigation:
            return
        if not self.active_cv or self.current_line_idx < 0:
            self.log_msg("请先载入剧本并选择 CV。")
            return
        if not self.script_lines[self.current_line_idx]['is_target']:
            self.log_msg("请选择当前 CV 的台词后录制。")
            return
        punch = self.is_punch_in()
        self.action_stop_playback_and_recording()

        if self.state in ['RECORDING', 'RECORDING_OVERWRITE']:
            if not self.temp_buffer:
                self.state = 'EDITING' if len(getattr(self, 'current_audio_array', ())) else 'IDLE'
                self.refresh_status()
                return
            
            old_array = self.current_audio_array.copy() if hasattr(self, 'current_audio_array') and len(self.current_audio_array) > 0 else np.array([], dtype=np.float32).reshape(0, 1)
            self.undo_stack.append(old_array)

            new_audio = np.concatenate(self.temp_buffer, axis=0)
            
            if self.state == 'RECORDING_OVERWRITE':
                start_idx = round(self.record_start_time * self.sample_rate)
                if getattr(self, 'punch_end_time', None):
                    max_len = round(self.punch_end_time * self.sample_rate) - start_idx
                    new_audio = new_audio[:max_len]
                
                left_part = self.current_audio_array[:start_idx]
                right_part = self.current_audio_array[start_idx + len(new_audio):]
                self.current_audio_array = np.concatenate([left_part, new_audio, right_part], axis=0)
            else:
                self.current_audio_array = new_audio
                
            self.state = 'EDITING'
            self.dirty = True
            self.refresh_audio_plot()
            self.region.hide()
            self.rewind()
            self.log_msg("⏹️ 录音已结束，标头已重置。")
            
        else:
            self.temp_buffer = [] 
            
            if punch:
                self.state = 'RECORDING_OVERWRITE'
                minX, maxX = self.region.getRegion()
                if self.region.isVisible() and (maxX - minX) >= 0.02:
                    self.record_start_time = minX
                    self.punch_end_time = maxX
                    self.play_line.setValue(minX)
                    self.log_msg(f"⏺️ [穿插录音] 从 {minX:.1f}s 录制到 {maxX:.1f}s")
                else:
                    self.record_start_time = self.play_line.value()
                    self.punch_end_time = None
                    self.log_msg(f"⏺️ [覆盖录音] 从标头 {self.record_start_time:.1f}s 向后覆盖")
            else:
                self.state = 'RECORDING'
                self.record_start_time = 0.0
                self.punch_end_time = None
                self.play_line.setValue(0)
                self.region.hide()
                self.log_msg("⏺️ 正在录音...")

            self.play_line.show()

        self.refresh_status()

    def action_play_current(self, *args):
        if self.navigation:
            return
        if self.state not in ['EDITING', 'IDLE'] or not hasattr(self, 'current_audio_array'): return
        if self.is_playing:
            self.action_stop_playback_and_recording()
            self.rewind()
            self.refresh_status()
            return
        
        minX, maxX = self.region.getRegion()
        if self.region.isVisible() and (maxX - minX) >= 0.02:
            start_time = minX
            end_time = maxX
        else:
            start_time = self.play_line.value()
            end_time = len(self.current_audio_array) / self.sample_rate

        start_idx = int(start_time * self.sample_rate)
        end_idx = int(end_time * self.sample_rate)
        
        target_audio = self.current_audio_array[start_idx:end_idx]
        if not len(target_audio):
            return
        try:
            sd.play(target_audio, self.sample_rate)
        except Exception as error:
            QMessageBox.warning(self, "无法回听", str(error))
            return
        self.is_playing = True
        
        self.play_start_time = time.time()
        self.refresh_status()
        self.play_start_x = start_time
        self.play_end_x = end_time
        self.play_line.setValue(start_time)
        self.play_line.show()

    def action_save_and_next(self, *args, advance=True):
        if not self.dirty or self.current_line_idx < 0 or not self.script_lines[self.current_line_idx]['is_target']:
            return
        if self.state != 'EDITING' or not hasattr(self, 'current_audio_array'): return
        self.action_stop_playback_and_recording()

        if len(self.current_audio_array) == 0:
            self.log_msg("⚠️ 当前音频为空，已跳过保存。")
            self.temp_buffer = [] 
            self.state = 'IDLE'
            self.jump_to_next_target(self.current_line_idx + 1)
            return

        current_data = self.script_lines[self.current_line_idx]
        take = {
            'book': self.book_id, 'chapter': self.current_chapter,
            'revision': self.revision,
            'role': current_data['role'], 'cv': current_data['cv'],
            'line_text': current_data['text'], 'text': current_data['text'][:15] + '...',
            'audio': self.current_audio_array.copy(), 'sample_rate': self.sample_rate,
            'line_idx': self.current_line_idx
        }
        self.remove_current_take()
        self.exported.discard(self.take_key(take))
        self.recorded_takes.append(take)
        self.dirty = False
        if self.cache_dir:
            try:
                take['cached'] = write_wav(cache_path(self.cache_dir, take), self.sample_rate, take['audio'])
            except Exception as exc:
                QMessageBox.warning(self, "缓存失败", f"本句仅保存在内存中，请及时导出。\n{exc}")
        self.temp_buffer = []
        self.state = 'EDITING'
        self.rebuild_status()
        if advance:
            self.jump_to_next_target(self.current_line_idx + 1)

    def closeEvent(self, event):
        if self.has_unsaved() or self.recorded_takes:
            answer = QMessageBox.warning(
                self, "仍有待处理录音", "尚有未保存或未导出的录音，退出后无法从工作台恢复。仍要退出吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        self.cancel_navigation("工作台已关闭。")
        super().closeEvent(event)

    def action_export(self, *args):
        if self.navigation:
            return
        if self.state in ('RECORDING', 'RECORDING_OVERWRITE'):
            self.action_toggle_record()
        if self.dirty:
            if QMessageBox.question(self, "当前录音未保存", "保存当前录音并继续导出？",
                                    QMessageBox.Yes | QMessageBox.Cancel) != QMessageBox.Yes:
                return
            self.action_save_and_next(advance=False)
        if not self.recorded_takes:
            return self.log_msg("没有可导出的录音。")
        save_dir = QFileDialog.getExistingDirectory(self, "选择保存目录", self.last_save_dir)
        if not save_dir:
            return
        prefix = ""
        if self.export_naming == "Custom":
            prefix, ok = QInputDialog.getText(self, "自定义命名", "文件名格式为 作品_前缀_角色_CV")
            if not ok or not prefix.strip():
                return
        self.last_save_dir = save_dir
        self.save_config()
        groups = defaultdict(list)
        for take in self.recorded_takes:
            take['book_name'] = self.book_titles.get(take['book'], '')
            groups[(take['book'], take['role'], take['cv'])].append(take)
        failed, paths, errors = [], [], []
        for key, takes in groups.items():
            try:
                path = export_group(save_dir, key, takes, self.export_format, prefix.strip())
            except Exception as exc:
                failed.extend(takes)
                errors.append(f"{' / '.join(key)}：{exc}")
                self.log_msg(errors[-1])
            else:
                self.exported.update(self.take_key(t) for t in takes)
                paths.append(path.name)
                self.log_msg(f"已导出 {path}")
        self.recorded_takes = failed
        if not any(self.matches_line(t, self.current_line_idx) for t in failed):
            self.load_take_for_line(self.current_line_idx)
        self.rebuild_status()
        summary = f"{self.export_format} 成功 {len(paths)} 组，失败 {len(errors)} 组\n{save_dir}"
        box = QMessageBox(self)
        box.setWindowTitle("导出未全部完成" if errors else "导出完成")
        box.setIcon(QMessageBox.Warning if errors else QMessageBox.Information)
        box.setTextFormat(Qt.PlainText)
        if errors:
            summary += f"\n{len(failed)} 句保留待重试。\n{errors[0]}"
        elif paths:
            summary += f"\n{paths[0]}"
        box.setText(summary)
        box.setDetailedText('\n'.join(paths + errors))
        box.exec_()

    # ================= 附加功能：合并多个单章音频 =================
    def action_merge_audios(self, *args):
        files, _ = QFileDialog.getOpenFileNames(self, "选择要合并的单章 WAV 文件", self.last_save_dir, "WAV Files (*.wav)")
        if not files: return

        # 自然排序，确保第1章在第10章前面
        def natural_sort_key(s):
            return [int(text) if text.isdigit() else text.lower() for text in re.split('([0-9]+)', s)]
        files.sort(key=natural_sort_key)

        save_path, _ = QFileDialog.getSaveFileName(self, "保存合并后的音频", os.path.join(self.last_save_dir, "合并输出_全集.wav"), "WAV Files (*.wav)")
        if not save_path: return

        if not save_path.lower().endswith('.wav'):
            save_path += '.wav'
        try:
            saved = merge_wavs(files, save_path)
        except Exception as exc:
            QMessageBox.warning(self, "未合并", f"未生成文件。\n{exc}")
            return
        self.log_msg(f"音频合并完成：{saved}")
        QMessageBox.information(self, "合并完毕", f"已合并 {len(files)} 个文件并插入双标。\n{saved}")

if __name__ == "__main__":
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)

    splash = startup_screen()
    splash_timer = QElapsedTimer()
    splash_timer.start()
    splash.show()
    app.processEvents()

    window = YoushengmiaoProUI()
    window.show()

    remaining_ms = max(0, 1200 - splash_timer.elapsed())
    QTimer.singleShot(remaining_ms, lambda: splash.finish(window))
        
    sys.exit(app.exec_())
