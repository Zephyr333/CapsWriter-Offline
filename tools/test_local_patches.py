#!/usr/bin/env python3
# coding: utf-8
"""本地定制补丁统一回归测试套件。

覆盖范围：
1. 全部本地修改文件的 py_compile 与 JSON 语法校验
2. zh_en 中英文词表过滤（含真实 GGUF 词表 0 误杀与外语/0xE3 拦截）
3. 首轮确定性贪心采样 (temperature=0.0, min_p=0.05) 与 chinese_itn 防误转加固
4. 客户端 20ms 会话状态机（120ms Pre-roll / 160ms Post-roll / 连续 FIR / 防串帧）与编码器静音填充
5. 微信 4.0 / Win32 SendInput Ctrl+V 粘贴及剪贴板重试恢复（全 mock，不向真实窗口发按键）
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import importlib.util
import inspect
import json
import py_compile
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _install_missing_stubs() -> None:
    """为独立系统 Python 环境补齐缺失的非核心外围依赖 stub。"""
    for mod_name in (
        "soundfile",
        "sounddevice",
        "websockets",
        "pydub",
        "sherpa_onnx",
        "keyboard",
        "pynput",
        "pystray",
        "pyclip",
    ):
        if importlib.util.find_spec(mod_name) is None and mod_name not in sys.modules:
            mod = types.ModuleType(mod_name)
            if mod_name == "sounddevice":
                class _DummyFlags:
                    pass
                mod.CallbackFlags = _DummyFlags
                mod.PortAudioError = RuntimeError
            elif mod_name == "pynput":
                kb = types.ModuleType("pynput.keyboard")
                kb.Controller = object
                kb.Key = SimpleNamespace(cmd="cmd", ctrl="ctrl")
                mod.keyboard = kb
                sys.modules["pynput.keyboard"] = kb
            sys.modules[mod_name] = mod


_install_missing_stubs()


def test_py_compile() -> None:
    """编译检查全部本地定制 Python 文件及 JSON 配置。"""
    files_to_compile = [
        ROOT / "config_client.py",
        ROOT / "config_server.py",
        ROOT / "core" / "server" / "engines" / "zh_en_filter.py",
        ROOT / "core" / "server" / "engines" / "language.py",
        ROOT / "core" / "server" / "engines" / "qwen_asr_gguf" / "asr_engine.py",
        ROOT / "core" / "server" / "engines" / "qwen_asr_gguf" / "inference" / "asr.py",
        ROOT / "core" / "server" / "engines" / "qwen_asr_gguf" / "inference" / "encoder.py",
        ROOT / "core" / "server" / "engines" / "fun_asr_gguf" / "asr_engine.py",
        ROOT / "core" / "server" / "engines" / "fun_asr_gguf" / "inference" / "pipeline.py",
        ROOT / "core" / "server" / "engines" / "fun_asr_gguf" / "inference" / "llm_decoder.py",
        ROOT / "core" / "tools" / "chinese_itn" / "patterns.py",
        ROOT / "core" / "tools" / "chinese_itn" / "replacer.py",
        ROOT / "core" / "tools" / "chinese_itn" / "sequence_parser.py",
        ROOT / "core" / "client" / "audio" / "stream.py",
        ROOT / "core" / "client" / "audio" / "recorder.py",
        ROOT / "core" / "client" / "shortcut" / "task.py",
        ROOT / "core" / "client" / "clipboard" / "clipboard.py",
        ROOT / "core" / "client" / "output" / "text_output.py",
    ]
    for path in files_to_compile:
        py_compile.compile(str(path), doraise=True)

    for json_path in (
        ROOT / "core" / "tools" / "chinese_itn" / "resources" / "units.json",
        ROOT / "core" / "tools" / "chinese_itn" / "resources" / "idioms.json",
    ):
        with open(json_path, "r", encoding="utf-8") as fh:
            json.load(fh)

    print(f"[PASS] test_py_compile: {len(files_to_compile)} Python files + 2 JSON files")


def test_zh_en_and_gguf_vocab() -> None:
    """测试 zh_en 字符过滤、语言映射及真实 GGUF 词表回归。"""
    from core.server.engines import language as lang_mod
    from core.server.engines.zh_en_filter import (
        apply_ban_mask_to_logits,
        build_llama_zh_en_ban_mask,
        is_valid_zh_en_token_bytes,
    )

    for s in (
        "你好世界",
        "繁體中文測試",
        "饕餮龘麤",
        "Hello World! 1234567890",
        "。,、？！：《》（）“”‘’——……￥",
        "·—…℃℉°±×÷‰§¥£€¢©®™•●○■□▲△★☆→←↑↓≥≤≠≈∞￥",
    ):
        assert is_valid_zh_en_token_bytes(s.encode("utf-8")), f"Should allow: {s!r}"

    for raw in (b"", b"\x80", b"\xe3\x80", b"\xe4"):
        assert is_valid_zh_en_token_bytes(raw), f"Should allow bytes: {raw.hex()}"

    for s in ("あいうえお", "アイウエオ", "안녕하세요", "Привет", "مرحبا", "สวัสดี", "Tiếng Việt", "café", "über", "😀"):
        assert not is_valid_zh_en_token_bytes(s.encode("utf-8")), f"Should block: {s!r}"

    for raw in (b"\xe3", b"\xe3\x81", b"\xe3\x82", b"\xe3\x83", b"\xd0", b"\xea", b"\xf0", b"\xc0", b"\xc1"):
        assert not is_valid_zh_en_token_bytes(raw), f"Should block prefix: {raw.hex()}"

    assert lang_mod.is_zh_en_mode("zh_en") is True
    assert lang_mod.is_zh_en_mode("ZH_EN") is True
    assert lang_mod.is_zh_en_mode("auto") is False
    assert lang_mod.get_language(lang_mod.ENGINE_QWEN_ASR, "zh_en") is None
    assert lang_mod.get_language(lang_mod.ENGINE_FUN_ASR_NANO, "zh_en") is None
    assert lang_mod.get_language(lang_mod.ENGINE_SENSEVOICE, "zh_en") == "auto"
    assert lang_mod.get_language(lang_mod.ENGINE_PARAFORMER, "zh_en") is None
    assert lang_mod.get_language(lang_mod.ENGINE_ALIGNER, "zh_en") == "Chinese"

    from core.server.engines.fun_asr_gguf.inference import llama as fun_llama
    from core.server.engines.qwen_asr_gguf.inference import llama as qwen_llama

    positive_sentences = [
        "你好世界！今天是2026年11月26日，天气真不错。",
        "Hello world! Testing CapsWriter-Offline with Python 3.13 & Qwen3-ASR 1.7B.",
        "中英混说测试：用 Python 脚本跑一下 GGUF 模型，RTF 大概 0.35。",
        "繁體中文與生僻字：臺灣、香港、饕餮、龘、麤。",
        "标点与符号：《书名号》、（括号）、“引号”、——破折号、……省略号、￥100、25℃、100%。",
    ]
    negative_sentences = [
        ("Japanese Kana", "こんにちは、テストです。カタカナ"),
        ("Korean", "안녕하세요 테스트입니다"),
        ("Russian", "Привет мир"),
        ("Thai", "สวัสดีครับ"),
        ("Arabic", "مرحبا بالعالم"),
    ]

    model_specs = [
        ("Qwen3-ASR", qwen_llama, ROOT / "models/Qwen3-ASR/Qwen3-ASR-1.7B/qwen3_asr_llm.gguf", [151645, 151643]),
        ("FunASR-Nano", fun_llama, ROOT / "models/Fun-ASR-Nano/Fun-ASR-Nano-GGUF/Fun-ASR-Nano-Decoder.q5_k.gguf", [151645, 151643]),
    ]

    tested_models = 0
    qwen_ban_mask = None
    for name, lmod, mpath, protected_ids in model_specs:
        if not mpath.exists():
            continue
        params = lmod.llama_model_default_params()
        params.vocab_only = True
        params.n_gpu_layers = 0
        m_ptr = lmod.llama_model_load_from_file(mpath.as_posix().encode("utf-8"), params)
        assert m_ptr, f"Failed to load vocab from {mpath}"
        try:
            vocab = lmod.llama_model_get_vocab(m_ptr)
            eos = lmod.llama_vocab_eos(vocab)
            ban_mask = build_llama_zh_en_ban_mask(lmod, vocab, protected_token_ids=[eos, *protected_ids])
            banned_cnt = int(np.count_nonzero(ban_mask))
            assert banned_cnt > 30000, f"{name} unexpected banned count: {banned_cnt}"
            for pid in [eos, *protected_ids]:
                assert not ban_mask[pid], f"Protected token {pid} was banned!"

            for sent in positive_sentences:
                tids = lmod.text_to_tokens(vocab, sent, add_special=False, parse_special=False)
                hit = [tid for tid in tids if ban_mask[tid]]
                assert not hit, f"{name} false-positive banned {hit} on {sent!r}"

            for lang_label, sent in negative_sentences:
                tids = lmod.text_to_tokens(vocab, sent, add_special=False, parse_special=False)
                assert any(ban_mask[tid] for tid in tids), f"{name} failed to ban {lang_label}"

            buf = ctypes.create_string_buffer(32)
            e3_tids = [
                tid for tid in range(len(ban_mask))
                if lmod.llama_token_to_piece(vocab, tid, buf, 32, 0, False) == 1 and buf.raw[:1] == b"\xe3"
            ]
            assert e3_tids and all(ban_mask[tid] for tid in e3_tids), f"{name} failed to ban raw 0xE3"
            if name == "Qwen3-ASR":
                qwen_ban_mask = ban_mask
            tested_models += 1
        finally:
            lmod.llama_model_free(m_ptr)

    # 模拟 apply_ban_mask_to_logits
    mask = qwen_ban_mask if qwen_ban_mask is not None else np.array([True, False, True], dtype=bool)
    logits = np.full(len(mask), 1.0, dtype=np.float32)
    banned_idx = int(np.flatnonzero(mask)[0])
    allowed_idx = int(np.flatnonzero(~mask)[0])
    logits[banned_idx] = 10.0
    logits[allowed_idx] = 2.0

    class _DummyCtx:
        def __init__(self, arr):
            self.arr = arr
        def get_logits_ith(self, idx):
            return self.arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float))

    apply_ban_mask_to_logits(_DummyCtx(logits), mask)
    assert logits[banned_idx] == np.float32(-1e10)
    assert int(np.argmax(logits)) == allowed_idx
    print(f"[PASS] test_zh_en_and_gguf_vocab (models verified: {tested_models})")


def test_greedy_decoding_and_itn() -> None:
    """测试配置、默认 temperature=0.0 采样器及 chinese_itn 回归用例。"""
    import config_client
    import config_server
    from core.server.engines.fun_asr_gguf.inference import llama as fun_llama
    from core.server.engines.fun_asr_gguf.inference.llm_decoder import LLMDecoder as FunLLMDecoder
    from core.server.engines.fun_asr_gguf.inference.pipeline import InferencePipeline as FunPipeline
    from core.server.engines.qwen_asr_gguf.asr_engine import QwenASREngine as QwenAdapter
    from core.server.engines.qwen_asr_gguf.inference import llama as qwen_llama
    from core.server.engines.qwen_asr_gguf.inference.asr import QwenASREngine as QwenInternal
    from core.tools.chinese_itn import chinese_to_num

    assert config_server.ServerConfig.format_num is True
    assert config_server.ServerConfig.format_spell is True
    assert config_client.ClientConfig.language == "zh_en"

    for obj, label in (
        (QwenAdapter.decode_stream, "QwenAdapter.decode_stream"),
        (QwenInternal._decode, "QwenInternal._decode"),
        (QwenInternal.transcribe, "QwenInternal.transcribe"),
        (QwenInternal.asr, "QwenInternal.asr"),
        (FunPipeline.decode_stream, "FunPipeline.decode_stream"),
        (FunLLMDecoder.decode, "FunLLMDecoder.decode"),
    ):
        val = inspect.signature(obj).parameters["temperature"].default
        assert val == 0.0, f"{label} expected temperature=0.0, got {val}"

    for name, mod in (("qwen", qwen_llama), ("fun", fun_llama)):
        s0 = mod.LlamaSampler(temperature=0.0, min_p=0.05, seed=42)
        s1 = mod.LlamaSampler(temperature=0.3, min_p=0.05, seed=42)
        assert s0.ptr and s1.ptr, f"{name} sampler init failed"
        s0.free()
        s1.free()

    keep_unchanged = [
        "万一出错了怎么办",
        "点一下这里",
        "早点一起走",
        "差点一不小心",
        "千一",
        "百一",
        "万二",
        "亿一",
        "点二",
        "点零",
        "正点",
        "乱七八糟，又乱七八糟",
        "十万",
        "十亿",
        "唯一一个",
        "统一一下",
        "一一对应",
        "两两配对",
        "五五开",
        "十分感谢",
        "十分重要",
        "万分感谢",
        "一五一十",
    ]
    for s in keep_unchanged:
        out = chinese_to_num(s)
        assert out == s, f"Expected unchanged {s!r}, got {out!r}"

    should_convert = [
        ("快点二十五分钟", "快点25分钟"),
        ("一点一", "1.1"),
        ("一二三四五", "12345"),
        ("十分钟", "10分钟"),
        ("十二点十分", "12:10"),
        ("十一个", "11个"),
        ("二十二个", "22个"),
        ("三个苹果", "3个苹果"),
        ("二两", "2两"),
        ("两斤", "2斤"),
        ("一两个", "1~2个"),
        ("二十五", "25"),
        ("零点五", "0.5"),
        ("三点一四", "3.14"),
        ("负零点五", "-0.5"),
        ("百分之三十", "30%"),
        ("三分之二", "2/3"),
        ("二零二六年十月三日", "2026年10月3日"),
        ("十二点三十分", "12:30"),
        ("一百", "100"),
        ("一百零五", "105"),
        ("一千八", "1800"),
        ("一万二千五", "12500"),
        ("一十万", "10万"),
        ("二十五万", "25万"),
        ("三点五万", "3.5万"),
        ("一百万", "100万"),
        ("两千万", "2000万"),
        ("二十亿", "20亿"),
    ]
    for src, expected in should_convert:
        out = chinese_to_num(src)
        assert out == expected, f"Expected {src!r} -> {expected!r}, got {out!r}"

    print(f"[PASS] test_greedy_decoding_and_itn ({len(keep_unchanged)} unchanged + {len(should_convert)} converted)")


def test_audio_pipeline_and_encoder() -> None:
    """测试流式 FIR、客户端会话状态机及 QwenAudioEncoder 静音填充。"""
    from config_client import ClientConfig
    from core.client.audio.recorder import AudioRecorder, _FIR_TAPS, _StreamingFIRDownsampler
    from core.client.audio.stream import AudioStreamManager
    from core.client.state import ClientState
    from core.server.engines.qwen_asr_gguf.asr_engine import QwenASREngine, QwenASRStream
    from core.server.engines.qwen_asr_gguf.inference.encoder import FastWhisperMel, QwenAudioEncoder

    rng = np.random.default_rng(1234)
    n_samples = int(1.23 * 48000)
    stereo = rng.normal(0.0, 0.3, size=(n_samples, 2)).astype(np.float32)
    mono = np.mean(stereo, axis=1, dtype=np.float32)
    half = (len(_FIR_TAPS) - 1) // 2
    ref = np.convolve(np.pad(mono, (half, half), mode="constant"), _FIR_TAPS, mode="valid")[::3]

    ds = _StreamingFIRDownsampler()
    chunks_out = []
    for pos in range(0, n_samples, 960):
        out = ds.process(stereo[pos:pos + 960])
        if out.size > 0:
            chunks_out.append(out)
    tail = ds.flush()
    if tail.size > 0:
        chunks_out.append(tail)
    stream_out = np.concatenate(chunks_out)
    assert len(stream_out) == len(ref)
    assert float(np.max(np.abs(stream_out - ref))) < 1e-5
    assert _StreamingFIRDownsampler().flush().size == 0

    t = np.arange(48000, dtype=np.float32) / 48000.0
    ds_1k = _StreamingFIRDownsampler()
    assert float(np.max(np.abs(ds_1k.process(np.sin(2 * np.pi * 1000.0 * t).astype(np.float32))[100:-100]))) > 0.98
    ds_12k = _StreamingFIRDownsampler()
    assert float(np.max(np.abs(ds_12k.process(np.sin(2 * np.pi * 12000.0 * t).astype(np.float32))[100:-100]))) < 0.01

    class _FakeWS:
        def __init__(self, log):
            self.is_connected = True
            self.log = log
        async def send(self, msg):
            self.log.append(msg)
            await asyncio.sleep(0)
            return True

    async def _run_client_async():
        loop = asyncio.get_running_loop()
        sent_log = []
        app = SimpleNamespace(loop=loop, state=ClientState(), ws=_FakeWS(sent_log))
        stream = AudioStreamManager(app)
        stream._running = True
        app.stream = stream

        orig_thresh = ClientConfig.threshold
        ClientConfig.threshold = 0.05
        try:
            for _ in range(10):
                stream._audio_callback(np.full((960, 1), 0.1, dtype=np.float32), 960, None, None)

            q1 = stream.begin_session(time.time())
            rec1 = AudioRecorder(app, session_queue=q1)
            task1 = asyncio.create_task(rec1.record_and_send())
            for _ in range(10):
                stream._audio_callback(np.full((960, 1), 0.2, dtype=np.float32), 960, None, None)
            await asyncio.sleep(0.06)
            for _ in range(15):
                stream._audio_callback(np.full((960, 1), 0.3, dtype=np.float32), 960, None, None)
            stream.finish_session(q1)
            for _ in range(12):
                stream._audio_callback(np.full((960, 1), 0.4, dtype=np.float32), 960, None, None)
            await task1

            assert sent_log[-1].is_final is True
            assert all(not m.is_final for m in sent_log[:-1])
            total_16k = sum(len(np.frombuffer(base64.b64decode(m.data), dtype=np.float32)) for m in sent_log[:-1])
            assert total_16k == (6 + 10 + 15 + 8) * 960 // 3

            # 短按取消无残留
            sent_log.clear()
            q_short = stream.begin_session(time.time())
            rec_short = AudioRecorder(app, session_queue=q_short)
            task_short = asyncio.create_task(rec_short.record_and_send())
            for _ in range(4):
                stream._audio_callback(np.full((960, 1), 9.9, dtype=np.float32), 960, None, None)
            await asyncio.sleep(0)
            stream.cancel_session(q_short)
            task_short.cancel()
            try:
                await task_short
            except asyncio.CancelledError:
                pass
            assert len(sent_log) == 0

            for _ in range(6):
                stream._audio_callback(np.full((960, 1), 0.5, dtype=np.float32), 960, None, None)
            q_next = stream.begin_session(time.time())
            rec_next = AudioRecorder(app, session_queue=q_next)
            task_next = asyncio.create_task(rec_next.record_and_send())
            await asyncio.sleep(0.06)
            for _ in range(3):
                stream._audio_callback(np.full((960, 1), 0.5, dtype=np.float32), 960, None, None)
            stream.finish_session(q_next)
            for _ in range(8):
                stream._audio_callback(np.full((960, 1), 0.5, dtype=np.float32), 960, None, None)
            await task_next
            pcm_next = np.concatenate([np.frombuffer(base64.b64decode(m.data), dtype=np.float32) for m in sent_log[:-1]])
            assert float(np.max(np.abs(pcm_next))) < 1.0

            # Post-roll 期间快速连按不串帧
            sent_log.clear()
            q_a = stream.begin_session(time.time())
            rec_a = AudioRecorder(app, session_queue=q_a)
            task_a = asyncio.create_task(rec_a.record_and_send())
            await asyncio.sleep(0.06)
            for _ in range(5):
                stream._audio_callback(np.full((960, 1), 0.1, dtype=np.float32), 960, None, None)
            stream.finish_session(q_a)
            for _ in range(2):
                stream._audio_callback(np.full((960, 1), 0.1, dtype=np.float32), 960, None, None)
            q_b = stream.begin_session(time.time())
            rec_b = AudioRecorder(app, session_queue=q_b)
            task_b = asyncio.create_task(rec_b.record_and_send())
            await asyncio.sleep(0.06)
            for _ in range(5):
                stream._audio_callback(np.full((960, 1), 0.2, dtype=np.float32), 960, None, None)
            stream.finish_session(q_b)
            for _ in range(8):
                stream._audio_callback(np.full((960, 1), 0.2, dtype=np.float32), 960, None, None)
            await asyncio.gather(task_a, task_b)

            final_indices = [idx for idx, m in enumerate(sent_log) if m.is_final]
            assert len(final_indices) == 2
            idx_a_end, idx_b_end = final_indices
            id_a = sent_log[0].task_id
            id_b = sent_log[idx_a_end + 1].task_id
            assert id_a != id_b
            assert all(m.task_id == id_a for m in sent_log[:idx_a_end + 1])
            assert all(m.task_id == id_b for m in sent_log[idx_a_end + 1:idx_b_end + 1])
        finally:
            ClientConfig.threshold = orig_thresh

    asyncio.run(_run_client_async())

    # 编码器 Mel 尾部填充与 decode_stream 首尾静音测试
    captured = []

    class _MockFE:
        def run(self, _, feeds):
            captured.append(feeds["chunk_mel"].copy())
            return [np.zeros((1, 13, 1024), dtype=np.float32)]

    enc = QwenAudioEncoder.__new__(QwenAudioEncoder)
    enc.sess_fe = _MockFE()
    enc.mel_extractor = FastWhisperMel()
    enc.input_dtype = np.float32

    mel = enc.mel_extractor(rng.normal(0.0, 0.05, size=(int(0.5 * 16000),)).astype(np.float32), dtype=np.float32)
    enc._run_frontend(mel)
    assert np.allclose(captured[0][0, :, mel.shape[1]:], float(mel.min()))

    encoded_lens = []

    class _MockEnc:
        def encode(self, audio_data):
            encoded_lens.append(len(audio_data))
            return np.zeros((20, 1024), dtype=np.float32), 0.01

    class _MockEngine:
        def __init__(self):
            self.encoder = _MockEnc()
        def get_zh_en_ban_mask(self):
            return None
        def _build_prompt_embd(self, **kwargs):
            return np.zeros((30, 1024), dtype=np.float32)
        def _safe_decode(self, *args, **kwargs):
            return SimpleNamespace(text="ok")

    adapter = QwenASREngine.__new__(QwenASREngine)
    adapter.config = SimpleNamespace(chunk_size=80.0)
    adapter.engine = _MockEngine()

    st_short = QwenASRStream()
    st_short.accept_waveform(16000, np.zeros(int(0.5 * 16000), dtype=np.float32))
    adapter.decode_stream(st_short, language="zh_en")
    assert encoded_lens[-1] == int((0.25 + 0.5 + 0.35) * 16000)

    st_full = QwenASRStream()
    st_full.accept_waveform(16000, np.zeros(int(80.0 * 16000), dtype=np.float32))
    adapter.decode_stream(st_full, language="zh_en")
    assert encoded_lens[-1] == int(80.0 * 16000)

    print("[PASS] test_audio_pipeline_and_encoder")


def test_win32_paste() -> None:
    """测试 Win32 SendInput 结构体 ABI、发包时序与剪贴板重试恢复（全 mock）。"""
    from core.client.clipboard import clipboard as cb
    from core.client.output.text_output import TextOutput

    expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert ctypes.sizeof(cb._INPUT) == expected_size

    inp_ctrl_down = cb._build_key_input(cb.VK_LCONTROL, key_up=False)
    inp_v_down = cb._build_key_input(cb.VK_V, key_up=False)
    inp_v_up = cb._build_key_input(cb.VK_V, key_up=True)
    inp_ctrl_up = cb._build_key_input(cb.VK_LCONTROL, key_up=True)

    assert inp_ctrl_down.type == cb.INPUT_KEYBOARD
    assert inp_ctrl_down.union.ki.wVk == 0xA2 and inp_ctrl_down.union.ki.wScan == 0x1D
    assert inp_v_down.union.ki.wVk == 0x56 and inp_v_down.union.ki.wScan == 0x2F
    for inp in (inp_ctrl_down, inp_v_down, inp_v_up, inp_ctrl_up):
        assert (inp.union.ki.dwFlags & 0x0004) == 0

    async def _run_paste_async():
        events = []
        clip_state = {"val": "old clipboard".encode("utf-8")}
        clip_history = []

        orig_send = cb._send_key_event
        orig_copy = cb.pyclip.copy
        orig_paste = cb.pyclip.paste

        def fake_send(vk, key_up=False):
            events.append((vk, key_up))

        def fake_copy(txt):
            clip_state["val"] = txt.encode("utf-8") if isinstance(txt, str) else txt
            clip_history.append(txt)

        cb._send_key_event = fake_send
        cb.pyclip.copy = fake_copy
        cb.pyclip.paste = lambda: clip_state["val"]
        try:
            await TextOutput().output("测试微信4.0粘贴", paste=True)
            assert events == [
                (cb.VK_LCONTROL, False),
                (cb.VK_V, False),
                (cb.VK_V, True),
                (cb.VK_LCONTROL, True),
            ]
            assert clip_history == ["测试微信4.0粘贴", "old clipboard"]

            events.clear()
            clip_history.clear()
            def failing_send(vk, key_up=False):
                events.append((vk, key_up))
                if vk == cb.VK_V and not key_up:
                    raise RuntimeError("simulated error")
            cb._send_key_event = failing_send
            try:
                await cb.paste_text("异常测试", restore_clipboard=True)
                assert False
            except RuntimeError:
                pass
            assert events == [(cb.VK_LCONTROL, False), (cb.VK_V, False), (cb.VK_LCONTROL, True)]
            assert clip_history == ["异常测试", "old clipboard"]

            events.clear()
            clip_history.clear()
            cb._send_key_event = fake_send
            attempts = {"n": 0}
            def flaky_copy(txt):
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise OSError("busy")
                fake_copy(txt)
            cb.pyclip.copy = flaky_copy
            await cb.paste_text("重试成功", restore_clipboard=True)
            assert attempts["n"] == 3
            assert clip_history == ["重试成功", "old clipboard"]

            events.clear()
            cb.pyclip.copy = lambda _t: (_ for _ in ()).throw(OSError("locked"))
            await cb.paste_text("不应发送按键", restore_clipboard=True)
            assert events == []
        finally:
            cb._send_key_event = orig_send
            cb.pyclip.copy = orig_copy
            cb.pyclip.paste = orig_paste

    asyncio.run(_run_paste_async())
    print("[PASS] test_win32_paste")


def main() -> int:
    test_py_compile()
    test_zh_en_and_gguf_vocab()
    test_greedy_decoding_and_itn()
    test_audio_pipeline_and_encoder()
    test_win32_paste()
    print("ALL LOCAL PATCH REGRESSION TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
