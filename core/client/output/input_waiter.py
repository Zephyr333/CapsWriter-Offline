"""语音上屏协调器。仅在收到结果或用户点击时探测焦点。"""
import asyncio
import logging
import time

import keyboard
from config_client import ClientConfig as Config
from core.tools.asyncio_to_thread import to_thread
from core.tools.window_detector import get_active_window_info
from .windows_focus import detect_target, still_focused

logger = logging.getLogger(__name__)


def _join(left, right):
    if not left or not right or left[-1].isspace() or right[0].isspace():
        return left + right
    if right[0] in "，。！？；：、,.!?;:":
        return left + right
    if left[-1] in "，。！？；：、":
        return left + right
    separator = " " if left[-1].isascii() and right[0].isascii() else "，"
    return left + separator + right


def _probe(point=None):
    try:
        return detect_target(point)
    except OSError as exc:
        # 控件已销毁、跨权限访问失败、UIA 提供程序暂时无响应等。
        logger.debug("无法确认输入焦点: %s", exc)
        return None


class InputWaiter:
    """客户端每次只处理一条识别消息。等待点击时不阻塞接收循环。"""

    def __init__(self, loop, write):
        self.loop = loop
        self.write = write
        self.pending = ""
        self.target = None
        self.preparing = False
        self.deferred = False
        self.epoch = 0
        self.click_id = 0
        self.timer = None
        self.deadline = 0
        self.lock = asyncio.Lock()
        self.closed = False

    def cancel(self):
        self.epoch += 1
        self.pending = ""
        self.preparing = False
        self._idle()

    def close(self):
        self.closed = True
        self.cancel()

    def _renew(self):
        if self.timer:
            self.timer.cancel()
        seconds = float(getattr(Config, "wait_for_input_timeout", 30))
        self.deadline = time.monotonic() + seconds
        self.timer = self.loop.call_later(seconds, self.cancel)

    def _valid(self, epoch):
        return (not self.closed and self.epoch == epoch
                and (not self.deadline or time.monotonic() < self.deadline))

    async def begin(self):
        """润色前先确认目标。已有暂存时，仅接受主动点击，不因切窗自动放行。"""
        # 先完成前一次粘贴（包括失败时归还文字），再开始新一段。
        async with self.lock:
            return await self._begin()

    async def _begin(self):
        if self.deadline and time.monotonic() >= self.deadline:
            self.cancel()
        if not self.pending:
            self.epoch += 1
        epoch = self.epoch
        self.preparing = True
        if self.pending:
            self._renew()
        else:
            self.target = None
            self.deferred = False
            click_id = self.click_id
            target = await to_thread(_probe)
            if self._valid(epoch) and self.click_id == click_id:
                self.target = target
                self.deferred = target is None
                if self.deferred:
                    self._renew()
        return epoch

    def on_click(self, point):
        if self.closed or not (self.preparing or self.pending):
            return
        self.click_id += 1
        self.target = None
        self.loop.create_task(self._clicked(point, self.epoch, self.click_id))

    async def _clicked(self, point, epoch, click_id):
        # 鼠标钩子可能比目标应用先收到消息，首次未命中时短暂重试。
        for pause in (0, 0.02, 0.04):
            if pause:
                await asyncio.sleep(pause)
            if not self._valid(epoch) or click_id != self.click_id:
                return
            target = await to_thread(_probe, point)
            if not self._valid(epoch) or click_id != self.click_id:
                return
            if target and still_focused(target):
                self.target = target
                await self._flush(epoch)
                return

    async def finish(self, text, epoch):
        if not self._valid(epoch):
            return
        self.preparing = False
        if text:
            self.pending = _join(self.pending, text)
            if self.deferred or not self.target:
                self.deferred = True
                self._renew()
        await self._flush(epoch)
        if self._valid(epoch) and not self.pending and not text:
            self._idle()

    def _idle(self):
        self.target = None
        self.deferred = False
        self.click_id += 1
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.deadline = 0

    async def _flush(self, epoch):
        async with self.lock:
            target, click_id = self.target, self.click_id
            if not self.pending or not target or not self._valid(epoch):
                return

            def valid():
                return (self._valid(epoch) and self.click_id == click_id
                        and still_focused(target))

            async def check():
                return valid() and await to_thread(_probe) == target and valid()

            if await check():
                app = get_active_window_info().get("process_name", "").lower()
                paste = Config.paste or any(app == name.lower() for name in Config.paste_apps)
                text, self.pending = self.pending, ""
                deferred = self.deferred
                # 多行补输入走粘贴，防止模拟换行键在聊天软件中意外发送。
                if deferred and any(char in text for char in "\r\n\t"):
                    paste = True
                try:
                    sent = await self.write(text, paste, check)
                except Exception:
                    # 输出可能已部分成功，禁止自动重放。
                    logger.exception("语音上屏中断")
                    if self._valid(epoch) and not self.pending and not self.preparing:
                        self._idle()
                    return
                if not self._valid(epoch):
                    return
                if sent:
                    if not deferred and valid():
                        self._schedule_enter(app, target, epoch)
                    if not self.pending and not self.preparing:
                        self._idle()
                    return
                self.pending = _join(text, self.pending)
            if self._valid(epoch) and self.click_id == click_id:
                self.target = None
                self.deferred = True
                if not self.timer:
                    self._renew()

    def _schedule_enter(self, app, target, epoch):
        async def send(delay):
            await asyncio.sleep(delay)
            if (self._valid(epoch) and not self.pending and not self.preparing
                    and await to_thread(_probe) == target and still_focused(target)
                    and self._valid(epoch)):
                keyboard.press_and_release("enter")

        for name, delay in Config.enter_apps:
            if app == name.lower():
                self.loop.create_task(send(delay))
                break

    def stream_allowed(self, epoch, target):
        """在润色工作线程检查每次写入。流式输出开始后不跨控件续写。"""
        return (self._valid(epoch) and self.target == target and still_focused(target)
                and _probe() == target and self._valid(epoch) and self.target == target)

    def keep_remainder(self, epoch, text):
        """流式写入中途失焦，只保留还没有发出的部分，等下一次明确点击。"""
        if self._valid(epoch):
            self.preparing = False
            self.deferred = True
            self.target = None
            self.pending = text
            self._renew()

    def end_stream(self, epoch, target):
        if self._valid(epoch):
            if self.target == target and still_focused(target):
                app = get_active_window_info().get("process_name", "").lower()
                self._schedule_enter(app, target, epoch)
            self._idle()
            self.preparing = False
