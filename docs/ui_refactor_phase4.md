# UI 重构第四期：全面 Master-Detail 适配与 CardDecorations

本文档记录 `ZZZ-Gamer` UI 重构第四期的改动范围、全量覆盖页面清单、组件设计及验收标准，便于其他模型交叉审查。

## 一、本期目标

1. **全面适配 Master-Detail 布局（覆盖全部 9 个 `PivotNavigatorInterface` 子类）**
   - 直接在公共基类 `PivotNavigatorInterface` 上升级为对齐 `March7thAssistant` 的双栏 Master-Detail 布局（左侧 `216px` 分页导航栏 + 右侧内容区），一次改造自动覆盖全项目所有多子页容器：
     - `ZOneDragonInterface`（一条龙：4 个子页，自动显示筛选框）
     - `AppSettingInterface`（设置：4 个子页，自动显示筛选框）
     - `AppDevtoolsInterface`（开发工具：7 个子页，自动显示筛选框）
     - `PluginInterface`（插件：2 个子页）
     - `ResourceManagerInterface`（资源管理：1 个子页，自动隐藏左栏不浪费宽度）
     - `GameAssistantInterface`（游戏助手）
     - `AccountsInterface`（账号管理）
     - `ZStandaloneAppInterface`（应用运行）
     - `ImageProcessingInterface`（图像处理开发工具）
   - 保持 **100% 向后兼容**：保留隐藏但实时同步的 `self.pivot`、`self.stacked_widget`、`PageStackWrapper`、`push_setting_interface` / `pop_setting_interface` / `reset_all_setting_interfaces`、`secondary_state_changed`、`qrouter` 及 `Cmd/Ctrl+K` 跳转选中联动。
2. **新增 `CardDecorations`（设置卡状态装饰系统）**
   - 对齐 `March7thAssistant` 的 `app/pages/decorations.py`，以零侵入方式在设置卡标题旁挂载：
     - `• 已修改` / `• 本账号独有` 状态胶囊
     - 悬停才出现的 `恢复默认` / `恢复共享` 快捷按钮
     - `说明 ↗` 跳转按钮（默认调用 `window.navigate(doc_link)` 直达第三期 `HelpInterface` 内嵌帮助中心）
3. **顺手修复第三期 `HelpInterface` 色板属性名**
   - 将 `help_interface.py` 中误用的 `palette.card` / `palette.accent` 修正为 `design_tokens.Palette` 真实字段 `palette.surface` / `palette.accent_ink`。

## 二、改动文件清单

### 新增文件
- `src/one_dragon_qt/common/card_state.py`：`CardMeta`、`BadgeState`、`compute_badge_state()`、`filter_master_items()`（纯 Python，无 Qt 依赖）。
- `src/one_dragon_qt/widgets/card_decorations.py`：`CardBadge`、`attach_card_decoration()`、`CardDecorations`（零侵入增强任意含 `titleLabel` 的设置卡）。
- `zzz-od-test/test/one_dragon_qt/test_ui_phase4.py`：第四期 9 项纯 Python 单元测试。
- `docs/ui_refactor_phase4.md`：本说明与验收文档。

### 修改文件
- `src/one_dragon_qt/widgets/pivot_navi_interface.py`：升级为默认 `master_detail` 布局（保留 `layout_mode='pivot'` 回退选项），自动按子页数量决定是否显示左栏（`>=2`）与筛选框（`>=4`），并响应主题切换。
- `src/one_dragon_qt/common/__init__.py`：导出 `BadgeState`、`CardMeta`、`compute_badge_state`、`filter_master_items`。
- `src/one_dragon_qt/view/help_interface.py`：修正 `palette.surface` 与 `palette.accent_ink` 属性名。

## 三、验收标准

### 自动化验证
- [ ] 以下文件通过 `py_compile` 语法检查：
  - `src/one_dragon_qt/common/card_state.py`
  - `src/one_dragon_qt/common/__init__.py`
  - `src/one_dragon_qt/widgets/card_decorations.py`
  - `src/one_dragon_qt/widgets/pivot_navi_interface.py`
  - `src/one_dragon_qt/view/help_interface.py`
- [ ] 第一至第四期全部 `pytest` 单元测试通过（共 28 项）。

### 人工视觉验收（重启 `.app` 后）
- [ ] 一条龙、设置、开发工具、插件、游戏助手、账号管理、应用运行均呈双栏 Master-Detail 布局；资源管理（单子页）自动隐藏左栏全宽显示。
- [ ] 一条龙 / 设置 / 开发工具左侧栏顶部出现筛选框，输入关键字可实时过滤对应子页。
- [ ] 切换浅/深色主题时，Master 侧栏背景、边框、选中项高亮与帮助中心配色同步切换无报错。
- [ ] 使用 `⌘K`/`Ctrl+K` 跳转到任意二级子页时，对应页面左侧 Master 列表选中项同步高亮。
- [ ] 点击导航栏返回按钮仍可正常退出 `PageStackWrapper` 二级设置页（如一条龙子项、插件设置）。
