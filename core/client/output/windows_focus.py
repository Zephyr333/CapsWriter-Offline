"""Windows 焦点探测。只读控件元数据，不读取输入框内容。"""
import ctypes as C
import threading
from ctypes import wintypes as W
from contextlib import ExitStack
from uuid import UUID

user = C.WinDLL("user32")
ole = C.OleDLL("ole32")
ole.CoUninitialize.restype = None
_ole_raw = C.WinDLL("ole32")
automation = C.WinDLL("oleaut32")
ptr = C.c_void_p
integer = C.c_int
_ole_raw.CoInitializeEx.argtypes = (ptr, W.DWORD)
_ole_raw.CoInitializeEx.restype = C.c_long
_RPC_E_CHANGED_MODE = 0x80010106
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

_DENY = object()

_SHELL_CLASSES = {
    "progman",
    "workerw",
    "shell_traywnd",
    "shell_secondarytraywnd",
    "notifyiconoverflowwindow",
    "toplevelwindowforoverflowxamlisland",
}

_NON_INPUT_WIN32_CLASSES = {
    "#32768",
    "button",
    "static",
    "syslistview32",
    "systreeview32",
    "systabcontrol32",
    "toolbarwindow32",
    "scrollbar",
    "msctls_trackbar32",
    "sysheader32",
    "syslink",
}

_NON_INPUT_CONTROL_TYPES = {
    50000, 50001, 50002, 50005, 50006, 50007, 50008, 50009, 50010,
    50011, 50012, 50013, 50014, 50015, 50017, 50018, 50019, 50020,
    50021, 50022, 50023, 50024, 50027, 50031, 50034, 50035,
    50037, 50038, 50039, 50040,
}

_CONTROL_TYPE_NAMES = {
    50000: "Button",
    50001: "Calendar",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50006: "Image",
    50007: "ListItem",
    50008: "List",
    50009: "Menu",
    50010: "MenuBar",
    50011: "MenuItem",
    50012: "ProgressBar",
    50013: "RadioButton",
    50014: "ScrollBar",
    50015: "Slider",
    50016: "Spinner",
    50017: "StatusBar",
    50018: "Tab",
    50019: "TabItem",
    50020: "Text",
    50021: "ToolBar",
    50022: "ToolTip",
    50023: "Tree",
    50024: "TreeItem",
    50025: "Custom",
    50026: "Group",
    50027: "Thumb",
    50028: "DataGrid",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
    50034: "Header",
    50035: "HeaderItem",
    50036: "Table",
    50037: "TitleBar",
    50038: "Separator",
    50039: "SemanticZoom",
    50040: "AppBar",
}

_last_reason = threading.local()


def _set_reason(reason):
    _last_reason.value = reason


def last_reject_reason():
    return getattr(_last_reason, "value", "")


def _ct_label(control_type):
    name = _CONTROL_TYPE_NAMES.get(control_type)
    return f"{name}({control_type})" if name else str(control_type)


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


def _class_name(hwnd):
    name = C.create_unicode_buffer(128)
    user.GetClassNameW(hwnd, name, len(name))
    return name.value.lower()


def _pack_lparam(point):
    x, y = point
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _is_non_client_click(hit, active, point):
    lparam = _pack_lparam(point)
    hit_code = C.c_size_t()
    if not user.SendMessageTimeoutW(hit, 0x0084, 0, lparam, 2, 40, C.byref(hit_code)):
        return False
    code = C.c_ssize_t(hit_code.value).value
    if code == -1 and active and hit != active:  # HTTRANSPARENT，回退到顶层窗口判定
        if not user.SendMessageTimeoutW(active, 0x0084, 0, lparam, 2, 40, C.byref(hit_code)):
            return False
        code = C.c_ssize_t(hit_code.value).value
    return code != 1  # HTCLIENT


def _init_com(stack):
    hr = _ole_raw.CoInitializeEx(None, 0)  # 工作线程 MTA
    if hr >= 0:
        stack.callback(ole.CoUninitialize)
        return True
    if (hr & 0xFFFFFFFF) == _RPC_E_CHANGED_MODE:
        return True
    return False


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


def _read_cached_bool(element, prop_id):
    variant = (C.c_uint16 * 12)()
    try:
        # GetCachedPropertyValueEx(..., ignoreDefaultValue=True)。
        _call(element, 13, integer(prop_id), integer(1), C.pointer(variant))
        if variant[0] == 11:  # VT_BOOL
            return variant[4] != 0
        return None
    finally:
        automation.VariantClear(C.byref(variant))


def _read_cached_bstr(element, prop_id):
    variant = (C.c_uint16 * 12)()
    try:
        _call(element, 13, integer(prop_id), integer(1), C.pointer(variant))
        if variant[0] == 8:  # VT_BSTR
            return C.cast(C.byref(variant, 8), C.POINTER(C.c_wchar_p)).contents.value
        return None
    finally:
        automation.VariantClear(C.byref(variant))


def _aria_readonly(aria_properties):
    if not aria_properties:
        return False
    for entry in aria_properties.split(";"):
        key, sep, value = entry.partition("=")
        if sep and key.strip().lower() == "readonly" and value.strip().lower() == "true":
            return True
    return False


