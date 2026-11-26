# coding: utf-8
"""
音频流管理模块

提供 AudioStreamManager 类用于管理音频输入流，包括流的创建、
启动、停止和设备检测。
"""

from __future__ import annotations

import asyncio
import sys
import time
import threading
from collections import deque
from typing import TYPE_CHECKING, Optional

import numpy as np
import sounddevice as sd

from core.client.state import console
from . import logger

if TYPE_CHECKING:
    from core.client.state import ClientState
    from ..app import CapsWriterClient



class AudioStreamManager:
    """
    音频流管理器

    负责管理音频输入流的生命周期，包括：
    - 检测和选择音频设备
    - 创建和启动音频流
    - 处理音频数据回调
    - 流的重启和关闭

    Attributes:
        state: 客户端状态实例
        sample_rate: 采样率（默认 48000Hz）
        block_duration: 每个数据块的时长（秒，默认 0.02s）
    """

    SAMPLE_RATE = 48000
    BLOCK_DURATION = 0.02  # 20ms
    PRE_ROLL_BLOCKS = 6    # 120ms 预录缓冲
    POST_ROLL_BLOCKS = 8   # 160ms 尾音排空缓冲

    def __init__(self, app: CapsWriterClient):
        """
        初始化音频流管理器

        Args:
            app: 客户端 App 实例
        """
        self.app = app
        self._channels = 1
        self._running = False  # 标志是否应该运行
        self._session_lock = threading.Lock()
        self._pre_roll = deque(maxlen=self.PRE_ROLL_BLOCKS)
        self._active_session: Optional[dict] = None
        self._next_session_id: int = 0

    @property
    def state(self) -> ClientState:
        """快捷访问状态单例"""
        return self.app.state

    def _enqueue(self, queue: asyncio.Queue, item: dict) -> None:
        """线程安全地按 FIFO 顺序投递消息到指定会话队列"""
        loop = getattr(self.app, 'loop', None)
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(queue.put_nowait, item)
        else:
            queue.put_nowait(item)

    def begin_session(self, start_time: float) -> asyncio.Queue:
        """
        开启新录音会话：立即收尾任何仍在排空的旧会话，注入 Pre-roll 预录缓冲，并返回新会话专属队列。
        """
        with self._session_lock:
            if self._active_session is not None:
                old_q = self._active_session['queue']
                self._enqueue(old_q, {'type': 'finish', 'time': start_time, 'data': None})
                self._active_session = None

            self._next_session_id += 1
            sid = self._next_session_id
            q: asyncio.Queue = asyncio.Queue()
            self._enqueue(q, {'type': 'begin', 'time': start_time, 'data': None})
            for ts, chunk in self._pre_roll:
                self._enqueue(q, {'type': 'data', 'time': ts, 'data': chunk})
            self._pre_roll.clear()

            self._active_session = {
                'id': sid,
                'queue': q,
                'draining': False,
                'post_remaining': 0,
            }
            return q

    def finish_session(self, session_queue: Optional[asyncio.Queue]) -> None:
        """结束录音会话：进入 Post-roll 排空期以收齐驱动管线尾音，若流未运行则立即收尾。"""
        if session_queue is None:
            return
        with self._session_lock:
            session = self._active_session
            if session is None or session['queue'] is not session_queue or session['draining']:
                return
            if not self._running:
                self._enqueue(session_queue, {'type': 'finish', 'time': time.time(), 'data': None})
                self._active_session = None
            else:
                session['draining'] = True
                session['post_remaining'] = self.POST_ROLL_BLOCKS

    def cancel_session(self, session_queue: Optional[asyncio.Queue]) -> None:
        """取消录音会话（如短按），立刻丢弃当前会话状态，避免残留帧污染后续录音。"""
        if session_queue is None:
            return
        with self._session_lock:
            session = self._active_session
            if session is not None and session['queue'] is session_queue:
                self._active_session = None

    def _audio_callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info,
        status: sd.CallbackFlags
    ) -> None:
        """
        音频数据回调函数

        空闲时持续维护 Pre-roll 环形缓冲；录音中或 Post-roll 排空期按会话投递数据块。
        """
        now = time.time()
        chunk = indata.copy()

        with self._session_lock:
            session = self._active_session
            if session is None:
                self._pre_roll.append((now, chunk))
                return

            q = session['queue']
            self._enqueue(q, {
                'type': 'data',
                'time': now,
                'data': chunk,
            })

            if session['draining']:
                session['post_remaining'] -= 1
                if session['post_remaining'] <= 0:
                    self._enqueue(q, {'type': 'finish', 'time': now, 'data': None})
                    self._active_session = None

    def _on_stream_finished(self) -> None:
        """音频流结束回调"""
        if not threading.main_thread().is_alive():
            return
        if not self._running:
            return

        logger.info("音频流意外结束，正在尝试重启...")
        self.reopen()

    def start(self) -> Optional[sd.InputStream]:
        """
        启动音频流

        Returns:
            创建的音频输入流，如果失败返回 None
        """
        if self._running:
            logger.debug("音频流已在运行，跳过启动")
            return self.state.stream

        # 检测音频设备
        try:
            device = sd.query_devices(kind='input')
            self._channels = min(2, device['max_input_channels'])
            device_name = device.get('name', '未知设备')
            console.print(
                f'使用默认音频设备：[italic]{device_name}，声道数：{self._channels}',
                end='\n\n'
            )
            logger.info(f"找到音频设备: {device_name}, 声道数: {self._channels}")
        except UnicodeDecodeError:
            logger.warning("无法获取音频设备名称（编码问题）")
        except sd.PortAudioError:
            logger.error("未找到麦克风设备")
            input('按回车键退出')
            sys.exit(1)

        # 创建音频流
        try:
            stream = sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                blocksize=int(self.BLOCK_DURATION * self.SAMPLE_RATE),
                device=None,
                dtype="float32",
                channels=self._channels,
                callback=self._audio_callback,
                finished_callback=self._on_stream_finished,
            )
            stream.start()

            self.state.stream = stream
            self._running = True
            logger.debug(
                f"音频流已启动: 采样率={self.SAMPLE_RATE}, "
                f"块大小={int(self.BLOCK_DURATION * self.SAMPLE_RATE)}"
            )
            return stream

        except sd.PortAudioError as e:
            logger.error(f"创建音频流失败: {e}", exc_info=True)
            if '-9999' in str(e):
                console.print("""
[bold red]检测到麦克风被占用或权限异常（错误码 -9999）[/bold red]
请尝试以下解决方案：

  1. 设置 > 隐私和安全性 > 麦克风，将「允许桌面应用访问麦克风」打开
  2. 状态栏右下角音量图标 > 右键菜单 > 声音 > 麦克风的属性，关闭「允许应用程序独占控制该设备」
  3. 状态栏右下角音量图标 > 右键菜单 > 声音 > 麦克风的属性，关闭「增强效果」
""")
            return None
        except Exception as e:
            logger.error(f"创建音频流失败: {e}", exc_info=True)
            return None

    def stop(self) -> None:
        """停止音频流"""
        if not self._running:
            return

        self._running = False  # 标记为停止
        with self._session_lock:
            if self._active_session is not None:
                self._enqueue(self._active_session['queue'], {
                    'type': 'finish',
                    'time': time.time(),
                    'data': None,
                })
                self._active_session = None
            self._pre_roll.clear()

        if self.state.stream is not None:
            try:
                self.state.stream.close()
                logger.debug("音频流已停止")
            except Exception as e:
                logger.debug(f"停止音频流时发生错误: {e}")
            finally:
                self.state.stream = None

    def reopen(self) -> Optional[sd.InputStream]:
        """
        重新启动音频流

        Returns:
            新创建的音频输入流
        """
        logger.info("正在重启音频流...")

        # 停止旧流
        self.stop()

        # 重载 PortAudio，更新设备列表
        try:
            sd._terminate()
            sd._ffi.dlclose(sd._lib)
            sd._lib = sd._ffi.dlopen(sd._libname)
            sd._initialize()
        except Exception as e:
            logger.warning(f"重载 PortAudio 时发生警告: {e}")

        # 等待设备稳定
        time.sleep(0.1)

        # 启动新流
        return self.start()
