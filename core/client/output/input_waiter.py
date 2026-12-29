"""语音上屏协调器。仅在收到结果或用户点击时探测焦点。"""
import asyncio
import logging
import time

import keyboard
from config_client import ClientConfig as Config
from core.tools.asyncio_to_thread import to_thread
from core.tools.window_detector import get_active_window_info
from .windows_focus import detect_target, last_reject_reason, still_focused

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


def _same_target(expected, current):
    if not expected or not current or expected[:2] != current[:2]:
        return False
    if expected[2] == current[2]:
        return True
    # 同一窗口/焦点 HWND 下，若有一侧因 UIA 超时退化为类名或字符串标识，不视为切换控件。
    return not (isinstance(expected[2], tuple) and isinstance(current[2], tuple))


def _probe_with_reason(point=None):
    try:
        target = detect_target(point)
    except OSError as exc:
        # 控件已销毁、跨权限访问失败、UIA 提供程序暂时无响应等。
        logger.debug("无法确认输入焦点: %s", exc)
        return None, f"os_error:{exc}"
    if target is None:
        return None, last_reject_reason() or "unknown"
    return target, "ok"


def _probe(point=None):
    return _probe_with_reason(point)[0]


class InputWaiter:
    """客户端每次只处理一条识别消息。等待点击时不阻塞接收循环。"""

    def __init__(self, loop, write):
        self.loop = loop
        self.write = write
        self.pending = ""
        self.target = None
        self.target_at = 0.0
        self.preparing = False
        self.deferred = False
        self.epoch = 0
        self.click_id = 0
        self.timer = None
        self.deadline = 0
        self.lock = asyncio.Lock()
        self.closed = False

    def cancel(self, reason="cancel"):
        if self.pending:
            logger.info("已取消等待输入 (%s)", reason)
        self.epoch += 1
        self.pending = ""
        self.preparing = False
        self._idle()

    def close(self):
        self.closed = True
        self.cancel("close")

    def _renew(self):
        if self.timer:
            self.timer.cancel()
        seconds = float(getattr(Config, "wait_for_input_timeout", 30))
        self.deadline = time.monotonic() + seconds
        self.timer = self.loop.call_later(seconds, self.cancel, "timeout")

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
            self.cancel("timeout")
        if not self.pending:
            self.epoch += 1
        epoch = self.epoch
        self.preparing = True
        if self.pending:
            remaining = max(0.0, self.deadline - time.monotonic()) if self.deadline else 0.0
            logger.info("语音等待输入: 已有待输入内容(剩余%.1fs)，追加并等待点击", remaining)
            self._renew()
        else:
            self.target = None
            self.target_at = 0.0
            self.deferred = False
            click_id = self.click_id
            target, reason = await to_thread(_probe_with_reason)
            if self._valid(epoch) and self.click_id == click_id:
                self.target = target
                self.target_at = time.monotonic() if target else 0.0
                self.deferred = target is None
                if self.deferred:
                    logger.info("语音等待输入: 当前焦点不可输入 (%s)", reason)
                    self._renew()
        return epoch

    def on_click(self, point):
        if self.closed or not (self.preparing or self.pending):
            return
        self.click_id += 1
        self.target = None
        self.target_at = 0.0
        self.loop.create_task(self._clicked(point, self.epoch, self.click_id))

    async def _clicked(self, point, epoch, click_id):
        # 鼠标钩子可能比目标应用先收到消息，首次未命中时短暂重试。
        last_reason = ""
        for pause in (0, 0.02, 0.04):
            if pause:
                await asyncio.sleep(pause)
            if not self._valid(epoch) or click_id != self.click_id:
                return
            target, last_reason = await to_thread(_probe_with_reason, point)
            if not self._valid(epoch) or click_id != self.click_id:
                return
            if target and still_focused(target):
                self.target = target
                self.target_at = time.monotonic()
                await self._flush(epoch)
                return
        if self._valid(epoch) and click_id == self.click_id and self.pending:
            logger.info("等待输入期间点击未触发: %s", last_reason or "focus_not_ready")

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
        self.target_at = 0.0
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

            recheck_reason = [""]

            def valid():
                return (self._valid(epoch) and self.click_id == click_id
                        and still_focused(target))

            async def check():
                if not valid():
                    recheck_reason[0] = "focus_or_epoch_changed"
                    return False
                current, reason = await to_thread(_probe_with_reason)
                if not _same_target(target, current):
                    recheck_reason[0] = (
                        reason if current is None else f"target_changed:{target[2]}->{current[2]}"
                    )
                    return False
                if not valid():
                    recheck_reason[0] = "focus_or_epoch_changed"
                    return False
                return True

            fresh_immediate = (
                not self.deferred and self.target_at and (time.monotonic() - self.target_at) < 0.05
            )
            ready = valid() if fresh_immediate else await check()
            if not ready and not recheck_reason[0]:
                recheck_reason[0] = "focus_or_epoch_changed"

            if ready:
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
                    if deferred:
                        logger.info("等待输入已触发上屏")
                    if not deferred and valid():
                        self._schedule_enter(app, target, epoch)
                    if not self.pending and not self.preparing:
                        self._idle()
                    return
                self.pending = _join(text, self.pending)
            if self._valid(epoch) and self.click_id == click_id:
                logger.info(
                    "语音上屏前焦点复核未通过，转为等待点击 (%s)",
                    recheck_reason[0] or "write_aborted",
                )
                self.target = None
                self.target_at = 0.0
                self.deferred = True
                if not self.timer:
                    self._renew()

    def _schedule_enter(self, app, target, epoch):
        async def send(delay):
            await asyncio.sleep(delay)
            if (self._valid(epoch) and not self.pending and not self.preparing
                    and _same_target(target, await to_thread(_probe)) and still_focused(target)
                    and self._valid(epoch)):
                keyboard.press_and_release("enter")

        for name, delay in Config.enter_apps:
            if app == name.lower():
                self.loop.create_task(send(delay))
                break

    def stream_allowed(self, epoch, target):
        """在润色工作线程检查每次写入。流式输出开始后不跨控件续写。"""
        return (self._valid(epoch) and self.target == target and still_focused(target)
                and _same_target(target, _probe()) and self._valid(epoch) and self.target == target)

    def keep_remainder(self, epoch, text):
        """流式写入中途失焦，只保留还没有发出的部分，等下一次明确点击。"""
        if self._valid(epoch):
            logger.info("流式输出中途失焦，剩余内容转为等待点击")
            self.preparing = False
            self.deferred = True
            self.target = None
            self.target_at = 0.0
            self.pending = text
            self._renew()

    def end_stream(self, epoch, target):
        if self._valid(epoch):
            if self.target == target and still_focused(target):
                app = get_active_window_info().get("process_name", "").lower()
                self._schedule_enter(app, target, epoch)
            self._idle()
            self.preparing = False
