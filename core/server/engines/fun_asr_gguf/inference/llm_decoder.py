import time
import re
import ctypes
import numpy as np
from typing import Optional

from . import llama, logger
from .schema import LLMDecodeResult
from .display import DisplayReporter
from ...zh_en_filter import build_llama_zh_en_ban_mask, apply_ban_mask_to_logits

class LLMDecoder:
    """组件：负责 LLM 推理循环与熔断机制"""
    def __init__(self, models):
        self.models = models
        self.stop_tokens = [151643, 151645]
        self._zh_en_ban_mask: Optional[np.ndarray] = None

    def get_zh_en_ban_mask(self) -> np.ndarray:
        """懒加载并缓存仅限中英文的词表屏蔽掩码。"""
        if self._zh_en_ban_mask is None:
            t0 = time.perf_counter()
            self._zh_en_ban_mask = build_llama_zh_en_ban_mask(
                llama,
                self.models.vocab,
                protected_token_ids=(self.models.eos_token, *self.stop_tokens),
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000
            banned_cnt = int(np.count_nonzero(self._zh_en_ban_mask))
            total_cnt = int(self._zh_en_ban_mask.shape[0])
            logger.info(
                f"[FunASR] 已初始化 zh_en 词表屏蔽掩码：屏蔽 {banned_cnt}/{total_cnt} tokens ({elapsed_ms:.1f}ms)"
            )
        return self._zh_en_ban_mask

    def decode(
        self,
        full_embd: np.ndarray,
        n_input_tokens: int,
        n_predict: int,
        stream_output: bool = False,
        reporter: Optional[DisplayReporter] = None,
        temperature: float = 0.0,
        top_p: float = 1.0,
        top_k: int = 50,
        restrict_zh_en: bool = False,
    ) -> LLMDecodeResult:
        res = LLMDecodeResult()
        t_inject_start = time.perf_counter()
        
        # 1. Inject (Context & Embeddings)
        self.models.ctx.clear_kv_cache()
        batch_embd = llama.LlamaBatch(n_input_tokens, full_embd.shape[1], 1)
        batch_embd.set_embd(full_embd)
        batch_embd.struct.token = ctypes.cast(None, ctypes.POINTER(llama.llama_token))
        
        if self.models.ctx.decode(batch_embd) != 0: 
            raise RuntimeError("Decode failed")
            
        res.t_inject = time.perf_counter() - t_inject_start

        # 2. Generation Loop
        t_gen_start = time.perf_counter()
        asr_decoder = llama.ASRStreamDecoder(self.models.vocab, reporter if stream_output else None)
        seed = int(np.random.randint(0, 2**31 - 1))
        
        ban_mask = self.get_zh_en_ban_mask() if restrict_zh_en else None
        with llama.LlamaSampler(temperature=temperature, top_k=top_k, top_p=top_p, min_p=0.05, seed=seed) as smpl:
            for _ in range(n_predict):
                if ban_mask is not None:
                    apply_ban_mask_to_logits(self.models.ctx, ban_mask)
                token_id = smpl.sample(self.models.ctx, -1)
                
                if self.models.ctx.decode_token(token_id) != 0: 
                    break
                    
                if token_id == self.models.eos_token or token_id in self.stop_tokens: 
                    break
                
                asr_decoder.push(token_id)
                
                # 熔断性检查
                if len(asr_decoder.tokens) >= 30:
                    # 长期重复熔断
                    if len(set(asr_decoder.tokens[-30:])) <= 3:
                        res.is_aborted = True
                        break
                    # 30个token无标点熔断
                    if len(asr_decoder.tokens) == 30 and not re.search(r'[，。？！、；：,\.?!;:]', asr_decoder.generated_text):
                        res.is_aborted = True
                        break
        
        asr_decoder.flush()
        res.text = asr_decoder.generated_text
        res.n_gen = asr_decoder.tokens_generated
        res.t_gen = time.perf_counter() - t_gen_start
        
        return res
