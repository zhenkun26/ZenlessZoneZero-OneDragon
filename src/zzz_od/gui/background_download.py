"""主页背景的后台下载线程。每种背景每天最多更新一次。"""

import contextlib
from datetime import datetime, timedelta
from pathlib import Path

import requests
from PySide6.QtCore import QThread, Signal

from one_dragon.utils import os_utils
from one_dragon.utils.log_utils import log
from zzz_od.context.zzz_context import ZContext


class BaseThread(QThread):
    """基础线程类，提供统一的 _is_running 管理"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_running = False

    def run(self):
        self._is_running = True
        try:
            self._run_impl()  # 子类实现具体逻辑
        finally:
            self._is_running = False

    def _run_impl(self):
        """子类需要实现的具体逻辑"""
        raise NotImplementedError

    def stop(self):
        """安全停止线程"""
        self._is_running = False
        if self.isRunning():
            self.quit()
            self.wait(3000)  # 等待最多3秒
            if self.isRunning():
                self.terminate()
                self.wait()


class BackgroundImageDownloader(BaseThread):
    """背景图片下载器"""
    image_downloaded = Signal(bool)
    download_starting = Signal()

    def __init__(self, ctx: ZContext, download_type: str, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.download_type = download_type

        ui_dir = Path(os_utils.get_path_under_work_dir('assets', 'ui'))

        if download_type == "version_poster":
            self.save_path = ui_dir / 'version_poster.webp'
            self.url = "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getGames?launcher_id=jGHBHlcOq1&language=zh-cn"
            self.config_key = f'last_{download_type}_fetch_time'
            self.error_msg = "版本海报异步获取失败"
        elif download_type == "static_background":
            self.save_path = ui_dir / 'static_background.webp'
            self.url = "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getAllGameBasicInfo?launcher_id=jGHBHlcOq1&language=zh-cn"
            self.config_key = f'last_{download_type}_fetch_time'
            self.error_msg = "静态背景异步获取失败"
        elif download_type == "dynamic_background":
            self.save_path = ui_dir / 'dynamic_background.webm'
            self.url = "https://hyp-api.mihoyo.com/hyp/hyp-connect/api/getAllGameBasicInfo?launcher_id=jGHBHlcOq1&language=zh-cn"
            self.config_key = f'last_{download_type}_fetch_time'
            self.error_msg = "动态背景异步获取失败"

    def _run_impl(self):
        if not self.save_path.exists():
            self.get()

        last_fetch_time_str = getattr(self.ctx.custom_config, self.config_key)
        if last_fetch_time_str:
            try:
                last_fetch_time = datetime.strptime(last_fetch_time_str, '%Y-%m-%d %H:%M:%S')
                if datetime.now() - last_fetch_time >= timedelta(days=1):
                    self.get()
            except ValueError:
                self.get()
        else:
            self.get()

    def get(self):
        if not self._is_running:
            return

        success = False
        try:
            with requests.get(self.url, timeout=5) as resp:
                data = resp.json()

            result = self._extract_media_url(data)
            if not result:
                return

            # 动态背景使用流式下载避免内存溢出
            if self.download_type == "dynamic_background":
                success = self._download_dynamic_background_video(result)
            else:
                # 普通图片下载
                with requests.get(result, timeout=5) as img_resp:
                    if img_resp.status_code == 200:
                        self._save_image(img_resp.content)
                        success = True

            if success:
                setattr(self.ctx.custom_config, self.config_key, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                # 使用队列连接确保线程安全
                self.image_downloaded.emit(True)

        except Exception as e:
            log.error(f"{self.error_msg}: {e}")

    def _extract_media_url(self, data):
        """提取图片/视频URL"""
        if self.download_type == "version_poster":
            for game in data.get("data", {}).get("games", []):
                if game.get("biz") != "nap_cn":
                    continue

                display = game.get("display", {})
                background = display.get("background", {})
                if background:
                    return background.get("url")
        elif self.download_type == "static_background":
            for game in data.get("data", {}).get("game_info_list", []):
                if game.get("game", {}).get("biz") != "nap_cn":
                    continue

                backgrounds = game.get("backgrounds", [])
                if backgrounds:
                    return backgrounds[0]["background"]["url"]
        elif self.download_type == "dynamic_background":
            for game in data.get("data", {}).get("game_info_list", []):
                if game.get("game", {}).get("biz") != "nap_cn":
                    continue

                backgrounds = game.get("backgrounds", [])
                for bg in backgrounds:
                    if bg.get("type") == "BACKGROUND_TYPE_VIDEO":
                        video_url = bg.get("video", {}).get("url")
                        if video_url:
                            return video_url
        return None

    def _save_image(self, content: bytes):
        """保存图片，确保临时文件被正确清理"""
        temp_path: Path = self.save_path.with_suffix(self.save_path.suffix + '.tmp')
        try:
            with temp_path.open('wb') as f:
                f.write(content)
                f.flush()
            temp_path.replace(self.save_path)
        except Exception:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except Exception as cleanup_err:
                    log.warning(f"清理临时文件失败: {cleanup_err}")
            raise

    def _download_dynamic_background_video(self, video_url: str) -> bool:
        """下载动态背景视频，确保取消时清理临时文件"""
        self.download_starting.emit()

        temp_path: Path = self.save_path.with_suffix(self.save_path.suffix + '.tmp')
        download_success = False
        cancelled = False
        status_ok = False

        try:
            with requests.get(video_url, stream=True, timeout=30) as r:
                try:
                    r.raise_for_status()
                    status_ok = True
                except Exception:
                    status_ok = False

                if status_ok:
                    with temp_path.open('wb') as f:
                        for chunk in r.iter_content(chunk_size=256 * 1024):
                            if not self._is_running:
                                cancelled = True
                                break
                            if chunk:
                                f.write(chunk)
                        if not cancelled:
                            f.flush()
                            download_success = True
        finally:
            if temp_path.exists() and not download_success:
                with contextlib.suppress(Exception):
                    temp_path.unlink()

        if not status_ok or cancelled or not download_success:
            return False

        try:
            temp_path.replace(self.save_path)
        except Exception:
            if temp_path.exists():
                with contextlib.suppress(Exception):
                    temp_path.unlink()
            raise

        return True
