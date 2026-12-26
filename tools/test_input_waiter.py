"""Windows 客户端回归测试。只模拟输入事件，不向桌面写字、不操作系统剪贴板。"""
import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config_client import ClientConfig as Config
from core.client.output import input_waiter as gate
from core.client.output.text_output import TextOutput
from core.client.llm.llm_output_typing import handle_typing_mode
from core.client.shortcut.shortcut_manager import ShortcutManager
from core.client.clipboard import clipboard


class WaitingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.focus = None
        self.app = "editor.exe"
        self.sent = []
        self.enter = []
        self.target = (1, 2, (3, 4))
        self.point = (42, 32)
        self.probe = lambda pt=None: self.focus if pt in (None, self.point) else None
        for module, key, value in [
            (gate, "detect_target", lambda pt=None: self.probe(pt)),
            (gate, "still_focused", lambda target: target == self.focus),
            (gate, "get_active_window_info", lambda: {"process_name": self.app}),
            (gate.keyboard, "write", lambda text: self.sent.append((text, False))),
            (gate.keyboard, "press_and_release", self.enter.append),
            (Config, "wait_for_input", True), (Config, "wait_for_input_timeout", 30),
            (Config, "paste", False), (Config, "paste_apps", ["WeiXin.exe"]),
            (Config, "enter_apps", [("editor.exe", 0.01)]),
        ]:
            mock = patch.object(module, key, value)
            mock.start()
            self.addCleanup(mock.stop)
        self.output = TextOutput(self.loop)
        self.wait = self.output.waiter
        self.addCleanup(self.wait.close)
        self.shortcut = ShortcutManager(SimpleNamespace(output=self.output, loop=self.loop), [])
        self.addCleanup(self.shortcut.stop)
        self.mouse = self.shortcut.create_mouse_filter()
        self.keys = self.shortcut.create_keyboard_filter()

    def click(self, point=None, flags=0):
        x, y = point or self.point
        data = SimpleNamespace(flags=flags, pt=SimpleNamespace(x=x, y=y))
        for msg in (0x201, 0x202):
            self.assertTrue(self.mouse(msg, data))

    async def test_immediate_and_disabled(self):
        self.focus = self.target
        await self.output.output("有焦点")
        await asyncio.sleep(.05)
        self.assertEqual(self.enter, ["enter"])
        self.focus = None
        Config.wait_for_input = False
        await TextOutput(self.loop).output("旧模式")
        self.assertEqual(self.sent, [("有焦点", False), ("旧模式", False)])

    async def test_switch_blank_append_and_double_click(self):
        await self.output.output("第一句")
        deadline = self.wait.deadline
        self.focus = self.target  # 仅切窗
        await asyncio.sleep(.02)
        await self.output.output("第二句")
        self.assertGreater(self.wait.deadline, deadline)
        self.click((1, 1))
        await asyncio.sleep(.12)
        self.click(flags=1)
        await asyncio.sleep(.02)
        self.assertFalse(self.sent)
        self.click()
        self.click()
        await asyncio.sleep(.09)
        self.assertEqual(self.sent, [("第一句，第二句", False)])
        self.assertFalse(self.enter)
        self.assertFalse(self.wait.pending)
        self.assertIsNone(self.wait.timer)
        self.assertEqual(gate._join("你好。", "世界"), "你好。世界")
        self.assertEqual(gate._join("Hello", "world"), "Hello world")

    async def test_escape_timeout_shutdown(self):
        await self.output.output("取消")
        self.keys(0x100, SimpleNamespace(vkCode=0x1B))
        await asyncio.sleep(.01)
        self.assertFalse(self.wait.pending)
        Config.wait_for_input_timeout = .045
        await self.output.output("过期")
        await asyncio.sleep(.09)
        self.assertFalse(self.wait.pending)
        await self.output.output("结束")
        self.wait.close()
        self.focus = self.target
        self.click()
        await asyncio.sleep(.04)
        self.assertFalse(self.sent)

    async def test_focus_changes_during_check(self):
        await self.output.output("保留")
        self.focus = self.target
        self.probe = lambda pt=None: self.target if pt else (1, 2, (8, 9))
        self.click()
        await asyncio.sleep(.06)
        self.assertFalse(self.sent)
        self.assertEqual(self.wait.pending, "保留")
        self.probe = lambda pt=None: self.focus
        self.click()
        await asyncio.sleep(.06)
        self.assertEqual(self.sent, [("保留", False)])

    async def test_paste_rechecks_focus_and_restores(self):
        clip = [b"previous"]
        events = []
        def copy(text):
            clip.append(text.encode())
        with patch.object(clipboard.pyclip, "paste", lambda: clip[-1]), \
                patch.object(clipboard.pyclip, "copy", copy), \
                patch.object(clipboard, "_send_key_event", lambda *args, **kw: events.append(args)):
            await self.output.output("消息")
            self.assertEqual(len(clip), 1)
            self.focus, self.app = self.target, "weixin.exe"
            def lose_focus(text):
                copy(text)
                self.focus = None
            with patch.object(clipboard.pyclip, "copy", lose_focus):
                self.click()
                await asyncio.sleep(.3)
            self.assertEqual(clip[-1], b"previous")
            self.assertFalse(events)
            self.assertEqual(self.wait.pending, "消息")
            self.focus = self.target
            self.click()
            await asyncio.sleep(.35)
            self.assertEqual(len(events), 4)
            self.assertEqual(clip[-1], b"previous")
            self.assertFalse(self.wait.pending)

    async def llm(self, callback):
        handler = SimpleNamespace(app=SimpleNamespace(output=self.output), process=callback,
                                  monitor=SimpleNamespace(reset=lambda: None, should_stop=lambda: False))
        return await handle_typing_mode(handler, "原文", False,
                                        role_config=SimpleNamespace(name="测试"), content="原文")

    async def test_polish_parallel_click_and_cancel(self):
        def process(*args):
            self.assertIsNone(args[-1])
            self.focus = self.target
            self.click()
            time.sleep(.07)
            return "润色结果", 5, .07
        await self.llm(process)
        self.assertEqual(self.sent, [("润色结果", False)])
        self.focus = None
        def cancelled(*args):
            self.loop.call_soon_threadsafe(self.wait.cancel)
            time.sleep(.04)
            return "不应出现", 4, .04
        await self.llm(cancelled)
        self.assertFalse(self.wait.pending)
        self.assertEqual(len(self.sent), 1)

    async def test_stream_and_focus_loss(self):
        self.focus = self.target
        def process(*args):
            emit = args[-1]
            emit("首段")
            self.focus = None
            emit("后段")
            return "首段后段", 4, .02
        await self.llm(process)
        self.assertEqual(self.sent, [("首段", False)])
        self.assertEqual(self.wait.pending, "后段")
        self.focus = self.target
        self.click()
        await asyncio.sleep(.05)
        self.assertEqual(self.sent, [("首段", False), ("后段", False)])

    async def test_invalid_probe_and_cancel_race(self):
        def fail(pt):
            raise OSError("unavailable")
        self.probe = fail
        await self.output.output("不确定")
        self.assertEqual(self.wait.pending, "不确定")
        self.focus = self.target
        self.probe = lambda pt: (time.sleep(.04), self.target)[1]
        self.click()
        await asyncio.sleep(.01)
        self.wait.cancel()
        await asyncio.sleep(.08)
        self.assertFalse(self.sent)


if __name__ == "__main__":
    unittest.main()
