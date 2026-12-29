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
from core.client.output import windows_focus as wf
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

    async def test_same_target_and_fresh_immediate_skip_redundant_probe(self):
        self.assertTrue(gate._same_target((1, 2, (3, 4)), (1, 2, (3, 4))))
        self.assertFalse(gate._same_target((1, 2, (3, 4)), (1, 3, (3, 4))))
        self.assertFalse(gate._same_target((1, 2, (3, 4)), (2, 2, (3, 4))))
        self.assertTrue(gate._same_target((1, 2, (3, 4)), (1, 2, "chrome_widgetwin_1")))
        self.assertTrue(gate._same_target((1, 2, "chrome_widgetwin_1"), (1, 2, (3, 4))))
        self.assertFalse(gate._same_target((1, 2, (3, 4)), (1, 2, (8, 9))))

        calls = []
        self.focus = self.target
        self.probe = lambda pt=None: (calls.append(pt), self.focus)[1]
        await self.output.output("即刻")
        await asyncio.sleep(.03)
        self.assertEqual(self.sent, [("即刻", False)])
        # begin() 探测一次，即刻输出跳过紧随其后的重复探测（仅后续 auto-enter 复核）
        self.assertGreaterEqual(len(calls), 1)
        self.assertEqual(calls[0], None)

        # 即刻输出但目标已失焦/回退为字符串时，在 _flush() 里仍放行而非误扣
        calls.clear()
        self.sent.clear()
        self.wait.pending = "回退放行"
        self.wait.target = (1, 2, (3, 4))
        self.wait.target_at = time.monotonic() - 1.0  # 强制走 _flush() check()
        self.wait.deferred = True
        self.wait.epoch += 1
        self.probe = lambda pt=None: (calls.append(pt), (1, 2, "chrome_widgetwin_1"))[1]
        await self.wait._flush(self.wait.epoch)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.sent, [("回退放行", False)])

    async def test_defer_info_logs_privacy_safe(self):
        secret = "绝密语音内容不要写进日志"
        with self.assertLogs(gate.logger.name, level="INFO") as cm:
            with patch.object(gate, "last_reject_reason", lambda: "uia_value_readonly:Document(50030)"):
                await self.output.output(secret)
            await self.output.output("第二句")
            self.keys(0x100, SimpleNamespace(vkCode=0x1B))
            await asyncio.sleep(.01)
            Config.wait_for_input_timeout = .04
            await self.output.output("第三句")
            await asyncio.sleep(.08)
        joined = "\n".join(cm.output)
        self.assertNotIn(secret, joined)
        self.assertNotIn("第二句", joined)
        self.assertNotIn("第三句", joined)
        self.assertIn("uia_value_readonly:Document(50030)", joined)
        self.assertIn("已有待输入内容", joined)
        self.assertIn("已取消等待输入 (esc)", joined)
        self.assertIn("已取消等待输入 (timeout)", joined)


