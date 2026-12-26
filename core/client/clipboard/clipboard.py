# coding: utf-8
"""
剪贴板工具模块

提供统一的剪贴板操作接口，包括：
1. 安全读取剪贴板（支持多种编码）
2. 安全写入剪贴板
3. 剪贴板保存/恢复上下文管理器
4. 粘贴文本（模拟 Ctrl+V）
"""
import asyncio
import ctypes
from ctypes import wintypes
import platform
from contextlib import contextmanager
import pyclip
from pynput import keyboard
from . import logger


# Win32 SendInput 常量与结构体（仅 Windows 使用，保证 64 位下 sizeof(_INPUT) == 40）
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_LCONTROL = 0xA2
VK_V = 0x56

if platform.system() == 'Windows':
    _ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", _MOUSEINPUT),
            ("ki", _KEYBDINPUT),
            ("hi", _HARDWAREINPUT),
        ]

    class _INPUT(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.DWORD),
            ("union", _INPUT_UNION),
        ]

    _user32 = ctypes.WinDLL('user32', use_last_error=True)
    _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
    _user32.SendInput.restype = wintypes.UINT
    _user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
    _user32.MapVirtualKeyW.restype = wintypes.UINT


def _build_key_input(vk: int, key_up: bool = False) -> "_INPUT":
    """构造标准 Win32 键盘 INPUT 事件（含硬件扫描码，不含 KEYEVENTF_UNICODE）"""
    scan = int(_user32.MapVirtualKeyW(vk, 0))
    flags = KEYEVENTF_KEYUP if key_up else 0
    return _INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=vk,
                wScan=scan,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def _send_key_event(vk: int, key_up: bool = False) -> None:
    """发送单个 Win32 键盘事件"""
    inp = _build_key_input(vk, key_up=key_up)
    sent = _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
    if sent != 1:
        err = ctypes.get_last_error()
        logger.warning(f"SendInput 发送按键失败 (vk=0x{vk:02X}, key_up={key_up}, err={err})")


async def send_paste_shortcut(check=None):
    """发送系统粘贴快捷键（Windows 使用原生 SendInput VK_LCONTROL + VK_V）"""
    if platform.system() == 'Windows':
        _send_key_event(VK_LCONTROL, key_up=False)
        try:
            await asyncio.sleep(0.015)
            if check is not None and not await check():
                return False
            _send_key_event(VK_V, key_up=False)
            await asyncio.sleep(0.015)
            _send_key_event(VK_V, key_up=True)
            await asyncio.sleep(0.015)
        finally:
            _send_key_event(VK_LCONTROL, key_up=True)
        return True

    controller = keyboard.Controller()
    if platform.system() == 'Darwin':
        with controller.pressed(keyboard.Key.cmd):
            controller.tap('v')
    else:
        with controller.pressed(keyboard.Key.ctrl):
            controller.tap('v')


# 支持的编码列表
CLIPBOARD_ENCODINGS = ['utf-8', 'gbk', 'utf-16', 'latin1']


def safe_paste() -> str:
    """
    安全地从剪贴板读取并解码文本

    尝试多种编码方式，确保能够正确读取

    Returns:
        解码后的文本字符串，失败返回空字符串
    """
    try:
        clipboard_data = pyclip.paste()

        # 尝试多种编码方式
        for encoding in CLIPBOARD_ENCODINGS:
            try:
                return clipboard_data.decode(encoding)
            except (UnicodeDecodeError, AttributeError):
                continue

        # 如果所有编码都失败，返回空字符串
        logger.debug(f"剪贴板解码失败，尝试了编码: {CLIPBOARD_ENCODINGS}")
        return ""

    except Exception as e:
        logger.warning(f"剪贴板读取失败: {e}")
        return ""


def safe_copy(content: str) -> bool:
    """
    安全地复制内容到剪贴板

    Args:
        content: 要复制的内容

    Returns:
        是否成功
    """
    if not content:
        return False

    try:
        pyclip.copy(content)
        logger.debug(f"剪贴板写入成功，长度: {len(content)}")
        return True
    except Exception as e:
        logger.warning(f"剪贴板写入失败: {e}")
        return False


def copy_to_clipboard(content: str):
    """
    复制内容到剪贴板（兼容旧 API）

    Args:
        content: 要复制的内容
    """
    safe_copy(content)


@contextmanager
def save_and_restore_clipboard():
    """
    剪贴板保存/恢复上下文管理器

    用法:
        with save_and_restore_clipboard():
            # 在这里操作剪贴板
            pyclip.copy("临时内容")
        # 退出后剪贴板恢复原内容
    """
    original = safe_paste()
    try:
        yield
    finally:
        if original:
            pyclip.copy(original)
            logger.debug("剪贴板已恢复")


async def _copy_with_retry(content: str, retries: int = 3, delay: float = 0.02) -> bool:
    """带短延迟重试的剪贴板写入（防止 Windows 剪贴板瞬时占用导致粘贴失败）"""
    for attempt in range(retries):
        try:
            pyclip.copy(content)
            return True
        except Exception as e:
            if attempt + 1 < retries:
                await asyncio.sleep(delay)
            else:
                logger.warning(f"剪贴板写入失败（已重试 {retries} 次）: {e}")
    return False


async def paste_text(text: str, restore_clipboard: bool = True, check=None):
    """
    通过模拟 Ctrl+V 粘贴文本

    Args:
        text: 要粘贴的文本
        restore_clipboard: 粘贴后是否恢复原剪贴板内容
    """
    # 保存剪切板
    originally_empty = (restore_clipboard and platform.system() == "Windows"
                        and _user32.CountClipboardFormats() == 0)
    original = ''
    if restore_clipboard:
        try:
            original = safe_paste()
        except Exception:
            pass

    # 复制要粘贴的文本并留出系统剪贴板同步时间
    copied = await _copy_with_retry(text)
    if not copied:
        logger.warning("放弃发送 Ctrl+V：未能将目标文本写入剪贴板")
        return False
    logger.debug(f"已复制文本到剪贴板，长度: {len(text)}")

    try:
        await asyncio.sleep(0.02)
        if check is not None and not await check():
            return False
        if await send_paste_shortcut(check) is False:
            return False
        logger.debug("已发送粘贴命令 (Ctrl+V)")
        return True
    finally:
        # 还原剪贴板（给目标应用异步读取剪贴板留出足够窗口）
        if restore_clipboard and (original or originally_empty):
            await asyncio.sleep(0.15)
            if safe_paste() == text:
                if original:
                    await _copy_with_retry(original)
                elif originally_empty:
                    pyclip.clear()
