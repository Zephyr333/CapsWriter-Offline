"""
LLM Typing 输出模式

直接打字输出，根据 paste 参数或 Config.paste 选择：
- paste=True: 等流式输出完成后一次性粘贴
- paste=False: 实时流式 write，每个字都打出来
"""
import keyboard

from config_client import ClientConfig as Config
from core.tools.asyncio_to_thread import to_thread
from core.client.output.text_output import TextOutput


async def handle_typing_mode(handler, text: str, paste: bool = None, matched_hotwords=None, role_config=None, content=None) -> tuple:
    """打字输出模式"""
    from .llm_error_handler import handle_llm_error
    # 如果没传，则现场检测一次（兼容性）
    if not role_config or content is None:
        role_config, content = handler.detect_role(text)
    
    output = handler.app.output
    if not role_config:
        result_text = TextOutput.strip_punc(text)
        await output.output(result_text, paste)
        return (result_text, 0, 0.0)

    handler.monitor.reset()
    waiter = output.waiter
    epoch = await waiter.begin() if waiter else None
    target = waiter.target if waiter else None
    # 已有输入框时保留原来的流式打字。无焦点时让模型继续生成，完整结果仅提交一次。
    stream = not paste and (not waiter or (target and not waiter.deferred))
    written, remaining = [], []

    def write(part):
        if handler.monitor.should_stop():
            return
        if remaining or (waiter and not waiter.stream_allowed(epoch, target)):
            remaining.append(part)
            return
        keyboard.write(part)
        written.append(part)

    try:
        if stream:
            result, tokens, seconds = await _process_streaming(
                handler, role_config, content, matched_hotwords, write
            )
        else:
            polished, tokens, seconds = await to_thread(
                handler.process, role_config, content, matched_hotwords, None
            )
            result = TextOutput.strip_punc(polished or content)
    except Exception as e:
        # 已经输出的流式前缀不能因异常再次发送。
        result, _ = handle_llm_error(e, content, role_config.name or "LLM")
        result = TextOutput.strip_punc(result)
        tokens, seconds = 0, 0.0

    if handler.monitor.should_stop():
        if waiter:
            waiter.cancel()
        return ("".join(written), 0, 0.0)
    if written:
        if waiter and remaining:
            waiter.keep_remainder(epoch, "".join(remaining))
        elif waiter:
            waiter.end_stream(epoch, target)
    elif waiter:
        await waiter.finish(result, epoch)
    else:
        await output.output(result, paste)
    return (result, tokens, seconds)


async def _process_streaming(handler, role_config, content, matched_hotwords, write) -> tuple:
    """处理流式打字模式：边生成边模拟按键打字"""
    chunks = []
    pending_buffer = ""

    def stream_write_chunk(chunk: str):
        nonlocal pending_buffer
        if not chunk: return
        chunks.append(chunk)

        full_current = pending_buffer + chunk
        content_to_write = full_current
        trailing = ""
        
        # 从右向左寻找第一个非 trash 字符
        for i in range(len(full_current) - 1, -1, -1):
            char = full_current[i]
            if char == '\n' or char in Config.trash_punc:
                continue
            else:
                content_to_write = full_current[:i+1]
                trailing = full_current[i+1:]
                break
        else:
            content_to_write = ""
            trailing = full_current

        if content_to_write:
            write(content_to_write)
            pending_buffer = trailing
        else:
            pending_buffer = trailing

    # 执行流式处理
    polished_text, token_count, gen_time = await to_thread(
        handler.process, role_config, content, matched_hotwords, stream_write_chunk
    )

    # 阻塞，直到正常结束，或用户按下 ESC
    if handler.monitor.should_stop():
        final_text = TextOutput.strip_punc(''.join(chunks) or content)
        return (final_text, 0, 0.0)

    # 如果模型没有任何输出，直接打出原文字
    if not chunks:
        final_text = TextOutput.strip_punc(content)
        write(final_text)
        return (final_text, 0, 0.0)
    
    # 如果 LLM 只输出标点，会被拦截，就要做补偿输出
    full_output = ''.join(chunks).strip()
    if len(full_output) == 1 and full_output in Config.trash_punc:
        write(full_output)
    
    return (TextOutput.strip_punc(polished_text), token_count, gen_time)
