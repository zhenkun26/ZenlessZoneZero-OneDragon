# UI 重构第 2 期：外壳层（动态标题栏 + 侧栏搜索入口 + Cmd/Ctrl+K 全局搜索）

## 背景与目标

在第 1 期地基（`design_tokens`、统一路由 `navigate`、macOS 全局 `PingFang SC` 字体）就绪后，第 2 期在不破坏现有 `NavigationBar` 子类（`BackNavigationButton`、`PipButton`）兼容性的前提下，落地：
1. 侧栏搜索入口 `NavigationSearchBox`（展开态为圆角搜索框 + `⌘K` / `Ctrl K` 键帽，窄栏态自动收缩为居中放大镜）。
2. 无边框圆角全局搜索弹窗 `SearchPopup` 与快捷键 `Cmd+K`（macOS）/ `Ctrl+K`（Windows），自动索引主窗口内所有一级页面与 `PivotNavigatorInterface` 二级子页面。
3. `PhosWindow` / `PhosTitleBar` 接入 `TITLE_BAR_HEIGHT` 令牌并改用 `update_title_bar_geometry()` 动态计算标题栏位置与宽度，为后续宽侧栏开合（`48px` ↔ `240px`）做好准备。

## 改动清单

| 文件 | 类型 | 说明 |
| :--- | :--- | :--- |
| `src/one_dragon_qt/widgets/nav_search_box.py` | 新增 | 参考 March7thAssistant `app/pages/nav_search.py`，支持展开/收起双态绘制，macOS 显示 `⌘K`，其他平台显示 `Ctrl K`。 |
| `src/one_dragon_qt/widgets/search_popup.py` | 新增 | 提供纯 Python 可测的 `SearchEntry` / `filter_entries`（按前缀 > 标题包含 > 副标题 > 关键词排序）以及支持键盘上下选中的 `SearchPopup` 弹窗。 |
| `src/one_dragon_qt/windows/window.py` | 修改 | 将硬编码 `32` 替换为 `TITLE_BAR_HEIGHT`；新增 `update_title_bar_geometry()`，不再硬编码 `88` 像素偏移。 |
| `src/one_dragon_qt/windows/main_app_window_base.py` | 修改 | 接入 `Cmd/Ctrl+K` 全局快捷键、侧栏 `NavigationSearchBox` 入口、`collect_search_entries()` 自动索引与 `open_search()`。 |
| `zzz-od-test/test/one_dragon_qt/test_ui_phase2.py` | 新增 | 覆盖 `filter_entries` 空查询、前缀排序、中英文/关键词匹配与无命中用例。 |

## 兼容性决策说明

- **本期暂不直接将 `NavigationBar` 替换为 `NavigationInterface`**：经检查，`BackNavigationButton` 与仅 Windows 的 `PipButton` 均继承自 `NavigationBarPushButton`（`64×58` 竖排图标控件），直接替换会破坏这两处控件在双端的布局与交互。该项拆分到后续宽侧栏专项改造中，先迁移 `NavigationButton` 基类，再切换 `NavigationInterface` 并把 `NavigationSearchBox` 切换为展开态。
- **保留全部现有标题栏信号与接口**：`download_queue_requested`、`developer_mode_requested`、`set_home_mode` 等接口保持不变，确保零调用方回归。

- **主要页面放在导航栏可滚动的中段**：`NavigationBar` 顶部与底部区域不可滚动，其总高度会成为窗口的最小高度。首页、游戏助手、一条龙、应用运行与画中画使用 `NavigationItemPosition.SCROLL`，主窗口创建完成后按屏幕可用高度增高到能完整显示，放不下时滚动。

## 验收标准（供审核与复核）

1. **语法与单元测试通过**
   - 所有新增/修改的 Python 文件通过 `py_compile`。
   - `zzz-od-test/test/one_dragon_qt/test_ui_phase2.py` 全部用例通过（无需 WindowServer）。
2. **macOS 运行态验证（人工启动检查）**
   - 重启 `.install/macos/Applications/绝区零一条龙.app` 无异常退出。
   - 侧栏上方可见放大镜搜索图标，点击或按 **`Cmd + K`** 可弹出圆角搜索框。
   - 输入 `体力`、`设置` 等关键词可实时筛选出对应一级/二级页面，回车或点击可直接跳转并高亮。
   - macOS 原生红/黄/绿窗口按钮位置与渲染保持正常。
3. **非回归项**
   - 现有 `BackNavigationButton` 返回按钮、各页面切换、首页标题栏阴影模式与 `ZInstallerWindow` 行为保持正常。