class FocusPolicyTests(unittest.TestCase):
    def test_aria_readonly(self):
        self.assertTrue(wf._aria_readonly("readonly=true;expanded=false"))
        self.assertTrue(wf._aria_readonly("expanded=false; ReadOnly = True "))
        self.assertFalse(wf._aria_readonly("expanded=false;multiline=true"))
        self.assertFalse(wf._aria_readonly("readonly=false"))
        self.assertFalse(wf._aria_readonly("notreadonly=true"))
        self.assertFalse(wf._aria_readonly(None))
        self.assertFalse(wf._aria_readonly(""))

    def test_evaluate_uia_element(self):
        # Antigravity-style combobox chat input
        self.assertTrue(wf._evaluate_uia_element(
            50003, True, True, False, False,
            "expanded=false;haspopup=listbox;multiline=true", None
        ))
        # Readonly select combobox
        self.assertFalse(wf._evaluate_uia_element(
            50003, True, True, False, True, "expanded=false", None
        ))
        # Readonly document (Antigravity Document)
        self.assertFalse(wf._evaluate_uia_element(
            50030, True, True, False, True, "readonly=true", None
        ))
        # Group with unknown Value.IsReadOnly and aria readonly=true
        self.assertFalse(wf._evaluate_uia_element(
            50026, True, True, False, None, "readonly=true;expanded=false", None
        ))
        # Non-input control types (including Calendar, Text, SemanticZoom, AppBar)
        for ct in (50000, 50001, 50005, 50007, 50019, 50020, 50039, 50040):
            self.assertFalse(wf._evaluate_uia_element(
                ct, True, True, False, None, None, None
            ))
        # Password / disabled / unfocused
        self.assertFalse(wf._evaluate_uia_element(
            50004, True, True, True, False, None, False
        ))
        self.assertFalse(wf._evaluate_uia_element(
            50004, True, False, False, False, None, False
        ))
        self.assertFalse(wf._evaluate_uia_element(
            50004, False, True, False, False, None, False
        ))
        # Fail-open for custom/pane/document/edit with unknown readonly flags
        for ct in (50004, 50025, 50030, 50033):
            self.assertTrue(wf._evaluate_uia_element(
                ct, True, True, False, None, None, None
            ))
        # Explicit TextPattern readonly=True denies
        self.assertFalse(wf._evaluate_uia_element(
            50030, True, True, False, None, None, True
        ))

    def test_detect_shell_win32_nonclient_and_uia_fallback(self):
        classes = {10: "chrome_widgetwin_1", 20: "chrome_widgetwin_1"}
        nchittest_calls = []

        def fake_send(hwnd, msg, wparam, lparam, flags, timeout, result_ptr):
            nchittest_calls.append((hwnd, msg, lparam))
            if msg == 0x0084:
                result_ptr._obj.value = 1  # HTCLIENT
                return 1
            result_ptr._obj.value = 0
            return 1

        with patch.object(wf, "_windows", lambda: (10, 20)), \
                patch.object(wf.user, "IsWindowEnabled", lambda h: 1), \
                patch.object(wf.user, "IsWindowVisible", lambda h: 1), \
                patch.object(wf, "_class_name", lambda h: classes[h]), \
                patch.object(wf.user, "WindowFromPhysicalPoint", lambda pt: 20), \
                patch.object(wf.user, "GetAncestor", lambda h, f: 10), \
                patch.object(wf.user, "SendMessageTimeoutW", fake_send):
            # Desktop and Taskbar rejected
            for shell_cls in ("progman", "workerw", "shell_traywnd"):
                classes[10], classes[20] = shell_cls, shell_cls
                with patch.object(wf, "_uia", lambda: (1, 2)):
                    self.assertIsNone(wf._detect(None))

            # Non-input Win32 controls rejected
            classes[10], classes[20] = "cabinetwclass", "syslistview32"
            self.assertIsNone(wf._detect(None))
            classes[20] = "button"
            self.assertIsNone(wf._detect(None))

            # Normal window: client click allowed, UIA None fails open
            classes[10], classes[20] = "chrome_widgetwin_1", "chrome_widgetwin_1"
            with patch.object(wf, "_uia", lambda: None):
                self.assertEqual(wf._detect((100, 200)), (10, 20, "chrome_widgetwin_1"))

            # Normal window: UIA _DENY returns None
            with patch.object(wf, "_uia", lambda: wf._DENY):
                self.assertIsNone(wf._detect((100, 200)))

            # Negative multi-monitor coordinate packing
            nchittest_calls.clear()
            with patch.object(wf, "_uia", lambda: (7, 8)):
                self.assertEqual(wf._detect((-50, -10)), (10, 20, (7, 8)))
            self.assertEqual(nchittest_calls[0][2], ((-10 & 0xFFFF) << 16) | (-50 & 0xFFFF))

            # Non-client click (HTCAPTION=2) rejected
            def fake_caption(hwnd, msg, wparam, lparam, flags, timeout, result_ptr):
                result_ptr._obj.value = 2
                return 1

            with patch.object(wf.user, "SendMessageTimeoutW", fake_caption), \
                    patch.object(wf, "_uia", lambda: (7, 8)):
                self.assertIsNone(wf._detect((100, 10)))

            # WM_NCHITTEST timeout (returns 0) fails open
            def fake_timeout(hwnd, msg, wparam, lparam, flags, timeout, result_ptr):
                return 0

            with patch.object(wf.user, "SendMessageTimeoutW", fake_timeout), \
                    patch.object(wf, "_uia", lambda: (7, 8)):
                self.assertEqual(wf._detect((100, 200)), (10, 20, (7, 8)))


    def test_init_com_handles_changed_mode_and_failure(self):
        from contextlib import ExitStack
        uninit_calls = []
        with patch.object(wf.ole, "CoUninitialize", lambda: uninit_calls.append(1)):
            for hr in (0, 1):  # S_OK, S_FALSE
                uninit_calls.clear()
                with patch.object(wf._ole_raw, "CoInitializeEx", lambda a, b, hr=hr: hr):
                    with ExitStack() as stack:
                        self.assertTrue(wf._init_com(stack))
                self.assertEqual(len(uninit_calls), 1)

            # RPC_E_CHANGED_MODE (0x80010106): reuse existing apartment, do not uninitialize
            uninit_calls.clear()
            with patch.object(wf._ole_raw, "CoInitializeEx", lambda a, b: -2147417850):
                with ExitStack() as stack:
                    self.assertTrue(wf._init_com(stack))
            self.assertEqual(len(uninit_calls), 0)

            # E_FAIL: fail initialization, do not uninitialize
            uninit_calls.clear()
            with patch.object(wf._ole_raw, "CoInitializeEx", lambda a, b: -2147467259):
                with ExitStack() as stack:
                    self.assertFalse(wf._init_com(stack))
            self.assertEqual(len(uninit_calls), 0)

    def test_is_non_client_click_httransparent_fallback(self):
        import ctypes as C
        transparent = C.c_size_t(-1).value
        calls = []

        def make_sender(responses):
            def fake_send(hwnd, msg, wparam, lparam, flags, timeout, result_ptr):
                calls.append(hwnd)
                ok, val = responses[hwnd]
                if ok:
                    result_ptr._obj.value = val
                return ok
            return fake_send

        # WeChat 4.0 case: child returns HTTRANSPARENT (-1), parent returns HTCLIENT (1)
        calls.clear()
        with patch.object(wf.user, "SendMessageTimeoutW", make_sender({20: (1, transparent), 10: (1, 1)})):
            self.assertFalse(wf._is_non_client_click(20, 10, (100, 200)))
        self.assertEqual(calls, [20, 10])

        # Child returns HTTRANSPARENT (-1), parent returns HTCAPTION (2)
        calls.clear()
        with patch.object(wf.user, "SendMessageTimeoutW", make_sender({20: (1, transparent), 10: (1, 2)})):
            self.assertTrue(wf._is_non_client_click(20, 10, (100, 200)))
        self.assertEqual(calls, [20, 10])

        # Child returns HTTRANSPARENT (-1), parent times out (0) -> fail-open
        calls.clear()
        with patch.object(wf.user, "SendMessageTimeoutW", make_sender({20: (1, transparent), 10: (0, 0)})):
            self.assertFalse(wf._is_non_client_click(20, 10, (100, 200)))
        self.assertEqual(calls, [20, 10])

    def test_reject_reasons(self):
        self.assertEqual(
            wf._uia_reject_reason(50000, True, True, False, None, None, None),
            "uia_non_input:Button(50000)",
        )
        self.assertEqual(
            wf._uia_reject_reason(50030, True, True, False, True, None, None),
            "uia_value_readonly:Document(50030)",
        )
        self.assertEqual(
            wf._uia_reject_reason(50026, True, True, False, None, "readonly=true", None),
            "uia_aria_readonly:Group(50026)",
        )
        self.assertEqual(
            wf._uia_reject_reason(50030, True, True, False, None, None, True),
            "uia_text_readonly:Document(50030)",
        )
        self.assertEqual(
            wf._uia_reject_reason(50004, True, True, True, False, None, False),
            "uia_password",
        )
        self.assertEqual(
            wf._uia_reject_reason(50004, True, False, False, False, None, False),
            "uia_disabled",
        )
        self.assertEqual(
            wf._uia_reject_reason(50004, False, True, False, False, None, False),
            "uia_no_focus",
        )
        self.assertIsNone(
            wf._uia_reject_reason(50003, True, True, False, False, "multiline=true", None)
        )

        classes = {10: "progman", 20: "progman"}
        with patch.object(wf, "_windows", lambda: (10, 20)), \
                patch.object(wf.user, "IsWindowEnabled", lambda h: 1), \
                patch.object(wf.user, "IsWindowVisible", lambda h: 1), \
                patch.object(wf, "_class_name", lambda h: classes[h]), \
                patch.object(wf.user, "WindowFromPhysicalPoint", lambda pt: 20), \
                patch.object(wf.user, "GetAncestor", lambda h, f: 10):
            self.assertIsNone(wf._detect(None))
            self.assertEqual(wf.last_reject_reason(), "shell_window:progman")

            classes[10], classes[20] = "cabinetwclass", "syslistview32"
            self.assertIsNone(wf._detect(None))
            self.assertEqual(wf.last_reject_reason(), "win32_non_input:syslistview32")

            classes[10], classes[20] = "chrome_widgetwin_1", "chrome_widgetwin_1"
            with patch.object(wf, "_is_non_client_click", lambda h, a, p: True):
                self.assertIsNone(wf._detect((100, 10)))
                self.assertEqual(wf.last_reject_reason(), "non_client_click")


if __name__ == "__main__":
    unittest.main()
