# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['desktop/cv_server_test.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/icon.png', '.'), ('assets/wechat.png', '.'), ('assets/alipay.png', '.'),
           ('assets/lucide', 'lucide')],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=['torch', 'torchvision', 'torchaudio', 'matplotlib', 'pandas', 'pyarrow', 'numba', 'llvmlite', 'onnxruntime', 'tensorflow', 'IPython', 'notebook', 'jupyter', 'cv2'],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='YSMpro_v2.3',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon=['assets/icon.ico'],
)
