# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['cv_server_test.py'],
    pathex=[],
    binaries=[],
    datas=[('icon.png', '.'), ('start.png', '.'), ('splash.png', '.'), ('wechat.png', '.'), ('alipay.png', '.')],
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
    name='YSMpro_v2.1',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon=['icon.ico'],
)
