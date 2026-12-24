# UI 重构第 1 期：地基层（Design Tokens + 全局字体 + 统一路由）

## 背景与目标

绝区零一条龙桌面端 UI 正逐步向 March7thAssistant（v2026）的桌面端架构靠拢。第 1 期仅搭建**零侵入、低风险的地基模块**，不改动现有业务页面布局，为后续可开合宽侧栏、渐变透明封面皮肤、全局 `Cmd/Ctrl+K` 搜索以及纯原生内嵌帮助文档提供统一底座。

（前置已完成：macOS 窗口原生红/黄/绿按钮与安装器左边距避让。）

## 改动清单

| 文件 | 类型 | 说明 |
| :--- | :--- | :--- |
| `src/one_dragon_qt/common/design_tokens.py` | 新增 | 集中管理 `LIGHT` / `DARK` 语义色板（`Palette`）、4px 基准栅格、圆角常量、侧栏与标题栏尺寸常量，以及 `platform_font_families()` 平台字体选择函数。 |
| `src/one_dragon_qt/common/navigation.py` | 新增 | 统一 URI 风格链接解析（`parse_link`）、安全跳转分发（`navigate`）与透明描边闪烁高亮层（`CardHighlight` / `highlight_widget`）。 |
| `src/one_dragon_qt/common/__init__.py` | 新增 | 导出第 1 期公共符号。 |
| `src/one_dragon_qt/windows/main_app_window_base.py` | 修改 | 在 `MainAppWindowBase` 增加 `navigate(self, link: str) -> bool` 方法，统一委托至 `one_dragon_qt.common.navigation.navigate`。 |
| `src/zzz_od/gui/app.py` | 修改 | macOS（`sys.platform == 'darwin'`）启动时调用 `qfluentwidgets.setFontFamilies(platform_font_families())`，优先使用 `PingFang SC`。 |
| `zzz-od-test/test/one_dragon_qt/test_ui_foundation.py` | 新增 | 覆盖 `current_palette`、`platform_font_families`、`parse_link` 正常与边界输入的单元测试。 |

## 设计约束与明确不做的事（Non-Goals）

- **不改变现有页面结构与视觉布局**：本期不修改 `HomeInterface`、`ZOneDragonInterface`、`AppSettingInterface` 的页面排版。
- **不引入 WebEngine / 外部依赖**：完全复用项目现有的 `PySide6` 与 `qfluentwidgets`。
- **不破坏 Windows 端行为**：`setFontFamilies` 仅在 `sys.platform == 'darwin'` 分支生效；`design_tokens` 为 Windows 提供 `['Segoe UI', 'Microsoft YaHei']`。
- **后续阶段预留**：
  - 第 2 期：可开合宽侧栏（`48px` / `240px`）+ 顶部账号切换卡 + `Cmd/Ctrl+K` 全局搜索 + 精简标题栏。
  - 第 3 期：保留首页封面图并增加**从上到下渐变透明**与皮肤配置抽象 + 纯原生 Qt 三栏内嵌帮助中心。
  - 第 4 期：业务页统一迁移至 Master-Detail 模板并接入 `CardDecorations`。

## 验收标准（供审核与复核）

1. **模块与导出完整性**
   - `one_dragon_qt.common` 可正常导入，包含 `LIGHT`、`DARK`、`Palette`、`current_palette`、`platform_font_families`、`parse_link`、`NavigationLink`、`CardHighlight`、`highlight_widget`。
2. **语法与单元测试通过**
   - 修改与新增的 Python 文件通过 `py_compile`。
   - 运行 `test_ui_foundation.py` 全部用例通过（无需 WindowServer）。
3. **macOS 运行态验证（人工启动检查）**
   - 打开 `.install/macos/Applications/绝区零一条龙.app` 无异常退出。
   - 标题栏左侧原生红/黄/绿按钮位置正常，右侧无 Windows 自绘按钮。
   - 全局中文文本在 macOS 下正常渲染为系统 `PingFang SC` 字体，无乱码或截断。
4. **跨平台兼容性**
   - 未引入 macOS 专属顶层 import，Windows 端导入 `one_dragon_qt.common` 与 `app.py` 不受影响。
