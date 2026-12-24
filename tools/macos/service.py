"""在当前用户的图形会话里管理项目自己的后端进程。"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import psutil
import requests

from zzz_od.backend.entry import DEFAULT_HOST as HOST
from zzz_od.backend.entry import DEFAULT_PORT as PORT
from zzz_od.macos.mcp_service import SERVER_LOG, STATE_DIR

if TYPE_CHECKING:
    from collections.abc import Callable

    from cv2.typing import MatLike

    from zzz_od.macos.window import CloudWindow

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / STATE_DIR
PID_FILE = STATE / 'server.json'
LOG = ROOT / SERVER_LOG
BASE = f'http://{HOST}:{PORT}'
MODULE = 'zzz_od.backend.entry.server'
HTTP = requests.Session()
HTTP.trust_env = False


def api(path, *, post=False, timeout=5):
    response = HTTP.request('POST' if post else 'GET', BASE + path, timeout=timeout)
    response.raise_for_status()
    return response.json()


def managed_process():
    """PID 可能复用，核对创建时间、入口和项目路径后才允许发信号。"""
    if not PID_FILE.exists():
        return None
    try:
        info = json.loads(PID_FILE.read_text())
        process = psutil.Process(info['pid'])
        if (
            process.create_time() == info['created']
            and process.cwd() == str(ROOT)
            and process.cmdline()[1:3] == ['-m', MODULE]
        ):
            return process
    except (psutil.NoSuchProcess, KeyError, ValueError):
        return None
    return None


def ready():
    try:
        health = api('/health', timeout=1)
        return health.get('server') == 'zzz_od' and health.get('ready') is True
    except (requests.RequestException, ValueError):
        return False


def start():
    if managed_process():
        if ready():
            print(f'服务已就绪  {BASE}/mcp')
            return
        sys.exit(f'服务正在启动或初始化失败，请查看 {LOG}')
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, PORT))
        except OSError:
            sys.exit(f'本机端口 {PORT} 已被占用')
    with LOG.open('ab') as log:
        child = subprocess.Popen(
            [sys.executable, '-m', MODULE, '--host', HOST, '--port', str(PORT)],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, 'PYTHONUNBUFFERED': '1'},
        )
    started = False
    try:
        process = psutil.Process(child.pid)
        pid_temp = PID_FILE.with_suffix('.tmp')
        pid_temp.write_text(
            json.dumps({'pid': child.pid, 'created': process.create_time()})
        )
        pid_temp.replace(PID_FILE)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline and child.poll() is None:
            if ready() and child.poll() is None:
                started = True
                print(f'服务已就绪  {BASE}/mcp  PID {child.pid}')
                return
            time.sleep(0.4)
        sys.exit(f'启动失败，请查看 {LOG}')
    finally:
        if not started:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            PID_FILE.unlink(missing_ok=True)


def stop():
    process = managed_process()
    if not process:
        print('本项目服务已停止')
        return
    if ready() and api('/game/status').get('state') == 'running':
        api('/game/stop', post=True)
        for _ in range(50):
            if api('/game/status').get('state') != 'running':
                break
            time.sleep(0.2)
        else:
            sys.exit('任务正在收尾，请稍后再停止服务')
    process.terminate()
    process.wait(timeout=15)
    PID_FILE.unlink(missing_ok=True)
    print('服务已停止')


@contextmanager
def _exclusive_start() -> Iterator[None]:
    """后台任务运行中不能排队等待激活游戏，否则任务结束后会突然抢焦。"""
    with (STATE / 'service.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('Mac 启动器或后台检查正在运行')
        yield


def _store_replay() -> None:
    from one_dragon.utils import cv2_utils
    from zzz_od.macos.background_replay import replay_random_play
    from zzz_od.macos.background_vision import BackgroundVision

    def load(screen: str, state: str) -> MatLike | None:
        """仅加载配套测试仓的 sRGB 画面，不执行测试仓代码。"""
        path = ROOT / 'zzz-od-test' / 'screens' / screen / f'{state}.webp'
        return cv2_utils.read_image(str(path)) if path.is_file() else None

    # 回放只向调用方输出结构化结果，不让模型初始化日志触发共享日志文件轮换。
    previous = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        result = replay_random_play(load, BackgroundVision.local)
    finally:
        logging.disable(previous)
    print(json.dumps(result, ensure_ascii=False))
    if result['status'] != 'replayed':
        sys.exit(2)


def _displays() -> None:
    import Quartz

    from zzz_od.macos.background import Blocked
    from zzz_od.macos.background_display import read_displays

    try:
        screens = read_displays(Quartz)
    except Blocked as exc:
        print(json.dumps({'status': 'blocked', 'reason': str(exc)}))
        sys.exit(2)
    print(json.dumps({'status': 'completed', 'displays': [s.describe(screens) for s in screens]}))


def _background(
    name: str, *, reconnect: bool, display: str | None = None,
    configure: Callable[[CloudWindow], None] | None = None,
) -> None:
    from zzz_od.macos.background import Task
    from zzz_od.macos.background_input import run_background

    try:
        task = Task(name)
    except ValueError:
        sys.exit('后台检查仅支持 status、map、daily 和 signin')
    with _exclusive_start():
        runner = run_background if configure is None else partial(run_background, configure=configure)
        result = runner(task, lambda: managed_process() is not None, reconnect=reconnect, display=display)
    print(json.dumps(result, ensure_ascii=False))
    if result['status'] != 'completed':
        sys.exit(2)


def main(*, configure: Callable[[CloudWindow], None] | None = None) -> None:
    parser = argparse.ArgumentParser(description='云·绝区零本机服务', allow_abbrev=False)
    parser.add_argument(
        'action',
        nargs='?',
        default='status',
        choices=[
            'gui',
            'start',
            'stop',
            'status',
            'enter',
            'apps',
            'run',
            'one-dragon',
            'cancel',
            'doctor',
            'focus',
            'background',
            'displays',
        ],
    )
    parser.add_argument('app_id', nargs='?')
    parser.add_argument('--reconnect', action='store_true', help='后台 daily/map/signin 核实权益后尝试重连一次')
    parser.add_argument('--replay', action='store_true', help='仅用本地存档回放录像店已营业分支')
    parser.add_argument(
        '--display', action='append', metavar='secondary|ID',
        help='仅限后台任务，将窗口限定在唯一合格副屏或 displays 列出的副屏编号上',
    )
    args = parser.parse_args()
    display = None
    if args.display is not None:
        from zzz_od.macos.background_display import valid_selector

        if args.action != 'background' or args.app_id not in (None, 'status', 'daily', 'map', 'signin') or args.replay:
            parser.error('--display 仅支持 background status、daily、map 或 signin')
        if len(args.display) != 1 or not valid_selector(args.display[0]):
            parser.error('--display 只能指定一次，值为 secondary 或 displays 列出的正整数编号')
        display = args.display[0]
    if args.reconnect and (args.action != 'background' or args.app_id not in ('daily', 'map', 'signin')):
        parser.error('--reconnect 仅支持 background daily、map 或 signin')
    store = args.action == 'background' and args.app_id == 'random_play'
    if args.replay and not store:
        parser.error('--replay 仅支持 background random_play')
    if args.action == 'displays':
        if args.app_id is not None:
            parser.error('displays 不接受额外参数')
        _displays()
        return
    if store:
        if not args.replay:
            parser.error('录像店目前仅支持离线回放，请使用 background random_play --replay')
        _store_replay()
        return
    if args.action == 'background':
        _background(args.app_id or 'status', reconnect=args.reconnect, display=display, configure=configure)
        return
    if args.action == 'gui':
        import AppKit

        from one_dragon.utils.macos_desktop import start_desktop_app

        try:
            with _exclusive_start():
                start_desktop_app(ROOT)
                # Launch Services 接受请求和实际出现进程之间存在异步交接。
                for _ in range(50):
                    if AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_('com.onedragon.zzz.macos'):
                        return
                    time.sleep(0.1)
                sys.exit('尚未确认桌面应用启动，请先检查桌面应用状态')
        except FileNotFoundError:
            sys.exit('请先运行 tools/macos/setup.sh 安装桌面界面')
        return
    if args.action == 'focus':
        from zzz_od.macos.permissions import read_permissions
        from zzz_od.macos.window import CloudWindow

        if not read_permissions()['辅助功能']:
            sys.exit('需要辅助功能权限才能核对云游戏窗口')
        with _exclusive_start():
            if not CloudWindow(1920, 1080).restore_foreground():
                sys.exit('没有确认云·绝区零前台窗口，请检查客户端是否已打开并登录')
        print('已确认云·绝区零前台窗口')
        return
    if args.action == 'doctor':
        from zzz_od.macos.permissions import read_permissions
        from zzz_od.macos.window import CloudWindow, cloud_client_url

        window = CloudWindow(1920, 1080)
        app = cloud_client_url()
        permissions = read_permissions()
        print('Python', sys.executable)
        print('云客户端', app.path() if app else '未找到')
        print(' '.join(f'{name} {value}' for name, value in permissions.items()))
        print('云客户端内容区', window.win_rect, '前台', window.is_win_active)
        if not (app and all(permissions[name] for name in ('辅助功能', '屏幕录制', '模拟输入'))):
            sys.exit('请检查云客户端安装和启动本服务的应用权限')
        return
    if args.action in ('start', 'stop'):
        with _exclusive_start():
            start() if args.action == 'start' else stop()
        return
    if not managed_process() or not ready():
        sys.exit('服务尚未就绪，请运行 tools/macos/onedragon start')
    if args.action == 'status':
        print(f'服务已就绪  {BASE}/mcp')
        print(api('/game/window'))
        print(api('/game/status'))
    elif args.action == 'apps':
        for app in api('/game/applications')['applications']:
            print(app['app_id'], app['app_name'], app.get('description') or '')
    elif args.action == 'cancel':
        print(api('/game/stop', post=True))
    else:
        if args.action == 'run' and not args.app_id:
            parser.error('run 需要应用 ID，运行 apps 查看列表')
        endpoint = {
            'enter': 'enter',
            'run': 'run/standalone',
            'one-dragon': 'run/one-dragon',
        }[args.action]
        query = {'block': 'false'}
        if args.action == 'run':
            query['app_id'] = args.app_id
        result = api(f'/game/{endpoint}?{urlencode(query)}', post=True)
        print(result)
        if not result.get('started'):
            sys.exit(1)


if __name__ == '__main__':
    from zzz_od.macos.native_capture import install_capture

    try:
        main(configure=install_capture)
    except (psutil.Error, requests.RequestException, OSError) as exc:
        sys.exit(f'服务操作失败，详情请查看 {LOG}。{exc}')
