# 有声喵 Pro v2.1

Windows 录音工作台与浏览器用户脚本配合使用。脚本从有声喵阅读页提取当前章节的台词、角色和 CV，发送到同一台电脑上的录音工作台。

## 安装与使用

1. 登录有仓库访问权限的 GitHub 账号，在 [v2.1 发行页](https://github.com/CrimeCarnival/YSMpro/releases/tag/v2.1) 下载 `YSMpro_v2.1.zip`，解压到有写入权限的目录。也可以单独下载 EXE 和 `.user.js`。运行 EXE 无需安装 Python。
2. 从浏览器扩展商店安装 Tampermonkey（篡改猴）。在扩展管理面板的「实用工具」中从文件导入 `yousheng-script-feeder.user.js`，确认启用「有声画本 CV 剧本输送机」v6.0。若浏览器提示需要允许用户脚本，在扩展设置中开启该权限。
3. 启动 `YSMpro_v2.1.exe`，在设置中选择音频设备。打开或刷新 `www.youshengmiao.com/reader/book/` 下的剧本阅读页。
4. 在「剧本输送机」面板点击「连接本地录音台」，看到「已连接」后点击「提取剧本并发送」。核对工作台显示的章节和台词，选择 CV 后开始录音。切换章节后展开面板重新推送。

脚本连接本机 `ws://127.0.0.1:8766`。连接失败时检查工作台的服务启动日志，确认只开了一个客户端。面板没有出现时，检查页面地址、脚本启用状态及站点访问权限。

默认导出 WAV。导出 MP3 还需安装 FFmpeg 并将其加入 PATH。配置保存在 EXE 同目录的 `yousheng_config.json`，默认录音缓存目录是用户主目录下的 `YSM_Cache`。更新程序时请保留个人配置及录音。

## 源码与构建

| 路径 | 内容 |
| --- | --- |
| [desktop](desktop/) | PyQt5 工作台和 Python 依赖 |
| [userscript](userscript/yousheng-script-feeder.user.js) | Tampermonkey 脚本源码 |
| [assets](assets/) | 图标、启动屏及赞赏图片 |
| [promo](promo/index.html) | 产品介绍页 |
| [YSMpro_v2.1.spec](YSMpro_v2.1.spec) | PyInstaller 单文件构建配置 |

在 Windows 上使用 64 位 Python 3.13，在仓库根目录执行以下 PowerShell 命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r desktop/requirements.txt
.\.venv\Scripts\python.exe desktop/cv_server_test.py
```

源码运行时使用仓库根目录下的个人配置。关闭工作台后可执行以下命令打包。

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm YSMpro_v2.1.spec
Compress-Archive -LiteralPath 'dist/YSMpro_v2.1.exe','userscript/yousheng-script-feeder.user.js','README.md' -DestinationPath 'dist/YSMpro_v2.1.zip'
```

构建产物、个人配置和录音不纳入 Git。发布时将 EXE、用户脚本和 ZIP 作为 GitHub Release 附件。ZIP 不包含第三方浏览器扩展。
