import sys
import os
import json
import re
import struct
import asyncio
import websockets
import numpy as np
import sounddevice as sd
import datetime
import time
from PyQt5.QtWidgets import *
from PyQt5.QtCore import *
from PyQt5.QtGui import *
import pyqtgraph as pg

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

# ================= 辅助函数：清洗非法文件名字符 =================
def sanitize_filename(name):
    """将字符串中不允许作为文件名的特殊字符替换为下划线"""
    return re.sub(r'[\\/*?:"<>|\n\r\t]', "_", str(name))

# ================= 1. WebSocket 通信 =================
class WSServerThread(QThread):
    log_signal = pyqtSignal(str)
    command_signal = pyqtSignal(dict)

    def __init__(self, port=8766):
        super().__init__()
        self.port = port

    async def handler(self, websocket, *args):
        self.log_signal.emit("🌐 网页前端已成功连接！")
        try:
            async for message in websocket:
                data = json.loads(message)
                self.command_signal.emit(data)
                if data.get("action") == "ping":
                    await websocket.send(json.dumps({"status": "ready", "msg": "Python 宿主已连接"}))
        except websockets.exceptions.ConnectionClosed:
            self.log_signal.emit("❌ 网页前端已断开连接。")

    async def _start_server(self):
        try:
            async with websockets.serve(self.handler, "127.0.0.1", self.port):
                self.log_signal.emit(f"🚀 WebSocket 服务已启动，正在监听 {self.port} 端口。")
                await asyncio.Future()  
        except Exception as e:
            self.log_signal.emit(f"❌ WebSocket 发生错误: {e}")

    def run(self):
        asyncio.run(self._start_server())

# ================= 2. WAV 底层引擎 =================
def append_markers_to_wav(filepath, markers, sample_rate):
    if not markers: return
    with open(filepath, 'r+b') as f:
        f.seek(0, 2)
        cue_chunk_data = struct.pack('<I', len(markers))
        for i, marker in enumerate(markers):
            sample_offset = int(marker['time'] * sample_rate)
            cue_chunk_data += struct.pack('<II4sIII', i+1, sample_offset, b'data', 0, 0, sample_offset)
        cue_chunk = b'cue ' + struct.pack('<I', len(cue_chunk_data)) + cue_chunk_data

        list_chunk_data = b'adtl'
        for i, marker in enumerate(markers):
            name_bytes = marker['name'].encode('utf-8') + b'\x00'
            if len(name_bytes) % 2 != 0: name_bytes += b'\x00'
            labl_chunk = b'labl' + struct.pack('<II', len(name_bytes) + 4, i+1) + name_bytes
            list_chunk_data += labl_chunk
        list_chunk = b'LIST' + struct.pack('<I', len(list_chunk_data)) + list_chunk_data

        f.write(cue_chunk)
        f.write(list_chunk)

        new_file_size = f.tell()
        f.seek(4, 0)
        f.write(struct.pack('<I', new_file_size - 8))

