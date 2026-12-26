"""Windows 焦点探测。只读控件元数据，不读取输入框内容。"""
import ctypes as C
from ctypes import wintypes as W
from contextlib import ExitStack
from uuid import UUID

user = C.WinDLL("user32")
ole = C.OleDLL("ole32")
ole.CoUninitialize.restype = None
automation = C.WinDLL("oleaut32")
ptr = C.c_void_p
integer = C.c_int
user.GetForegroundWindow.restype = W.HWND
user.GetAncestor.argtypes = (W.HWND, W.UINT)
user.GetAncestor.restype = W.HWND
user.WindowFromPhysicalPoint.argtypes = (W.POINT,)
user.WindowFromPhysicalPoint.restype = W.HWND
user.GetWindowLongW.argtypes = (W.HWND, integer)
user.GetClassNameW.argtypes = (W.HWND, W.LPWSTR, integer)
user.IsWindowEnabled.argtypes = (W.HWND,)
user.IsWindowVisible.argtypes = (W.HWND,)
user.SendMessageTimeoutW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM,
                                    W.UINT, W.UINT, C.POINTER(C.c_size_t))


class _GuiInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("flags", W.DWORD),
                ("active", W.HWND), ("focus", W.HWND), ("capture", W.HWND),
                ("menu", W.HWND), ("move", W.HWND), ("caret", W.HWND),
                ("rect", W.RECT)]


def _windows():
    info = _GuiInfo()
    info.size = C.sizeof(info)
    if (user.GetGUIThreadInfo(0, C.byref(info)) and info.focus and not info.menu
            and info.active and info.active == user.GetForegroundWindow()):
        return info.active, info.focus
    return None


def still_focused(target):
    return bool(target and _windows() == target[:2])


# IUIAutomation2 (Windows 8+). 使用系统 COM 接口，无需给冻结客户端安装 comtypes。
_CLSID = UUID("E22AD333-B25F-460C-83D0-0581107395C9").bytes_le
_IID = UUID("34723AFF-0C9D-49D0-9896-7AB52DF8CD8A").bytes_le
_TEXT = UUID("32EBA289-3583-42C9-9C59-3B6D9A1E9B6A").bytes_le


def _call(obj, slot, *args):
    # slot 从 IUnknown::QueryInterface = 0 开始，接口顺序见 UIAutomationClient.h。
    table = C.cast(obj, C.POINTER(C.POINTER(ptr))).contents
    method = C.WINFUNCTYPE(C.HRESULT, ptr, *(type(arg) for arg in args))(table[slot])
    method(obj, *args)


def _interface(stack, obj, slot, *args):
    out = ptr()
    _call(obj, slot, *args, C.pointer(out))
    if out:
        stack.callback(_call, out, 2)  # IUnknown::Release
    return out


def _read(obj, slot, kind=integer):
    result = kind()
    _call(obj, slot, C.pointer(result))
    return result.value if kind is integer else result


def _runtime_id(element):
    array = _read(element, 4, ptr)  # GetRuntimeId, SAFEARRAY(int)
    if not array:
        return None
    try:
        lower, upper = C.c_long(), C.c_long()
        if (automation.SafeArrayGetLBound(array, 1, C.byref(lower)) or
                automation.SafeArrayGetUBound(array, 1, C.byref(upper))):
            return None
        result = []
        for i in range(lower.value, upper.value + 1):
            num = integer()
            if automation.SafeArrayGetElement(array, C.byref(C.c_long(i)), C.byref(num)):
                return None
            result.append(num.value)
        return tuple(result) or None
    finally:
        automation.SafeArrayDestroy(array)


def _writable(stack, element):
    # ValuePattern.IsReadOnly 优先。富文本控件可能只提供 TextPattern。
    variant = (C.c_uint16 * 12)()
    try:
        # GetCachedPropertyValueEx(..., ignoreDefaultValue=True)。缺失属性不能当成可写。
        _call(element, 13, integer(30046), integer(1), C.pointer(variant))
        if variant[0] == 11:
            return variant[4] == 0
    finally:
        automation.VariantClear(C.byref(variant))
    text = _interface(stack, element, 14, integer(10014), C.c_char_p(_TEXT))
    if not text:
        return False
    document = _interface(stack, text, 7)  # DocumentRange
    if not document:
        return False
    variant = (C.c_uint16 * 12)()
    try:
        _call(document, 9, integer(40015), C.pointer(variant))  # IsReadOnlyAttribute
        return variant[0] == 11 and variant[4] == 0  # VT_BOOL == VARIANT_FALSE
    finally:
        automation.VariantClear(C.byref(variant))


def _uia(point):
    with ExitStack() as stack:
        ole.CoInitializeEx(None, 0)  # 工作线程 MTA
        stack.callback(ole.CoUninitialize)
        client = ptr()
        ole.CoCreateInstance(_CLSID, None, 1, _IID, C.byref(client))
        stack.callback(_call, client, 2)
        _call(client, 61, integer(300))  # ConnectionTimeout
        _call(client, 63, integer(300))  # TransactionTimeout
        # 一次跨进程查询带回所需属性。只缓存本次检测，写入前重新取快照。
        request = _interface(stack, client, 20)  # CreateCacheRequest
        if not request:
            return None
        for prop in (30003, 30008, 30010, 30019, 30022, 30001, 30046):
            _call(request, 3, integer(prop))
        element = _interface(stack, client, 12, request)  # GetFocusedElementBuildCache
        if not element or _read(element, 53) not in (50004, 50030):  # Edit, Document
            return None
        if (not _read(element, 58) or not _read(element, 60)
                or _read(element, 67) or _read(element, 70)):
            return None  # 无焦点、禁用、密码、不可见
        if point is not None:
            rect = _read(element, 75, W.RECT)
            x, y = point
            if not (rect.left <= x < rect.right and rect.top <= y < rect.bottom):
                return None
        return _runtime_id(element) if _writable(stack, element) else None


_set_dpi = getattr(user, "SetThreadDpiAwarenessContext", None)
if _set_dpi:
    _set_dpi.argtypes = (ptr,)
    _set_dpi.restype = ptr


def detect_target(point=None):
    """鼠标钩子提供物理坐标，命中测试必须使用同一坐标系。只切换当前工作线程。"""
    previous = _set_dpi(-4) if _set_dpi and point is not None else None
    try:
        return _detect(point)
    finally:
        if previous:
            _set_dpi(previous)


def _detect(point):
    """返回 (前台窗口, 焦点 HWND, 控件标识)。无法确认时保持等待。"""
    windows = _windows()
    if not windows:
        return None
    active, focus = windows
    if not user.IsWindowEnabled(focus) or not user.IsWindowVisible(focus):
        return None
    if point is not None:
        hit = user.WindowFromPhysicalPoint(W.POINT(*point))
        if not hit or user.GetAncestor(hit, 2) != active:
            return None
    name = C.create_unicode_buffer(128)
    user.GetClassNameW(focus, name, len(name))
    cls = name.value.lower()
    if cls == "edit" or cls.startswith("richedit"):
        if point is not None and hit != focus:
            return None
        if user.GetWindowLongW(focus, -16) & (0x800 | 0x20):  # ES_READONLY | ES_PASSWORD
            return None
        mask = C.c_size_t()
        if not user.SendMessageTimeoutW(focus, 0xD2, 0, 0, 2, 40, C.byref(mask)) or mask.value:
            return None  # EM_GETPASSWORDCHAR
        identity = cls
    else:
        identity = _uia(point)
    return (*windows, identity) if identity and windows == _windows() else None
