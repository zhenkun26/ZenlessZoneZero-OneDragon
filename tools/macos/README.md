# 🍎 macOS 云·绝区零一条龙

在 Apple Silicon Mac 上，桌面界面和本机 HTTP / MCP 服务可以运行日常。运行时请保持 Mac 已解锁。桌面任务和普通 `run` 命令使用前台键鼠。需要同时使用其他应用时，可以用下方的后台检查和每日抽签核验。

## 1. 后台检查

本节适用于包含 `background` 子命令的版本，按[安装步骤](#3--安装)取得的分支已经包含。上游 PR 的分支没有这些命令。使用已安装依赖和模型的项目目录，在终端运行。无需启动本机服务。需要指定游戏所在的扩展显示器时，见[副屏用法](#13-将后台任务限定在副屏)。若只需要[离线回放录像店](#12-录像店已营业分支的离线回放)，请直接前往第 1.2 节，无需完成下面的实机准备。

1. 打开已登录的国服云·绝区零，使用普通窗口。默认从大世界开始，选择 `--reconnect` 时也可从云大厅或闲置断开页开始。保持窗口在**同一个桌面**，不要最小化、隐藏或移到其他空间。
2. 关闭一条龙桌面界面和本机服务，切到终端或其他应用。保持游戏在后台。启动命令的终端需要辅助功能、屏幕录制和模拟输入权限。
3. 选择一条命令。运行时可以使用其他应用。若要中止，请在执行命令的终端按 Ctrl+C。游戏变为前台时也会停止后续操作。

| 用途 | 命令 |
| --- | --- |
| 仅检查游戏画面，不发输入 | `tools/macos/onedragon background status` |
| 打开快捷手册，读取日常状态并返回大世界 | `tools/macos/onedragon background daily` |
| 打开普通地图，统计可见区域并返回大世界 | `tools/macos/onedragon background map` |
| 传送至吼吼饼铺，核验已领取并返回 | `tools/macos/onedragon background signin` |
| 本次允许从闲置断开页或云大厅重连一次，再读取日常 | `tools/macos/onedragon background daily --reconnect` |

`daily` 只读取电量、储蓄电量、以太电池数量和活跃度末档标志。它不领奖、不开店、不点咖啡、不刷本。地图检查不会选地点或确认传送。两种任务都要求返回大世界才能报告成功。

**窗口底部被裁切时**　退出全屏后，如果云客户端的内容向下偏移了一条标题栏的高度，`status`、`map`、`daily` 和 `signin` 会自动核对这个布局。无需增加参数或手动移动窗口。地图和手册需要完整可见的居中面板。即使是普通窗口，若辅助功能找到多组可能的游戏内容，命令也会停止。地图和手册在这种布局下的证据见[离线回放](../../docs/develop/testing/macos-input-run.md#19-独立显示器离线验证)。

**重连默认关闭。** 只有 `daily`、`map` 和 `signin` 接受完整的 `--reconnect`。仅在任务开始时尝试一次，要求能核实有效畅玩卡或至少 25 分钟免费时长。命令不会启动已关闭的客户端。遇到需要登录、付费、排队或人工确认的提示会停止。没有定时保活。命令结束后云会话仍可能计时，可再次运行 `background status` 检查。`screen=idle` 表示已看到闲置断开提示。

标准输出的 JSON 中，`status=completed` 表示检查完成。`last_activity_mark=observed` 仅表示看到了末档标志，`unverified` 表示未核实。遇到 `blocked` 请先检查 `reason` 和实际画面。若 `start_attempted=true`，即使没有得到回执，也应先核对云会话状态，避免重复启动。

| 常见原因 | 处理方式 |
| --- | --- |
| `world_required` | 回到大世界，或在大厅、闲置断开页明确选择单次重连 |
| `window_not_visible`、`ambiguous_window` | 检查窗口是否留在同一桌面，等待窗口稳定后重新检查 |
| `game_not_in_background`、`game_activated` | 确认游戏状态后将其他应用切到前台 |
| `allowance_unconfirmed`、`manual_confirmation_required` | 手动核实会员、免费时长和提示内容，程序不会改走全局点击 |
| `no_visual_change`、`stale_frame`、`transition_unconfirmed` | 检查串流是否停滞或延迟，不要盲目重复操作 |
| `map_unconfirmed`、`daily_tab_unconfirmed` | 无法核实地图返回图标或手册日常标签的位置。先查看菜单和上下留边，命令不会向边缘补点 |
| `session_unavailable`、`reward_overlay`、`overlay_detected` | 画面可能出现云端提示、入场文字、奖励或确认弹窗。请先核对当前画面 |
| `district_unconfirmed`、`bakery_unconfirmed` | 检查布亚斯特城区与吼吼饼铺是否已解锁，且在当前地图页可见 |
| `teleport_unconfirmed`、`baker_unconfirmed` | 核对传送提示和角色所在位置，程序不会重发上一步 |
| `claim_not_verified`、`bakery_screen_unconfirmed` | 当天是否已领取无法确认，不选择盲盒 |

### 1.1 后台核验每日抽签

```sh
# 已在大世界时
tools/macos/onedragon background signin

# 在云大厅或闲置断开页时，本次允许重连一次
tools/macos/onedragon background signin --reconnect
```

`signin` 固定走吼吼饼铺路线，和读取快捷手册的 `daily` 是两个任务。请先解锁该传送点，保持普通地图能直接看见「布亚斯特城区」，选区后底部能看见「吼吼饼铺」。使用默认键位 N 和 F。命令会传送到饼铺，核对「吼吼先生」和签到标志，打开集卡机，看到「今日已领取同类型奖励」才点返回。角色会留在饼铺前。

`status=completed`、`signin=already_claimed` 和 `screen=world` 一起表示本次已核实并回到大世界。`reward_claimed=false` 指本次命令没有领奖。后台不会选择盲盒、开盒、兑换物品、切换到其他抽签方式，也不会更新前台的一条龙运行记录。

如果今天还没领，或者需要先点盲盒才能知道其他签到方式的领取结果，命令会停止。中止时可能停在地图、传送确认或店内。请先查看实际画面，尤其是 `unconfirmed_action` 不为空时。这个字段表示已经尝试按下某个键或按钮，结果未知，不能据此重复点击。

**鼠标和焦点**　需要保持指针位置时，建议先手动进入大世界、切回工作应用，再运行不带重连的命令。已连接时的抽签实测中未观察到游戏抢焦，静止对照中指针位置不变。一次从闲置断开页重连的运行中，指针位置曾变化一次。见[实机验证记录](../../docs/develop/testing/macos-input-run.md#17-后台每日抽签的已领取分支)。

客户端启动时可能自行恢复全屏并获得焦点。后台命令不会调整窗口。普通窗口的传送提示里若多识别出一个地图徽标，命令会用选点前的图案和亮色文字交叉核对。证据不符或另有提示时，不会点确认。

### 1.2 录像店已营业分支的离线回放

在项目根目录执行，无需打开游戏、启动服务或授予窗口控制权限。需要已安装的本地 OCR 模型，以及放在项目根目录的配套测试仓 `zzz-od-test/`。

```sh
tools/macos/onedragon background random_play --replay
```

命令用存档画面核对澄辉坪的录像店营业点、店员对话和「正在营业」页面。回放设备模拟到店和界面切换，最后用普通大世界样本核验返回。它不查询当前账号、操作窗口、发按键或点击、改动经营设置或更新运行记录。

- `mode=replay`、`status=replayed`、`input_pairs=0` 表示离线检查完成，真实输入为零。`simulation.business=already_open` 仅表示识别到样本里的「正在营业」。
- `simulation.actions` 记录模拟动作，`simulation.last_screen` 是最后一次识别结果。缺少配套画面会返回 `replay_fixture_unavailable`，缺少本地模型会返回 `ocr_unavailable`。回放不下载资源。
- 录像店的后台入口必须带 `--replay`，不能与 `--reconnect` 同用。前台 `run random_play` 是真实营业任务，会操作账号，不能用来做这项离线检查。

[回放证据与限制](../../docs/develop/testing/macos-input-run.md#18-录像店已营业分支离线回放)

### 1.3 将后台任务限定在副屏

如果已将游戏窗口放在一块扩展显示器上，可以要求后台任务只在该屏幕上运行。可以使用实体副屏或 macOS 已识别的虚拟扩展屏。另一个桌面（Space）、镜像屏和最小化窗口都不能替代扩展屏。命令不会创建显示器、移动窗口或改变显示设置。

在项目根目录执行。第一条命令仅读取显示器信息，不要求游戏或一条龙服务运行。第二条命令要求游戏已经打开，普通窗口完全位于副屏且处于后台，只读检查游戏画面。

```sh
tools/macos/onedragon displays
tools/macos/onedragon background status --display secondary
```

- `eligible=true` 表示这块屏幕符合选择条件，不表示当前游戏窗口一定在该屏幕上。只有一块合格副屏时可以写 `secondary`。有多块时，请指定列表里的 `id`，例如 `tools/macos/onedragon background status --display 42`。这里的 42 是示例，重新连接显示器后应重新查询。
- 状态结果带 `display_id` 表示窗口通过了该屏幕的绑定检查。请同时核对 `status` 和 `screen`。仅状态检查不会验证真实按键或点击。
- `background map`、`background daily` 和 `background signin` 也接受 `--display`，它们会执行原有操作。重连仍需显式指定。录像店只支持离线回放，不能与选屏或重连组合。
- 选项只对本次命令生效。未指定时保留原有行为。显式选屏失败会停止，绝不会转到主屏重试。

| 原因码 | 处理方式 |
|---|---|
| `no_secondary_display`、`ambiguous_display` | 查询显示器列表，确认有可选副屏。多块可用时用编号指定 |
| `display_not_found`、`display_is_primary`、`display_mirrored`、`display_inactive`、`display_overlap` | 复查当前编号、主副屏设置、镜像、休眠及排列 |
| `window_outside_display`、`display_window_unconfirmed` | 核对整个窗口是否在副屏内，包括标题栏和边沿 |
| `display_changed`、`display_window_changed`、`target_changed` | 布局或窗口身份变化。先看实际画面，已发出的操作可能生效 |
| `display_query_failed`、`display_observer_unavailable` | 无法可靠核对系统状态，先排查显示器连接与系统环境 |

[离线验证范围](../../docs/develop/testing/macos-input-run.md#19-独立显示器离线验证)涵盖模拟显示器和窗口，跨屏串流与鼠标行为仍待实机验证。

## 2. 前台任务

**最小化时不能执行日常。** 启动任务时，一条龙会尝试将当前桌面上可见的游戏窗口切到前台。如果窗口已最小化，或一条龙无法确认窗口和焦点，任务就不会启动。只有客户端未运行时才会尝试打开它。运行中失焦后，请在一条龙中点击恢复并手动切回游戏。

**辅助功能支持范围**　云大厅识别出「开始游戏」后，控制器核对原生按钮的窗口、位置、名称和可用状态，再调用 `AXPress`。这一步无需移动鼠标。游戏内仍使用前台键鼠。

**窗口和全屏**　两种模式都要让游戏留在前台。全屏时切回其他桌面可能使游戏窗口暂时不可见。大世界可能铺满整个内容区，地图可能带上下留边，驱动会根据截图选择对应的点击范围。如果画面仍被截断或任务反复提示「未找到地图」，请查看[窗口与全屏对照](../../docs/develop/testing/macos-input-run.md#13-窗口与全屏对照)。长时间停在某个画面可能导致云端断开，遇到登录或付费提示请手动处理。

**单窗取图**　前台任务和后台检查优先使用 ScreenCaptureKit。游戏窗口可见并获准录屏是前提。高窗里，驱动按当前画面选择完整大世界、居中菜单或战斗分区，点击沿用同帧取景。识别或窗口身份有疑问时需重新取图。缺少可选的系统桥时自动使用单窗口 PNG。诊断时可在启动新进程前设置 `OD_MAC_CAPTURE=png`，移除后重新启动即可恢复原生优先。已运行的服务不会读取后来设置的变量。

**自动战斗**　前台运行时，识别可以并行，出招、转向及切人使用同一条输入通道。游戏仍会占用前台键鼠。暂停后由应用内恢复按钮请求继续，重新确认窗口和画面后才会发送下一条指令。普通后台检查不会启动战斗。

## 3. 🚀 安装

1. 准备 Apple Silicon Mac（依赖要求 macOS 14 或更高，实测 26.0.1），打开国服「云·绝区零」，登录并确认能用简体中文进入游戏。
2. 在终端运行 `xcrun --find clang`。如果找不到编译器，运行 `xcode-select --install` 并等安装完成。
3. 在终端执行以下命令。安装需要访问 GitHub Releases、conda-forge 和 PyPI。请选择长期保留、路径无空格的项目目录。

```sh
mkdir -p ~/Developer && cd ~/Developer
git clone --branch work/mac-input-lifecycle https://github.com/zhenkun26/ZenlessZoneZero-OneDragon.git
cd ZenlessZoneZero-OneDragon
tools/macos/setup.sh
tools/macos/onedragon gui
```

安装脚本会创建项目专用的 Conda 环境 `.install/macos/env`、校验四组识别模型，并将「绝区零一条龙」安装到「应用程序」。下载中断可重跑安装命令。需要保留另一份安装时，用 `tools/macos/setup.sh --app-dir "$HOME/Applications/OneDragon"` 指定独立的应用目录，更新和开发测试时沿用同一参数。以后可直接从 Finder 打开。

<details>
<summary>浏览器能访问 GitHub，终端下载超时</summary>

如果已配置 macOS 手动 HTTPS 代理，在同一终端执行以下命令，然后重试下载。只使用自动代理脚本（PAC）的网络，请向网络管理员取得终端可用的代理地址。

```sh
export https_proxy="$(/usr/bin/python3 -c 'from urllib.request import getproxies_macosx_sysconf as p; print(p().get("https", ""))')"
export HTTPS_PROXY="$https_proxy"
export no_proxy="localhost,127.0.0.1,::1${no_proxy:+,$no_proxy}${NO_PROXY:+,$NO_PROXY}"
export NO_PROXY="$no_proxy"
```

</details>

## 4. 🎮 授权与首次运行

1. 打开一条龙的 **设置 → 游戏设置 → 当前桌面应用的系统权限**。在 macOS **系统设置 → 隐私与安全性** 里，为「绝区零一条龙」开启 **辅助功能**（键鼠）和 **屏幕与系统音频录制**（识别画面）。使用全局快捷键时还需开启 **输入监控**。
2. 如果系统列表里找不到应用，在项目目录执行 `open -R "$(cat .install/macos/gui-path)"`，将 Finder 选中的应用添加到对应权限列表。按系统提示重开应用，回到游戏设置点「刷新」。首次截图若弹出录制确认，点允许后继续任务。
3. 在 **一条龙 → 每日抽签** 的任务卡点「运行」，用它验证入场、识别和操作。要运行整组日常，勾选所需任务后点「开始」。

macOS 使用 CPU 识别画面。**资源** 页可以更新模型，代码更新请按下方「更新与卸载」操作。

## 5. 🛠️ 本机服务（可选）

从项目目录执行。首次运行 `doctor` 时，如提示缺少权限，给启动服务的终端开启对应权限并重开终端。

```sh
tools/macos/onedragon doctor
tools/macos/onedragon start
tools/macos/onedragon status
```

| 用途 | 命令或地址 |
| --- | --- |
| 主动尝试还原已运行的客户端并核对前台窗口，会切换焦点，不启动任务 | `tools/macos/onedragon focus` |
| 执行当前启用的日常 | `tools/macos/onedragon one-dragon` |
| 列出任务 / 单独运行每日抽签 | `tools/macos/onedragon apps` / `tools/macos/onedragon run daily_signin` |
| 停止当前任务 / 关闭服务 | `tools/macos/onedragon cancel` / `tools/macos/onedragon stop` |
| MCP（Streamable HTTP） | `http://127.0.0.1:23001/mcp` |

桌面和服务共用账号，等当前任务结束后再切换入口。桌面和服务日志分别在 `.install/macos/gui.log` 和 `.install/macos/server.log`。[HTTP 与 MCP 接口](../../docs/develop/zzz/backend/README.md)

## 6. 🧪 开发测试（可选）

在项目根目录检出配套测试并运行完整回归。主仓与测试仓使用同名分支，更新时需要一起拉取。

```sh
tools/macos/setup.sh --dev
git clone --branch work/mac-input-lifecycle https://github.com/zhenkun26/zzz-od-test.git zzz-od-test
tools/macos/onedragon test -q
```

### 6.1 只测原生采集

在仓库根目录使用项目已安装的 Python。系统需已授予屏幕录制权限，并能导入可选的 `ScreenCaptureKit`、`CoreMedia`、`dispatch` 桥接模块。基准程序只创建自己的非激活面板，不要求运行游戏，不发送输入。第二条命令验证小窗口的 Retina 像素。两次运行都会在退出时关闭测试窗口。

```sh
PYTHONPATH="$PWD/src" .install/macos/env/bin/python -B tools/macos/benchmark_capture.py --self-test
PYTHONPATH="$PWD/src" .install/macos/env/bin/python -B tools/macos/benchmark_capture.py --self-test --small
```

输出包含原生取帧和单窗口 PNG 的中位耗时与 P95、冷启动、重开和静止采样。计时只覆盖测试面板取图、裁剪与缩放。参见[验收范围](../../docs/develop/testing/macos-input-run.md#110-单窗流分区映射与战斗输入)。

## 7. 🧹 更新与卸载

- **从上游分支迁移**　原 `feat/macos-cloud-client`、`feat/cloud-client-macos` 或 `feat/cloud-client-macos-v2` 用户先退出桌面应用、停止服务，备份 `config/` 和自定义画面。工作区干净后依次执行 `git remote set-url origin https://github.com/zhenkun26/ZenlessZoneZero-OneDragon.git`、`git fetch origin`、`git switch work/mac-input-lifecycle`、`tools/macos/setup.sh`。如编辑过旧版内置云画面，请对照 `src/zzz_od/cloud/screen_info/` 合入自己的修改。
- **更新**　退出桌面应用、关闭服务，备份 `config/` 和自定义资源。在项目目录执行 `git pull --ff-only`、`tools/macos/setup.sh`，再重新打开。
- **卸载**　退出应用、关闭服务。用 `cat .install/macos/gui-path` 和 `dirname "$(readlink .install/macos/qt-plugins)"` 查到应用与本项目的 Qt 缓存，将这两项和项目中的 `.install/macos/` 移到废纸篓即可删除运行环境。若也要移除模型和源码，备份 `config/` 和自定义资源后再删除项目目录。

## 8. 🙌 macOS 版本贡献者

- [zhenkun26](https://github.com/zhenkun26)：本仓库的 macOS 版本维护与桌面界面。
- [baowendin](https://github.com/baowendin)：上游 [OneDragon-Anything/ZenlessZoneZero-OneDragon#3179](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon/pull/3179)「支持云·绝区零和 macOS 桌面运行」，是本版本 macOS 适配的基础。
