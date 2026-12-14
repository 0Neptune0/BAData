# BAData

BAData 是《Broken Arrow》（断箭）的非官方 Windows 桌面工具。你可以在同一个窗口中查单位和配装、编辑卡组、比较模拟结果，或打开本地回放，在三维地图上复盘一场对局。

**[下载 Windows x64 单文件版](https://github.com/0Neptune0/BAData/releases/latest) · [查看所有版本](https://github.com/0Neptune0/BAData/releases) · [反馈问题](https://github.com/0Neptune0/BAData/issues)**

## 第一次使用

1. 打开上方下载页，在 **Assets** 中选择以 `.exe` 结尾的文件。`Source code` 是源码压缩包，不是可直接运行的程序。
2. 将程序保存到本地并双击运行，无需另装 Python。首次启动需要解包，可能比后续启动慢。
3. 想浏览数据，直接打开单位、武器或弹药页；想复盘，选择 **游戏回放 → 打开回放…**，选中 `.replay.zip`，无需手动解压。

单文件版包含构建时的数据表。图标、地形、三维模型和部分剧本仍需从本机游戏安装读取。查看 Freedom Arrow（FA）专属内容时，请安装与回放匹配的模组版本。

## 主要功能

| 页面 | 可以做什么 |
| --- | --- |
| 数据浏览 | 在单位、武器和弹药之间查看关联资料，比较不同配置。 |
| 卡组编辑 | 选择专精、调整卡组、查看点数并校验，支持 BAData JSON 和游戏 v6 `.dek` 导入导出。 |
| 战斗模拟 | 在时间轴上查看模拟过程，使用批量模拟和距离扫描比较结果。 |
| 游戏回放 | 调速、跳转、查找单位、筛选事件、保存书签和镜头，查看三维场景及占点边界。 |

## 回放操作与常见问题

本机回放通常位于以下目录，可以将路径粘贴到资源管理器地址栏：

```text
%USERPROFILE%\AppData\LocalLow\SteelBalalaikaStudio\BrokenArrow\Downloads\Replays
```

- **操作镜头**：左键拖动旋转，右键拖动平移，滚轮缩放。找不到目标时，点「回到全图」。
- **模型或图标缺失**：先看「覆盖详情」，核对游戏安装位置和 FA 版本。缺少三维素材时仍可查看时间轴。
- **占点没有显示**：布局依赖对应剧本和回放中的占点记录。仅凭地图同名无法判断占点位置；匹配失败时不会套用其他剧本的边界。
- **跳转后位置有差异**：回放依赖记录流与可用检查点重建。模拟及侦察估算不是游戏服务端的权威结果。

打包版的设置和用户数据保存在 `%LOCALAPPDATA%\BADataUser`，单文件解包缓存位于 `%LOCALAPPDATA%\BADataOnefile`。升级时请保留用户数据目录。

## 从源码启动

使用 Windows x64、CPython 3.14.6 和 [锁定的依赖版本](requirements-windows.txt)。在项目根目录打开 PowerShell：

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
.\.venv\Scripts\python.exe main.py
```

源码仓库不包含本机游戏安装、解码数据库、个人设置或回放。已有数据目录时，可以指定目录启动：

```powershell
.\.venv\Scripts\python.exe main.py 'D:\BAData'
```

### 构建 Windows 版本

安装 MSVC C++ 构建工具和 Windows SDK，准备本地数据后，先运行预检。文件夹版需保留整个 `main.dist` 目录；单文件版只需分发生成的 EXE。

| 命令 | 用途 |
| --- | --- |
| `.\build_normal.bat -PreflightOnly` | 检查 Python 环境、依赖和数据文件 |
| `.\build_normal.bat -PlanOnly` | 检查源码和指纹，预览是否需要重新编译 |
| `.\build_normal.bat` | 生成 `build\normal\main.dist\BAData.exe` |
| `.\build_release.bat` | 生成 `build\BAData.exe` |

构建日志位于 `build\logs`。默认按可用内存调整并发；内存不足时可加 `-Jobs 1`。详见[构建入口](build.ps1)和[构建驱动](tools/diagnostics/build_driver.py)。

## 反馈问题

请附上 BAData 版本、游戏版本、FA 版本（如使用）、操作步骤和预期结果。回放问题请注明地图、回放时间和相关单位。公开提交截图或日志前，请先隐去玩家信息及本机路径。

BAData 是社区项目，与游戏开发商、发行商及模组作者无隶属关系。游戏和模组相关名称及素材归各自权利人所有。
