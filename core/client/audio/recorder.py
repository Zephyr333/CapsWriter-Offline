# coding: utf-8
"""
音频录制模块

提供 AudioRecorder 类用于管理录音会话，包括开始录音、
发送音频数据到服务端、结束录音等功能。
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from typing import TYPE_CHECKING, Optional

import numpy as np
import websockets

from config_client import ClientConfig as Config
from core.client.state import console
from core.client.audio.file_manager import AudioFileManager
from core.client.connection import WebSocketManager
from core.protocol import AudioMessage
from . import logger

if TYPE_CHECKING:
    from core.client.state import ClientState
    from core.client.app import CapsWriterClient

# 日志记录器


def _design_fir_lowpass(numtaps: int = 15, cutoff: float = 0.14) -> np.ndarray:
    """设计零外部依赖的 Hamming 窗 sinc 低通 FIR 滤波器（归一化截止频率 0.14 -> 6720Hz @ 48kHz）"""
    n = np.arange(numtaps, dtype=np.float64) - (numtaps - 1) / 2.0
    h = np.sinc(2.0 * cutoff * n) * np.hamming(numtaps)
    h /= np.sum(h)
    return h.astype(np.float32)


_FIR_TAPS = _design_fir_lowpass(15, 0.14)


class _StreamingFIRDownsampler:
    """48kHz -> 16kHz 连续流式 15 阶 FIR 抗混叠降采样器（零跨块边界失真）"""

    def __init__(self, taps: np.ndarray = _FIR_TAPS, factor: int = 3):
        self._taps = taps
        self._factor = factor
        self._half = (len(taps) - 1) // 2
        self._buf = np.zeros(self._half, dtype=np.float32)
        self._phase = 0

    def process(self, data: np.ndarray) -> np.ndarray:
        """对输入块执行连续 FIR 滤波并按 3 倍抽取"""
        if data.size == 0:
            return np.empty(0, dtype=np.float32)
        mono = np.mean(data, axis=1, dtype=np.float32) if data.ndim > 1 else data.astype(np.float32, copy=False)
        buf = np.concatenate((self._buf, mono))
        if len(buf) < len(self._taps):
            self._buf = buf
            return np.empty(0, dtype=np.float32)
        filtered = np.convolve(buf, self._taps, mode='valid').astype(np.float32, copy=False)
        self._buf = buf[-(len(self._taps) - 1):]
        out = filtered[self._phase::self._factor]
        self._phase = (self._phase - len(filtered)) % self._factor
        return out

    def flush(self) -> np.ndarray:
        """录音结束时吐出尾部群延迟缓冲中的剩余样本"""
        if len(self._buf) <= self._half:
            return np.empty(0, dtype=np.float32)
        buf = np.concatenate((self._buf, np.zeros(self._half, dtype=np.float32)))
        if len(buf) < len(self._taps):
            return np.empty(0, dtype=np.float32)
        filtered = np.convolve(buf, self._taps, mode='valid').astype(np.float32, copy=False)
        out = filtered[self._phase::self._factor]
        self._buf = np.zeros(self._half, dtype=np.float32)
        self._phase = 0
        return out


class AudioRecorder:
    """
    音频录制器
    
    管理一次完整的录音会话，包括：
    - 从音频流接收数据
    - 可选地保存到本地文件
    - 将音频数据发送到识别服务端
    """

    SEND_BATCH_SAMPLES = 4800  # 100ms @ 48kHz

    def __init__(self, app: CapsWriterClient, session_queue: Optional[asyncio.Queue] = None):
        """
        初始化录制器
        
        Args:
            app: 客户端 App 实例
            session_queue: 本次录音会话的独立音频队列
        """
        self.app = app
        self._queue = session_queue
        self.task_id: Optional[str] = None
        self._file_manager: Optional[AudioFileManager] = None
        self._start_time: float = 0.0
        self._duration: float = 0.0
        self._cache: list = []

    def _get_send_lock(self) -> asyncio.Lock:
        """获取客户端共享的 WebSocket 会话串行锁，防止快速连按时服务端单连接 AudioCache 串帧"""
        lock = getattr(self.app, '_ws_session_lock', None)
        if lock is None:
            lock = asyncio.Lock()
            self.app._ws_session_lock = lock
        return lock

    @property
    def state(self) -> ClientState:
        """快捷访问状态单例"""
        return self.app.state

    @property
    def _ws_manager(self) -> WebSocketManager:
        """快捷访问桥接到 app.ws"""
        return self.app.ws
    
    async def _send_message(self, message: AudioMessage) -> None:
        """发送消息到服务端"""
        if not self._ws_manager.is_connected:
            if message.is_final:
                self.state.pop_audio_file(message.task_id)
                console.print('    服务端未连接，无法发送\n')
                logger.warning("服务端未连接，无法发送音频数据")
            return
        
        # 使用 WebSocketManager 发送协议消息
        success = await self._ws_manager.send(message)
        if not success and message.is_final:
            self.state.pop_audio_file(message.task_id)
            # 具体错误日志由 WebSocketManager 记录
    
    async def record_and_send(self) -> None:
        """
        录音并发送数据
        
        从会话队列中读取音频数据，保存到文件（如果启用），
        并经连续 FIR 降采样后顺序发送到服务端进行识别。
        """
        queue = self._queue if self._queue is not None else self.state.queue_in
        send_lock = self._get_send_lock()
        lock_acquired = False
        file_path = None
        downsampler = _StreamingFIRDownsampler()
        cache_samples = 0

        def ensure_file_created(channels: int) -> None:
            nonlocal file_path
            if Config.save_audio and self._file_manager and file_path is None:
                file_path, _ = self._file_manager.create(channels, self._start_time)
                self.state.register_audio_file(self.task_id, file_path)
                logger.debug(f"创建音频文件: {file_path}")

        async def acquire_send_lock() -> None:
            nonlocal lock_acquired
            if not lock_acquired:
                await send_lock.acquire()
                lock_acquired = True

        try:
            # 生成唯一任务 ID
            self.task_id = str(uuid.uuid1())
            logger.debug(f"创建录音任务，任务ID: {self.task_id}")
            
            self._start_time = 0.0
            self._duration = 0.0
            self._cache = []
            
            # 音频文件管理
            if Config.save_audio:
                self._file_manager = AudioFileManager()
            
            # 从队列读取数据
            while task := await queue.get():
                queue.task_done()
                
                if task['type'] == 'begin':
                    self._start_time = task['time']
                    logger.debug(f"录音开始，时间戳: {self._start_time}")
                    
                elif task['type'] == 'data':
                    chunk = task['data']
                    self._cache.append(chunk)
                    cache_samples += len(chunk)

                    # 在阈值之前先积攒数据；越过阈值或未攒够批大小时暂不发送（避免跨阈值丢帧）
                    if task['time'] - self._start_time < Config.threshold:
                        continue
                    if cache_samples < self.SEND_BATCH_SAMPLES:
                        continue
                    
                    data = np.concatenate(self._cache)
                    self._cache.clear()
                    cache_samples = 0

                    ensure_file_created(data.shape[1] if data.ndim > 1 else 1)
                    
                    # 保存音频至本地文件
                    self._duration += len(data) / 48000
                    if Config.save_audio and self._file_manager:
                        self._file_manager.write(data)
                    
                    # 连续 FIR 降采样并顺序发送
                    pcm16k = downsampler.process(data)
                    if pcm16k.size > 0:
                        await acquire_send_lock()
                        message = AudioMessage(
                            task_id=self.task_id,
                            source='mic',
                            data=base64.b64encode(pcm16k.tobytes()).decode('utf-8'),
                            is_final=False,
                            time_start=self._start_time,
                            seg_duration=Config.mic_seg_duration,
                            seg_overlap=Config.mic_seg_overlap,
                            context=Config.context,
                            language=Config.language,
                        )
                        await self._send_message(message)
                    
                elif task['type'] == 'finish':
                    # 处理缓存尾块并排空 FIR 群延迟
                    if self._cache:
                        data = np.concatenate(self._cache)
                        self._cache.clear()
                        cache_samples = 0

                        ensure_file_created(data.shape[1] if data.ndim > 1 else 1)
                        self._duration += len(data) / 48000
                        if Config.save_audio and self._file_manager:
                            self._file_manager.write(data)

                        pcm_tail = downsampler.process(data)
                    else:
                        pcm_tail = np.empty(0, dtype=np.float32)

                    pcm_flush = downsampler.flush()
                    if pcm_tail.size > 0 and pcm_flush.size > 0:
                        pcm_last = np.concatenate((pcm_tail, pcm_flush))
                    elif pcm_tail.size > 0:
                        pcm_last = pcm_tail
                    else:
                        pcm_last = pcm_flush

                    await acquire_send_lock()
                    if pcm_last.size > 0:
                        message = AudioMessage(
                            task_id=self.task_id,
                            source='mic',
                            data=base64.b64encode(pcm_last.tobytes()).decode('utf-8'),
                            is_final=False,
                            time_start=self._start_time,
                            seg_duration=Config.mic_seg_duration,
                            seg_overlap=Config.mic_seg_overlap,
                            context=Config.context,
                            language=Config.language,
                        )
                        await self._send_message(message)

                    # 完成写入本地文件
                    if Config.save_audio and self._file_manager:
                        self._file_manager.finish()
                        logger.debug("完成音频文件写入")
                    
                    console.print(f'任务标识：{self.task_id}')
                    console.print(f'    录音时长：{self._duration:.2f}s')
                    logger.info(f"录音任务完成，任务ID: {self.task_id}, 时长: {self._duration:.2f}s")
                    
                    # 顺序告诉服务端音频片段结束了
                    message = AudioMessage(
                        task_id=self.task_id,
                        source='mic',
                        data='',
                        is_final=True,
                        time_start=self._start_time,
                        seg_duration=Config.mic_seg_duration,
                        seg_overlap=Config.mic_seg_overlap,
                        context=Config.context,
                        language=Config.language,
                    )
                    await self._send_message(message)
                    break
                    
        except Exception as e:
            logger.error(f"录音任务错误: {e}", exc_info=True)
        finally:
            if Config.save_audio and self._file_manager:
                self._file_manager.finish()
            if lock_acquired:
                send_lock.release()
    
    def get_file_manager(self) -> Optional[AudioFileManager]:
        """获取当前的文件管理器"""
        return self._file_manager
