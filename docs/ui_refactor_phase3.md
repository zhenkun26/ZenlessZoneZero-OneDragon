# UI 重构第三期：首页封面渐变透明度与内嵌帮助中心

本文档记录 `ZZZ-Gamer` UI 重构第三期的改动范围、设计动机、文件清单和验收标准，便于后续代码审查与多模型交叉核验。

## 一、本期目标

1. **首页封面从上到下渐变透明 + 皮肤配置抽象**
   - 保留首页封面（图片/视频），不破坏现有 `Banner` 调用契约。
   - 新增可复用的 `SkinConfig` 结构与纵向不透明度插值函数，为后续「自定义角色背景 / 皮肤切换」预留统一接口。
   - 将原 `GradientOverlay` 的仅顶部/右侧小阴影，升级为「从上到下逐渐通透融入底色」的全高度渐变（默认顶部图片不透明度 `0.85`、底部 `0.25`），同时保留顶部和右侧图标的轻量可读性阴影。
2. **纯原生 Qt 6 三栏内嵌帮助文档中心**
   - 参考 `March7thAssistant` 的帮助页结构（左主导航 + 中间 228px 边栏 + 右侧阅读区），不引入 WebEngine。
   - 中间边栏包含：标题、实时检索框、文档分组列表、本页目录（自动解析 `#`/`##`/`###` 标题）以及底部「上报问题」外链入口。
   - 右侧阅读区使用 `QTextBrowser.document().setMarkdown(...)` 原生渲染本地 `docs/**/*.md`。
   - 普通用户只看到使用指南（macOS 为 `tools/macos/README.md`）与玩法文档，开启开发者模式后显示 `docs/` 全部文档；未列出的文档仍可由链接打开。
   - 文档内的相对链接在帮助中心内打开，外部链接交给浏览器；指向源码等非文档文件时只提示，不交给系统打开。
   - 打通统一跳转协议 `doc:<doc_id>#<anchor>` 到内嵌 `HelpInterface`，并自动被第二期的 `Cmd/Ctrl+K` 全局搜索索引。

3. **页面共用背景**
   - 总览、游戏助手、一条龙与应用运行共用 `PageBackdrop`（`src/zzz_od/gui/page_backdrop.py`），整个窗口只有一份图片或视频，铺在页面栈下层；离开这些页面时隐藏并暂停视频。
   - 选图优先级为自定义背景、设置中的背景类型、默认封面。所选背景由后台线程下载并每天检查更新，未启用自定义主题色时主题色跟随背景。
   - 任务页通过 `PivotNavigatorInterface.set_backdrop_mode()` 使用半透明面板，保证列表和说明文字可读。

## 二、改动文件清单

### 新增文件
- `src/one_dragon_qt/common/skin.py`：`SkinConfig`（`name` / `background_path` / `top_opacity` / `bottom_opacity` / `theme_color`）、`DEFAULT_SKIN`、`clamp_opacity()`、`image_opacity_at()`、`overlay_alpha_at()`。
- `src/one_dragon_qt/logic/help_docs.py`：纯 Python 文档扫描、Markdown 标题/目录解析（自动跳过 fenced code block）、权重检索与摘要生成（无 Qt 依赖）。
- `src/one_dragon_qt/view/help_interface.py`：纯原生 Qt 6 三栏内嵌帮助中心 `HelpInterface(BaseInterface)`。
- `zzz-od-test/test/one_dragon_qt/test_ui_phase3.py`：第三期 7 项纯 Python 单元测试。
- `docs/ui_refactor_phase3.md`：本说明与验收文档。

### 修改文件
- `src/one_dragon_qt/common/__init__.py`：导出 `DEFAULT_SKIN`、`SkinConfig`、`clamp_opacity`、`image_opacity_at`、`overlay_alpha_at`。
- `src/one_dragon_qt/common/navigation.py`：修复 `doc:` 协议分发逻辑，先定位 `help_interface` 再调用 `show_document(target.page, target.anchor)`。
- `src/one_dragon_qt/widgets/banner.py`：`Banner` 与 `GradientOverlay` 支持可选 `skin: SkinConfig | None = None` 与 `set_skin(skin)`，绘制从上到下渐变透明遮罩并保留顶部/右侧图标可读性阴影。
- `src/zzz_od/gui/app.py`：在底部导航注册 `HelpInterface`（位于「点赞」上方）。

## 三、验收标准

### 自动化验证
- [ ] 以下文件通过 `py_compile` 语法检查：
  - `src/one_dragon_qt/common/skin.py`
  - `src/one_dragon_qt/common/__init__.py`
  - `src/one_dragon_qt/common/navigation.py`
  - `src/one_dragon_qt/widgets/banner.py`
  - `src/one_dragon_qt/logic/help_docs.py`
  - `src/one_dragon_qt/view/help_interface.py`
  - `src/zzz_od/gui/app.py`
- [ ] 第一、二、三期全部单元测试通过（`unittest`）。

### 人工视觉验收（重启 `.app` 后）
- [ ] 首页封面仍正常显示角色图片/视频，顶部角色区域保持清晰，越往下越通透并自然融入主题底色（浅色/深色模式下均无突兀色块）。
- [ ] 顶部标题栏文字与右侧快捷图标依然清晰可读。
- [ ] 左侧底部导航出现「帮助」入口；点击后呈现三栏布局（中间 228px 边栏含搜索框、文档列表、本页目录、上报问题入口；右侧为原生 Markdown 阅读区）。
- [ ] 在帮助页搜索关键词（如 `ppocrv6` 或 `重构`）可过滤列表，点击「本页目录」项可定位到对应章节。
- [ ] 按 `⌘K`（macOS）/`Ctrl+K`（Windows）搜索「帮助」可直接跳转至内嵌帮助中心。
- [ ] Windows 下不破坏现有 `Banner`、`GradientOverlay` 与底部导航布局。

## 四、后续期次衔接
- 第四期可将任务/设置/开发工具/插件页逐步迁移至 Master-Detail 模板，并补齐 `CardDecorations`（`• 已修改`、悬停 `恢复默认`、以及直接调用 `doc:` 协议的 `说明 ↗` 按钮）。