def _read_text_readonly(stack, element):
    try:
        text = _interface(stack, element, 16, integer(10014), C.c_char_p(_TEXT))  # GetCurrentPatternAs
        if not text:
            return None
        document = _interface(stack, text, 7)  # DocumentRange
        if not document:
            return None
        variant = (C.c_uint16 * 12)()
        try:
            _call(document, 9, integer(40015), C.pointer(variant))  # IsReadOnlyAttribute
            if variant[0] == 11:  # VT_BOOL
                return variant[4] != 0
            return None
        finally:
            automation.VariantClear(C.byref(variant))
    except OSError:
        return None


def _uia_reject_reason(control_type, has_focus, is_enabled, is_password,
                       value_readonly, aria_properties, text_readonly):
    """基于黑名单返回拒绝原因字符串；允许输入时返回 None。"""
    if not has_focus:
        return "uia_no_focus"
    if not is_enabled:
        return "uia_disabled"
    if is_password:
        return "uia_password"
    if control_type in _NON_INPUT_CONTROL_TYPES:
        return f"uia_non_input:{_ct_label(control_type)}"
    if value_readonly is not None:
        return f"uia_value_readonly:{_ct_label(control_type)}" if bool(value_readonly) else None
    if _aria_readonly(aria_properties):
        return f"uia_aria_readonly:{_ct_label(control_type)}"
    if text_readonly is True:
        return f"uia_text_readonly:{_ct_label(control_type)}"
    return None


def _evaluate_uia_element(control_type, has_focus, is_enabled, is_password,
                          value_readonly, aria_properties, text_readonly):
    """基于黑名单评估 UIA 元素是否允许输入。返回 False 表示明确拒绝，True 表示放行。"""
    return _uia_reject_reason(control_type, has_focus, is_enabled, is_password,
                              value_readonly, aria_properties, text_readonly) is None


def _uia():
    """探测 UIA 焦点元素：返回 _DENY(明确不可输入)、控件标识(允许)或 None(无法确认)。"""
    try:
        with ExitStack() as stack:
            if not _init_com(stack):
                return None
            client = ptr()
            ole.CoCreateInstance(_CLSID, None, 1, _IID, C.byref(client))
            stack.callback(_call, client, 2)
            _call(client, 61, integer(300))  # ConnectionTimeout
            _call(client, 63, integer(300))  # TransactionTimeout
            # 一次跨进程查询带回所需属性。只缓存本次检测，写入前重新取快照。
            request = _interface(stack, client, 20)  # CreateCacheRequest
            if not request:
                return None
            for prop in (30003, 30008, 30010, 30019, 30046, 30102):
                _call(request, 3, integer(prop))
            element = _interface(stack, client, 12, request)  # GetFocusedElementBuildCache
            if not element:
                return None
            control_type = _read(element, 53)
            has_focus = bool(_read(element, 58))
            is_enabled = bool(_read(element, 60))
            is_password = bool(_read(element, 67))
            value_readonly = _read_cached_bool(element, 30046)
            aria_properties = _read_cached_bstr(element, 30102)
            text_readonly = None
            if (has_focus and is_enabled and not is_password
                    and control_type not in _NON_INPUT_CONTROL_TYPES
                    and value_readonly is None and not _aria_readonly(aria_properties)):
                text_readonly = _read_text_readonly(stack, element)
            reason = _uia_reject_reason(control_type, has_focus, is_enabled, is_password,
                                        value_readonly, aria_properties, text_readonly)
            if reason is not None:
                _set_reason(reason)
                return _DENY
            return _runtime_id(element) or f"uia:{control_type}"
    except OSError:
        return None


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
    """返回 (前台窗口, 焦点 HWND, 控件标识)。明确不可输入时返回 None，无法确认时放行。"""
    _set_reason("")
    windows = _windows()
    if not windows:
        _set_reason("no_focus_window")
        return None
    active, focus = windows
    if not user.IsWindowEnabled(focus) or not user.IsWindowVisible(focus):
        _set_reason("window_disabled_or_hidden")
        return None
    active_cls = _class_name(active)
    focus_cls = _class_name(focus)
    if active_cls in _SHELL_CLASSES or focus_cls in _SHELL_CLASSES:
        _set_reason(f"shell_window:{active_cls if active_cls in _SHELL_CLASSES else focus_cls}")
        return None
    if focus_cls in _NON_INPUT_WIN32_CLASSES:
        _set_reason(f"win32_non_input:{focus_cls}")
        return None
    if point is not None:
        hit = user.WindowFromPhysicalPoint(W.POINT(*point))
        if not hit or user.GetAncestor(hit, 2) != active:
            _set_reason("click_outside_window")
            return None
        if _is_non_client_click(hit, active, point):
            _set_reason("non_client_click")
            return None
    if focus_cls == "edit" or focus_cls.startswith("richedit"):
        if point is not None and hit != focus:
            _set_reason("win32_edit_miss")
            return None
        if user.GetWindowLongW(focus, -16) & (0x800 | 0x20):  # ES_READONLY | ES_PASSWORD
            _set_reason("win32_readonly_or_password")
            return None
        mask = C.c_size_t()
        if not user.SendMessageTimeoutW(focus, 0xD2, 0, 0, 2, 40, C.byref(mask)) or mask.value:
            _set_reason("win32_readonly_or_password")
            return None  # EM_GETPASSWORDCHAR
        identity = focus_cls
    else:
        uia_result = _uia()
        if uia_result is _DENY:
            if not last_reject_reason():
                _set_reason("uia_denied")
            return None
        identity = uia_result if uia_result is not None else (focus_cls or "window")
    if windows != _windows():
        _set_reason("focus_changed_during_probe")
        return None
    _set_reason("ok")
    return (*windows, identity)
