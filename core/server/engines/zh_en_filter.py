# coding: utf-8
"""中英文字符白名单与 GGUF/llama.cpp 词表屏蔽辅助模块。"""

import ctypes
from typing import Iterable, Optional, Set, Tuple
import numpy as np

# 常用中文/英文排版与单位符号白名单
_EXTRA_ALLOWED_CHARS = "·—…℃℉°±×÷‰§¥£€¢©®™•●○■□▲△★☆→←↑↓≥≤≠≈∞￥"


def is_allowed_zh_en_char(ch: str) -> bool:
    """判断单个 Unicode 字符是否属于中英文及其常用标点/符号范围。"""
    o = ord(ch)
    if 0x20 <= o <= 0x7E or ch in "\n\r\t":
        return True
    # 中日韩统一表意文字及常用汉字扩展/兼容区
    if (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF) or (0xF900 <= o <= 0xFAFF):
        return True
    # CJK 符号和标点（不包含 0x3040..0x30FF 日文平/片假名）
    if 0x3000 <= o <= 0x303F:
        return True
    # 通用标点、竖排/兼容标点、全角 ASCII 与全角标点
    if (0x2000 <= o <= 0x206F) or (0xFE10 <= o <= 0xFE6F) or (0xFF01 <= o <= 0xFF5E):
        return True
    if ch in _EXTRA_ALLOWED_CHARS:
        return True
    return False


def _compute_allowed_utf8_prefixes() -> Tuple[Set[int], Set[bytes]]:
    """预先推导合法字符对应的 UTF-8 起始字节与 2 字节前缀集合。"""
    lead_bytes: Set[int] = set()
    two_byte_prefixes: Set[bytes] = set()
    for cp in range(0x110000):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        ch = chr(cp)
        if is_allowed_zh_en_char(ch):
            enc = ch.encode("utf-8")
            if len(enc) >= 2:
                lead_bytes.add(enc[0])
                two_byte_prefixes.add(enc[:2])
    return lead_bytes, two_byte_prefixes


_ALLOWED_LEAD_BYTES, _ALLOWED_2BYTE_PREFIXES = _compute_allowed_utf8_prefixes()


def is_valid_zh_en_token_bytes(b: bytes) -> bool:
    """
    校验词表 token 的原始字节是否可放行。

    完整字符必须在白名单内；对 BPE 中未闭合的 UTF-8 片段，允许开头续字节（0x80..0xBF）
    和合法多字节前缀，但拦截非中英起始字节（如俄/阿/泰/韩/4字节外文）及孤立单字节 0xE3
    （防止通过 byte-fallback 硬拼日文假名）。
    """
    if not b:
        return True

    i = 0
    n = len(b)
    # 放行位于 token 开头的 UTF-8 续字节，避免破坏多 token 拼接合法汉字
    while i < n and 0x80 <= b[i] <= 0xBF:
        i += 1

    while i < n:
        lead = b[i]
        if lead < 0x80:
            if not is_allowed_zh_en_char(chr(lead)):
                return False
            i += 1
        elif 0xC2 <= lead <= 0xDF:
            if lead not in _ALLOWED_LEAD_BYTES:
                return False
            if i + 2 <= n:
                try:
                    ch = b[i:i + 2].decode("utf-8")
                except UnicodeDecodeError:
                    return False
                if not is_allowed_zh_en_char(ch):
                    return False
                i += 2
            else:
                return True
        elif 0xE0 <= lead <= 0xEF:
            if lead not in _ALLOWED_LEAD_BYTES:
                return False
            if i + 3 <= n:
                try:
                    ch = b[i:i + 3].decode("utf-8")
                except UnicodeDecodeError:
                    return False
                if not is_allowed_zh_en_char(ch):
                    return False
                i += 3
            elif i + 2 <= n:
                return b[i:i + 2] in _ALLOWED_2BYTE_PREFIXES
            else:
                # 拦截孤立单字节 0xE3，堵死日文假名（0xE3 0x81..0x83）byte-fallback 路径
                if lead == 0xE3:
                    return False
                return True
        elif 0xF0 <= lead <= 0xF4:
            if lead not in _ALLOWED_LEAD_BYTES:
                return False
            if i + 4 <= n:
                try:
                    ch = b[i:i + 4].decode("utf-8")
                except UnicodeDecodeError:
                    return False
                if not is_allowed_zh_en_char(ch):
                    return False
                i += 4
            elif i + 2 <= n:
                return b[i:i + 2] in _ALLOWED_2BYTE_PREFIXES
            else:
                return True
        else:
            return False

    return True


def build_llama_zh_en_ban_mask(
    llama_mod,
    vocab,
    protected_token_ids: Iterable[Optional[int]] = (),
) -> np.ndarray:
    """
    为 llama.cpp 模型词表构建中英文限制屏蔽掩码（True 表示屏蔽）。

    使用 special=False 调用 llama_token_to_piece，控制/特殊 token 会返回 0 字节而自动放行；
    同时显式保护 protected_token_ids 中的终止符等关键 token。
    """
    n_vocab = int(llama_mod.llama_vocab_n_tokens(vocab))
    ban_mask = np.zeros(n_vocab, dtype=bool)
    protected = {int(t) for t in protected_token_ids if t is not None and int(t) >= 0}

    buf_size = 256
    buf = ctypes.create_string_buffer(buf_size)
    token_to_piece = llama_mod.llama_token_to_piece

    for tid in range(n_vocab):
        if tid in protected:
            continue
        n = token_to_piece(vocab, tid, buf, buf_size, 0, False)
        if n == 0:
            continue
        if n < 0:
            need = -n + 1
            if need > buf_size:
                buf_size = need
                buf = ctypes.create_string_buffer(buf_size)
            n = token_to_piece(vocab, tid, buf, buf_size, 0, False)
            if n <= 0:
                continue
        raw_bytes = buf.raw[:n]
        if not is_valid_zh_en_token_bytes(raw_bytes):
            ban_mask[tid] = True

    return ban_mask


def apply_ban_mask_to_logits(
    ctx,
    ban_mask: np.ndarray,
    idx: int = -1,
    neg_inf: float = -1e10,
) -> None:
    """将禁用 token 对应的 logits 原地压低，阻止采样器选中。"""
    logits_ptr = ctx.get_logits_ith(idx)
    if not logits_ptr:
        return
    logits = np.ctypeslib.as_array(logits_ptr, shape=(ban_mask.shape[0],))
    logits[ban_mask] = neg_inf