# ================= 3. 设置与赞赏弹窗 =================
class AudioSettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚙️ 设置 (音频 / 快捷键 / 导出 / 界面)")
        self.setMinimumSize(560, 460)
        self.setStyleSheet("""
            QDialog { background-color: #232326; color: #fff; }
            QLabel { color: #d1d1d1; font-size: 14px; }
            QComboBox, QKeySequenceEdit, QLineEdit { background: #1a1a1c; color: #fff; border: 1px solid #444; padding: 6px; border-radius: 4px; font-size: 14px; }
            QPushButton { background: #2b9b8b; color: white; padding: 7px 16px; border-radius: 4px; font-size: 14px; }
            QPushButton:hover { background: #35b3a1; }
            QTabWidget::pane { border: 1px solid #444; border-radius: 4px; }
            QTabBar::tab { background: #1a1a1c; color: #888; padding: 10px 18px; border: 1px solid #333; border-bottom: none; border-top-left-radius: 4px; border-top-right-radius: 4px; font-size: 14px; }
            QTabBar::tab:selected { background: #232326; color: #fff; font-weight: bold; border-color: #444; }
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

        layout_keys.addRow("⏺️ 录制/覆盖:", self.key_rec)
        layout_keys.addRow("▶️ 播放/停止:", self.key_play)
        layout_keys.addRow("🗑️ 删除选区:", self.key_del)
        layout_keys.addRow("↩️ 撤回上一步:", self.key_undo)
        layout_keys.addRow("✅ 保存并下一句:", self.key_save)
        layout_keys.addRow("💾 导出分轨:", self.key_export)

        # --- 选项卡 3：导出与缓存设置 ---
        tab_export = QWidget()
        layout_export = QFormLayout(tab_export)
        self.cb_format = QComboBox()
        self.cb_format.addItems(["WAV (推荐，支持标记)", "MP3 (需安装 ffmpeg)"])
        self.cb_naming = QComboBox()
        self.cb_naming.addItems(["自动命名 (章节_角色_CV)", "自定义名称"])
        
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

        self.tabs.addTab(tab_audio, "🎙️ 音频")
        self.tabs.addTab(tab_keys, "⌨️ 快捷键")
        self.tabs.addTab(tab_export, "📁 导出/缓存")
        self.tabs.addTab(tab_ui, "🖥️ 界面")
        layout.addWidget(self.tabs)

        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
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
class YoushengmiaoProUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("有声喵 - 专业录音工作台 v2.1_by 绘可 qq群：1061336495")
        icon_image = resource_path("icon.png")
        if os.path.exists(icon_image):
            self.setWindowIcon(QIcon(icon_image))

        self.config_file = os.path.join(app_dir(), "yousheng_config.json")
        self.last_save_dir = os.path.expanduser("~")
        self.last_selected_cv = None 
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
        self.current_chapter = "等待网页推送..."
        self.script_lines = [] 
        self.current_line_idx = 0    
        self.recorded_takes = [] 
        self.temp_buffer = []        
        self.stream = None

        self.setup_ui()
        self.apply_ui_preferences(resize_window=True)
        self.bind_shortcuts()
        self.init_audio_stream()
        
        self.ws_thread = WSServerThread(port=8766)
        self.ws_thread.log_signal.connect(self.log_msg)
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
                    self.ui_scale = float(conf.get("ui_scale", self.ui_scale))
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
                    "ui_scale": self.ui_scale,
                    "window_width": self.window_width,
                    "window_height": self.window_height
                }, f)
        except: pass

    def scaled(self, value):
        return max(1, int(round(value * self.ui_scale)))

    def apply_ui_preferences(self, resize_window=False):
        if resize_window:
            self.resize(self.window_width, self.window_height)

        app = QApplication.instance()
        if app:
            font = QFont("Microsoft YaHei")
            font.setPointSize(max(10, int(round(10 * self.ui_scale))))
            app.setFont(font)

        self.setStyleSheet(f"""
            QMainWindow {{ background-color: #1a1a1c; }}
            QWidget {{ color: #d1d1d1; font-family: "Microsoft YaHei", sans-serif; font-size: {self.scaled(13)}px; }}
            QListWidget {{ background-color: #232326; border: none; font-size: {self.scaled(15)}px; outline: none; }}
            QListWidget::item {{ padding: {self.scaled(12)}px; border-bottom: 1px solid #333; }}
            QListWidget::item:selected {{ background-color: #1e3a5f; color: white; border-left: {self.scaled(4)}px solid #89b4fa; }}
            QLineEdit, QTextEdit {{ background-color: #1a1a1c; border: 1px solid #333; border-radius: 4px; padding: {self.scaled(5)}px; color: #fff; }}
            QComboBox {{ background-color: #232326; border: 1px solid #444; border-radius: 4px; padding: {self.scaled(5)}px; color: #fff; }}
            QComboBox::drop-down {{ border: none; }}
        """)

        if hasattr(self, 'cv_selector'):
            self.cv_selector.setFixedWidth(self.scaled(120))
        if hasattr(self, 'log_box'):
            self.log_box.setMaximumHeight(self.scaled(80))
            self.log_box.setStyleSheet(f"background-color: #121212; color: #a6adc8; border: none; font-size: {self.scaled(12)}px;")
        if hasattr(self, 'buttons'):
            for btn in self.buttons:
                btn.setFixedSize(self.scaled(38), self.scaled(38))
        if hasattr(self, 'btn_sponsor'):
            self.btn_sponsor.setFixedSize(self.scaled(38), self.scaled(38))
            self.btn_sponsor.setStyleSheet(self.icon_button_style("rgba(255, 105, 180, 0.2)"))
        if hasattr(self, 'scrollbar'):
            self.scrollbar.setStyleSheet(f"""
                QScrollBar:horizontal {{ height: {self.scaled(12)}px; background: #1a1a1c; border-radius: {self.scaled(6)}px; margin: 0px {self.scaled(5)}px; }}
                QScrollBar::handle:horizontal {{ background: #444; min-width: {self.scaled(20)}px; border-radius: {self.scaled(6)}px; }}
                QScrollBar::handle:horizontal:hover {{ background: #2b9b8b; }}
                QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
            """)
        self.set_record_button_style(self.state in ['RECORDING', 'RECORDING_OVERWRITE'] if hasattr(self, 'state') else False)

    def icon_button_style(self, hover_color="rgba(255, 255, 255, 0.1)", active_color=None):
        background = active_color if active_color else "transparent"
        return f"""
            QPushButton {{ background: {background}; font-size: {self.scaled(20)}px; border: none; border-radius: {self.scaled(6)}px; }}
            QPushButton:hover {{ background: {hover_color}; border-radius: {self.scaled(6)}px; }}
        """

    def set_record_button_style(self, active=False):
        if hasattr(self, 'btn_rec'):
            self.btn_rec.setStyleSheet(self.icon_button_style(active_color="rgba(216, 74, 74, 0.4)" if active else None))

    def setup_ui(self):
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        layout = QVBoxLayout(main_widget)

        top_bar = QHBoxLayout()
        self.info_label = QLabel(f"🎙️ 当前章节: <b style='color:#89b4fa'>{self.current_chapter}</b>")
        top_bar.addWidget(self.info_label)
        top_bar.addStretch()
        
        top_bar.addWidget(QLabel("👤 当前录制CV:"))
        self.cv_selector = QComboBox()
        self.cv_selector.setFixedWidth(self.scaled(120))
        self.cv_selector.setFocusPolicy(Qt.NoFocus) 
        self.cv_selector.addItem("等待数据...")
        self.cv_selector.currentTextChanged.connect(self.on_cv_changed)
        top_bar.addWidget(self.cv_selector)
        
        layout.addLayout(top_bar)

        self.script_list = QListWidget()
        self.script_list.setWordWrap(True)
        self.script_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.script_list.currentItemChanged.connect(self.on_line_selection_changed)
        self.script_list.installEventFilter(self)
        layout.addWidget(self.script_list, stretch=3)

        bottom_frame = QFrame()
        bottom_frame.setStyleSheet("background-color: #111111; border-radius: 8px; border: 1px solid #333;")
        b_layout = QVBoxLayout(bottom_frame)
        b_layout.setContentsMargins(5, 5, 5, 5)
        
        ctrl_layout = QHBoxLayout()
        ctrl_layout.setSpacing(10)
        
        self.btn_rec = QPushButton("⏺️")
        self.btn_play_current = QPushButton("▶️")
        self.btn_delete = QPushButton("🗑️")
        self.btn_undo = QPushButton("↩️")
        self.btn_stop = QPushButton("✅")
        self.btn_export = QPushButton("💾")
        self.btn_merge = QPushButton("🔗") # 新增多文件合并按钮
        self.btn_settings = QPushButton("⚙️")
        
        self.buttons = [self.btn_rec, self.btn_play_current, self.btn_delete, self.btn_undo, self.btn_stop, self.btn_export, self.btn_merge, self.btn_settings]
        for btn in self.buttons:
            btn.setFixedSize(self.scaled(38), self.scaled(38))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(self.icon_button_style())
            ctrl_layout.addWidget(btn)
            
        ctrl_layout.addStretch()

        self.btn_sponsor = QPushButton("💖")
        self.btn_sponsor.setToolTip("赞赏与支持作者")
        self.btn_sponsor.setFixedSize(self.scaled(38), self.scaled(38))
        self.btn_sponsor.setCursor(Qt.PointingHandCursor)
        self.btn_sponsor.setStyleSheet(self.icon_button_style("rgba(255, 105, 180, 0.2)"))
        ctrl_layout.addWidget(self.btn_sponsor)

        b_layout.addLayout(ctrl_layout)

        self.btn_rec.clicked.connect(self.action_toggle_record)
        self.btn_play_current.clicked.connect(self.action_play_current)
        self.btn_delete.clicked.connect(self.action_delete)
        self.btn_undo.clicked.connect(self.action_undo)
        self.btn_stop.clicked.connect(self.action_save_and_next)
        self.btn_export.clicked.connect(self.action_export)
        self.btn_merge.clicked.connect(self.action_merge_audios) # 绑定合并功能
        self.btn_settings.clicked.connect(self.action_open_settings)
        self.btn_sponsor.clicked.connect(self.action_show_sponsor)

        # ================= 波形图 =================
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground('#000000')
        self.plot_widget.hideAxis('bottom')
        self.plot_widget.hideAxis('left')
        self.plot_widget.showAxis('top')
        self.plot_widget.showAxis('right')
        self.plot_widget.setMouseEnabled(x=True, y=False)

        ax_top = self.plot_widget.getAxis('top')
        ax_top.setLabel('hms', units='s')
        ax_top.setPen(pg.mkPen('#446644'))
        ax_top.setTextPen(pg.mkPen('#aaaaaa'))

        ax_right = self.plot_widget.getAxis('right')
        ax_right.setLabel('dB')
        ax_right.setPen(pg.mkPen('#446644'))
        ax_right.setTextPen(pg.mkPen('#aaaaaa'))
        
        tick_values = [
            (1.0, '0'), (0.708, '-3'), (0.501, '-6'), (0.251, '-12'), (0.126, '-18'), (0.0, '-∞'),
            (-0.126, '-18'), (-0.251, '-12'), (-0.501, '-6'), (-0.708, '-3'), (-1.0, '0')
        ]
        ax_right.setTicks([tick_values, []]) 

        self.plot_widget.setYRange(-1.0, 1.0, padding=0)
        self.plot_widget.setLimits(yMin=-1.0, yMax=1.0, xMin=0)
        ax_top.setGrid(120)
        ax_right.setGrid(120)

        self.curve = self.plot_widget.plot(pen=pg.mkPen('#78d64b', width=1.0))
        self.curve.setFillLevel(0.0)
        self.curve.setBrush(pg.mkBrush(120, 214, 75, 150)) 
        self.ui_sample_rate = 2000
        
        self.region = pg.LinearRegionItem(brush=pg.mkBrush(255, 255, 255, 40))
        self.region.setZValue(10)
        self.region.hide() 
        self.plot_widget.addItem(self.region)

        self.play_line = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen('#ffcc00', width=2))
        self.play_line.setZValue(20)
        self.play_line.hide()
        self.plot_widget.addItem(self.play_line)

        self.plot_widget.viewport().installEventFilter(self)
        b_layout.addWidget(self.plot_widget)
        
        self.scrollbar = QScrollBar(Qt.Horizontal)
        self.scrollbar.setStyleSheet("""
            QScrollBar:horizontal { height: 12px; background: #1a1a1c; border-radius: 6px; margin: 0px 5px; }
            QScrollBar::handle:horizontal { background: #444; min-width: 20px; border-radius: 6px; }
            QScrollBar::handle:horizontal:hover { background: #2b9b8b; }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; }
        """)
        b_layout.addWidget(self.scrollbar)
        
        self._updating_scroll = False
        self.plot_widget.sigXRangeChanged.connect(self.update_scrollbar_from_plot)
        self.scrollbar.valueChanged.connect(self.update_plot_from_scrollbar)
        
        layout.addWidget(bottom_frame, stretch=2)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(80)
        self.log_box.setStyleSheet(f"background-color: #121212; color: #a6adc8; border: none; font-size: {self.scaled(12)}px;")
        layout.addWidget(self.log_box)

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

    def refresh_audio_plot(self):
        if not hasattr(self, 'current_audio_array') or len(self.current_audio_array) == 0:
            self.curve.setData(x=[], y=[])
            self.plot_widget.setXRange(0, 5.0)
            return
        visual = self.current_audio_array[:: max(1, self.sample_rate // self.ui_sample_rate), 0]
        t_axis = np.arange(len(visual)) / self.ui_sample_rate
        self.curve.setData(x=t_axis, y=visual)
        self.update_scrollbar_from_plot()

    # ================= 动态 CV 切换与记忆逻辑 =================
    def handle_ws_command(self, data):
        if data.get("action") == "sync_full_script":
            self.current_chapter = data.get("chapter", "未知章节")
            self.script_lines = data.get("lines", [])
            
            self.info_label.setText(f"🎙️ 当前章节: <b style='color:#89b4fa'>{self.current_chapter}</b>")
            
            unique_cvs = set()
            for line in self.script_lines:
                if line.get('cv') and line.get('role') != '旁白':
                    unique_cvs.add(line['cv'])
            
            self.cv_selector.blockSignals(True)
            self.cv_selector.clear()
            
            if unique_cvs:
                sorted_cvs = sorted(list(unique_cvs))
                self.cv_selector.addItems(sorted_cvs)
                
                if self.last_selected_cv in sorted_cvs:
                    self.cv_selector.setCurrentText(self.last_selected_cv)
                else:
                    self.last_selected_cv = self.cv_selector.currentText()
            else:
                self.cv_selector.addItem("未发现可用CV")
                
            self.cv_selector.blockSignals(False)
            
            self.log_msg(f"📥 收到全剧本: [{self.current_chapter}] 共 {len(self.script_lines)} 句，识别到 {len(unique_cvs)} 个 CV。")
            
            if self.cv_selector.count() > 0:
                self.on_cv_changed(self.cv_selector.currentText())

    def on_cv_changed(self, selected_cv):
        self.last_selected_cv = selected_cv
        self.save_config() 
        self.script_list.setFocus() 
        
        if not self.script_lines: return
        self.script_list.blockSignals(True)
        self.script_list.clear()
        
        target_count = 0
        for i, line in enumerate(self.script_lines):
            line['is_target'] = (line.get('cv') == selected_cv and line.get('role') != '旁白')
            
            item = QListWidgetItem(f"[{line['role']}] {line['text']}")
            if line['is_target']:
                item.setForeground(QColor("#a6e3a1")) 
                font = item.font()
                font.setBold(True)
                item.setFont(font)
                target_count += 1
            else:
                item.setForeground(QColor("#6c7086")) 
            self.script_list.addItem(item)
            
        self.script_list.blockSignals(False)
        self.log_msg(f"🔄 已切换至 CV: {selected_cv} (需录制 {target_count} 句)")
        self.jump_to_next_target(0)

    def on_line_selection_changed(self, current_item, previous_item):
        if not current_item: return
        new_row = self.script_list.row(current_item)
        prev_row = self.script_list.row(previous_item) if previous_item else -1

        has_unsaved = self.state in ['RECORDING', 'RECORDING_OVERWRITE'] or \
                      (self.state == 'EDITING' and hasattr(self, 'current_audio_array') and len(self.current_audio_array)>0 and \
                       not any(t.get('line_idx') == self.current_line_idx and t.get('chapter') == self.current_chapter for t in self.recorded_takes))

        if has_unsaved:
            reply = QMessageBox.warning(
                self, "未保存提示", "录音未保存，切换将丢失数据！是否执意切换？", 
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if reply == QMessageBox.No:
                self.script_list.blockSignals(True)
                if prev_row >= 0: self.script_list.setCurrentRow(prev_row)
                self.script_list.blockSignals(False)
                return
            else:
                self.action_stop_playback_and_recording()

        self.current_line_idx = new_row
        self.load_take_for_line(new_row)

    def load_take_for_line(self, line_idx):
        self.undo_stack.clear() 
        self.state = 'IDLE'
        self.temp_buffer = []
        self.play_line.hide()
        self.region.hide()
        self.set_record_button_style(False)
        
        take = next((t for t in self.recorded_takes if t.get('line_idx') == line_idx and t.get('chapter') == self.current_chapter), None)
        
        if take:
            self.current_audio_array = take['audio']
            self.state = 'EDITING'
            self.refresh_audio_plot()
            self.region.setRegion([0, len(self.current_audio_array)/self.sample_rate])
            self.region.show()
            self.play_line.setValue(0)
            self.play_line.show()
        else:
            if hasattr(self, 'current_audio_array'):
                del self.current_audio_array
            self.refresh_audio_plot()
            self.play_line.setValue(0)
            self.play_line.show()

    def eventFilter(self, obj, event):
        if obj == self.script_list and event.type() == QEvent.KeyPress:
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
                self.drag_start_x = view_pos.x()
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
                return True

        return super().eventFilter(obj, event)

    def action_jump_prev_cv(self):
        for i in range(self.current_line_idx - 1, -1, -1):
            if self.script_lines[i].get('is_target'):
                self.script_list.setCurrentRow(i)
                self.script_list.scrollToItem(self.script_list.item(i), QAbstractItemView.PositionAtCenter)
                return

    def action_jump_next_cv(self):
        for i in range(self.current_line_idx + 1, len(self.script_lines)):
            if self.script_lines[i].get('is_target'):
                self.script_list.setCurrentRow(i)
                self.script_list.scrollToItem(self.script_list.item(i), QAbstractItemView.PositionAtCenter)
                return

    def jump_to_next_target(self, start_idx):
        for i in range(start_idx, len(self.script_lines)):
            if self.script_lines[i]['is_target']:
                self.script_list.setCurrentRow(i)
                self.script_list.scrollToItem(self.script_list.item(i), QAbstractItemView.PositionAtCenter)
                return
        if start_idx > 0: QMessageBox.information(self, "完成", f"[{self.cv_selector.currentText()}] 的台词已全部录完！")

    def log_msg(self, msg):
        self.log_box.append(f"[{QTime.currentTime().toString('HH:mm:ss')}] {msg}")
        self.log_box.moveCursor(QTextCursor.End)

    def init_audio_stream(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
        try:
            sd.default.device = (self.in_device, self.out_device)
            sd.default.samplerate = self.sample_rate
            sd.default.blocksize = self.buffer_size
            self.stream = sd.InputStream(channels=1, callback=self.audio_callback)
            self.stream.start()
        except Exception as e:
            self.log_msg(f"⚠️ 硬件引擎启动失败: {e}")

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
                visual = disp_audio[:: max(1, self.sample_rate // self.ui_sample_rate), 0]
            else:
                visual = new_audio[:: max(1, self.sample_rate // self.ui_sample_rate), 0]
                
            t_axis = np.arange(len(visual)) / self.ui_sample_rate
            self.curve.setData(x=t_axis, y=visual)
            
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
                self.play_line.setValue(0)
                self.play_line.show()
            else:
                self.play_line.setValue(current_x)

    def action_open_settings(self, *args):
        dialog = AudioSettingsDialog(self)
        if dialog.exec_():
            settings = dialog.get_settings()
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
        self.play_line.hide()

    def action_delete(self, *args):
        if self.state != 'EDITING' or not hasattr(self, 'current_audio_array'): return
        
        self.undo_stack.append(self.current_audio_array.copy())
        
        minX, maxX = self.region.getRegion()
        if self.region.isVisible() and (maxX - minX) > 0.02:
            start_idx = int(minX * self.sample_rate)
            end_idx = int(maxX * self.sample_rate)
            self.current_audio_array = np.concatenate([self.current_audio_array[:start_idx], self.current_audio_array[end_idx:]], axis=0)
            self.refresh_audio_plot()
            self.region.hide()
            self.play_line.setValue(minX)
            self.play_line.show()
            self.log_msg("✂️ 已删除选区音频。")
        else:
            self.current_audio_array = np.array([], dtype=np.float32).reshape(0, 1)
            self.refresh_audio_plot()
            self.state = 'IDLE'
            self.play_line.setValue(0)
            self.play_line.show()
            
            self.recorded_takes = [t for t in self.recorded_takes if not (t.get('line_idx') == self.current_line_idx and t.get('chapter') == self.current_chapter)]
            self.log_msg("🗑️ 已清空整段音频。")

    def action_undo(self, *args):
        if not self.undo_stack:
            self.log_msg("⚠️ 没有可以撤回的操作。")
            return
        
        self.action_stop_playback_and_recording()
        previous_audio = self.undo_stack.pop()
        self.current_audio_array = previous_audio
        
        if len(self.current_audio_array) == 0:
            self.state = 'IDLE'
            self.play_line.setValue(0)
            self.recorded_takes = [t for t in self.recorded_takes if not (t.get('line_idx') == self.current_line_idx and t.get('chapter') == self.current_chapter)]
        else:
            self.state = 'EDITING'
            
        self.refresh_audio_plot()
        self.region.hide()
        self.play_line.show()
        self.log_msg("↩️ 已撤回上一步操作。")

    def action_toggle_record(self, *args):
        if not self.script_lines: return
        self.action_stop_playback_and_recording()

        if self.state in ['RECORDING', 'RECORDING_OVERWRITE']:
            self.set_record_button_style(False)
            if not self.temp_buffer:
                self.state = 'EDITING' if hasattr(self, 'current_audio_array') else 'IDLE'
                return
            
            old_array = self.current_audio_array.copy() if hasattr(self, 'current_audio_array') and len(self.current_audio_array) > 0 else np.array([], dtype=np.float32).reshape(0, 1)
            self.undo_stack.append(old_array)

            new_audio = np.concatenate(self.temp_buffer, axis=0)
            
            if self.state == 'RECORDING_OVERWRITE':
                start_idx = int(self.record_start_time * self.sample_rate)
                if getattr(self, 'punch_end_time', None):
                    max_len = int((self.punch_end_time - self.record_start_time) * self.sample_rate)
                    new_audio = new_audio[:max_len]
                
                left_part = self.current_audio_array[:start_idx]
                right_part = self.current_audio_array[start_idx + len(new_audio):]
                self.current_audio_array = np.concatenate([left_part, new_audio, right_part], axis=0)
            else:
                self.current_audio_array = new_audio
                
            self.state = 'EDITING'
            self.refresh_audio_plot()
            self.region.hide()
            self.play_line.setValue(0)
            self.play_line.show()
            self.log_msg("⏹️ 录音已结束，标头已重置。")
            
        else:
            self.temp_buffer = [] 
            self.set_record_button_style(True)
            
            if self.state == 'EDITING' and hasattr(self, 'current_audio_array') and len(self.current_audio_array) > 0:
                self.state = 'RECORDING_OVERWRITE'
                minX, maxX = self.region.getRegion()
                if self.region.isVisible() and (maxX - minX) > 0.02:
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

    def action_play_current(self, *args):
        if self.state not in ['EDITING', 'IDLE'] or not hasattr(self, 'current_audio_array'): return
        if self.is_playing:
            self.action_stop_playback_and_recording()
            self.play_line.setValue(0)
            self.play_line.show()
            return
        
        minX, maxX = self.region.getRegion()
        if self.region.isVisible() and (maxX - minX) > 0.02:
            start_time = minX
            end_time = maxX
        else:
            start_time = self.play_line.value()
            end_time = len(self.current_audio_array) / self.sample_rate

        start_idx = int(start_time * self.sample_rate)
        end_idx = int(end_time * self.sample_rate)
        
        target_audio = self.current_audio_array[start_idx:end_idx]
        if len(target_audio) == 0: return

        sd.play(target_audio, self.sample_rate)
        self.is_playing = True
        
        self.play_start_time = time.time()
        self.play_start_x = start_time
        self.play_end_x = end_time
        self.play_line.setValue(start_time)
        self.play_line.show()

    def action_save_and_next(self, *args):
        if self.state != 'EDITING' or not hasattr(self, 'current_audio_array'): return
        self.action_stop_playback_and_recording()

        if len(self.current_audio_array) == 0:
            self.log_msg("⚠️ 当前音频为空，已跳过保存。")
            self.temp_buffer = [] 
            self.state = 'IDLE'
            self.jump_to_next_target(self.current_line_idx + 1)
            return

        self.recorded_takes = [t for t in self.recorded_takes if not (t.get('line_idx') == self.current_line_idx and t.get('chapter') == self.current_chapter)]
        
        current_data = self.script_lines[self.current_line_idx]
        
        self.recorded_takes.append({
            "chapter": self.current_chapter,
            "role": current_data['role'],
            "cv": current_data.get('cv', '未知CV'),
            "text": current_data['text'][:15] + "...",
            "audio": self.current_audio_array.copy(),
            "line_idx": self.current_line_idx 
        })

        # 【新增】将当前行的音频写入缓存文件夹
        if self.cache_dir:
            try:
                os.makedirs(self.cache_dir, exist_ok=True)
                from scipy.io import wavfile
                chap_nums = re.findall(r'\d+', self.current_chapter)
                c_num = chap_nums[0] if chap_nums else "未知"
                safe_role = sanitize_filename(current_data['role'])
                cache_file = os.path.join(self.cache_dir, f"ch{c_num}_line{self.current_line_idx}_{safe_role}.wav")
                wavfile.write(cache_file, self.sample_rate, self.current_audio_array)
            except Exception as e:
                self.log_msg(f"⚠️ 缓存写入失败: {e}")

        self.temp_buffer = [] 
        self.state = 'IDLE'
        self.jump_to_next_target(self.current_line_idx + 1)

    def action_export(self, *args):
        from scipy.io import wavfile
        
        # 1. 检测是否有尚未点击保存的当前录音
        if self.state in ['RECORDING', 'RECORDING_OVERWRITE']:
            self.action_toggle_record() 

        if self.state == 'EDITING' and hasattr(self, 'current_audio_array') and len(self.current_audio_array) > 0:
            reply = QMessageBox.question(
                self, "发现未保存录音", 
                "当前有一句录音尚未点击【✅ 保存】，是否包含在本次导出中？\n(选“是”自动保存并导出，选“否”将丢弃它)",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel
            )
            if reply == QMessageBox.Cancel:
                return
            elif reply == QMessageBox.Yes:
                self.action_save_and_next()

        if not self.recorded_takes: 
            return self.log_msg("⚠️ 内存中没有可导出的录音！")
        
        save_dir = QFileDialog.getExistingDirectory(self, "选择保存目录", self.last_save_dir)
        if not save_dir: return
        self.last_save_dir = save_dir
        self.save_config() 
        
        custom_base_name = ""
        if self.export_naming == "Custom":
            custom_base_name, ok = QInputDialog.getText(self, "自定义命名", "请输入文件名前缀：\n(最终格式为: 前缀_角色_CV)")
            if not ok or not custom_base_name.strip(): return
            custom_base_name = sanitize_filename(custom_base_name.strip())

        roles_set = set([t['role'] for t in self.recorded_takes])
        
        def get_chap_num(chap_str):
            nums = re.findall(r'\d+', chap_str)
            return int(nums[0]) if nums else 0
            
        for role in roles_set:
            role_takes = sorted([t for t in self.recorded_takes if t['role'] == role], key=lambda x: (get_chap_num(x['chapter']), x['line_idx']))
            
            safe_role = sanitize_filename(role)
            safe_cv = sanitize_filename(role_takes[0].get('cv', '未知CV'))
            
            if self.export_naming == "Auto":
                chaps = sorted(list(set([re.findall(r'\d+', t['chapter'])[0].zfill(3) if re.findall(r'\d+', t['chapter']) else sanitize_filename(t['chapter']) for t in role_takes])))
                chap_str = f"{chaps[0]}-{chaps[-1]}" if len(chaps) > 1 else chaps[0]
                base_filename = f"{chap_str}_{safe_role}_{safe_cv}"
            else:
                base_filename = f"{custom_base_name}_{safe_role}_{safe_cv}"

            wav_path = os.path.join(self.last_save_dir, f"{base_filename}.wav")
            mp3_path = os.path.join(self.last_save_dir, f"{base_filename}.mp3")
            
            master_audio = []
            markers_data = [] 
            current_sec = 0.0
            last_chap = None
            silence = np.zeros((int(self.sample_rate * 0.5), 1), dtype=np.float32)

            for take in role_takes:
                if last_chap is not None and take['chapter'] != last_chap:
                    markers_data.append({"name": f"【{take['chapter']}】开始", "time": current_sec})
                    master_audio.append(np.zeros((int(self.sample_rate * 1.5), 1), dtype=np.float32))
                    current_sec += 1.5
                
                last_chap = take['chapter']
                markers_data.append({"name": take['text'], "time": current_sec})
                
                master_audio.append(take['audio'])
                current_sec += len(take['audio']) / self.sample_rate
                master_audio.append(silence)
                current_sec += 0.5

            final_wav = np.concatenate(master_audio, axis=0)
            stereo_wav = np.concatenate([final_wav, final_wav], axis=1)
            
            wavfile.write(wav_path, self.sample_rate, stereo_wav)
            append_markers_to_wav(wav_path, markers_data, self.sample_rate)
            
            if self.export_format == "MP3":
                try:
                    from pydub import AudioSegment
                    audio_seg = AudioSegment.from_wav(wav_path)
                    audio_seg.export(mp3_path, format="mp3", bitrate="192k")
                    os.remove(wav_path) 
                    self.log_msg(f"🎉 导出 MP3 成功: {mp3_path}")
                except Exception as e:
                    self.log_msg(f"❌ MP3 转换失败，已保留 WAV。(请检查 pydub 和 ffmpeg) 错误: {e}")
            else:
                self.log_msg(f"🎉 导出 WAV 成功: {wav_path}")

        self.recorded_takes = []
        fmt_text = "MP3" if self.export_format == "MP3" else "WAV"
        QMessageBox.information(self, "导出完毕", f"{fmt_text} 文件已成功生成到:\n{self.last_save_dir}")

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

        from scipy.io import wavfile
        merged_audio = []
        markers = []
        current_sec = 0.0
        target_sr = self.sample_rate

        self.log_msg("开始合并音频...")
        for f in files:
            try:
                sr, data = wavfile.read(f)
                if len(data.shape) == 1:
                    data = np.stack([data, data], axis=1) # 强制转双通道立体声
                elif data.shape[1] > 2:
                    data = data[:, :2] 
                
                target_sr = sr # 统一使用文件的采样率
                    
                # 【插双标】利用文件名作为章节名，前后相差 0.01 秒
                base_name = os.path.splitext(os.path.basename(f))[0]
                markers.append({"name": f"【{base_name}】开始", "time": current_sec})
                markers.append({"name": f"【{base_name}】标记", "time": current_sec + 0.01}) # 第二个标签

                merged_audio.append(data)
                current_sec += len(data) / sr

                silence = np.zeros((int(sr * 0.5), 2), dtype=data.dtype)
                merged_audio.append(silence)
                current_sec += 0.5
            except Exception as e:
                self.log_msg(f"❌ 读取文件失败: {f}, 错误: {e}")
        
        if merged_audio:
            final_wav = np.concatenate(merged_audio, axis=0)
            wavfile.write(save_path, target_sr, final_wav)
            append_markers_to_wav(save_path, markers, target_sr)
            self.log_msg(f"🎉 音频合并完成: {save_path}")
            QMessageBox.information(self, "合并完毕", f"成功将 {len(files)} 个音频按顺序合并，并插入了双标！")

if __name__ == "__main__":
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)

    splash = None
    splash_timer = QElapsedTimer()
    splash_image = resource_path("splash.png")
    if os.path.exists(splash_image):
        splash_pixmap = QPixmap(splash_image)
        if not splash_pixmap.isNull():
            splash = QSplashScreen(splash_pixmap, Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
            splash.show()
            splash_timer.start()
            app.processEvents()

    window = YoushengmiaoProUI()
    window.show()

    if splash:
        remaining_ms = max(0, 1200 - splash_timer.elapsed())
        QTimer.singleShot(remaining_ms, lambda: splash.finish(window))
        
    sys.exit(app.exec_())
