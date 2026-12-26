#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""LLM model interface — OpenAI-compatible HTTP API (remote inference)."""
import os
from typing import List, Optional

try:
    from openai import OpenAI
except ImportError:  # legacy openai package fallback
    OpenAI = None
    import openai as _legacy_openai


class LLMModel:
    """LLM wrapper using an OpenAI-compatible chat completions API.

    Works with OpenAI, Azure OpenAI (via base_url), DeepSeek, DashScope
    compatible endpoints, local llama.cpp servers, LiteLLM proxies, etc.
    """

    def __init__(
        self,
        model_name: str,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        max_model_len: int = 8192,
        timeout: float = 120.0,
        max_retries: int = 2,
    ):
        self.model_name = model_name
        self.max_model_len = max_model_len

        resolved_key = (
            api_key if api_key not in (None, "") else os.environ.get("OPENAI_API_KEY")
        )
        if not resolved_key:
            raise ValueError(
                "LLM API key missing: set llm.api_key in the config file, or export OPENAI_API_KEY."
            )

        resolved_base = (
            base_url if base_url not in (None, "") else os.environ.get("OPENAI_BASE_URL")
        )

        print(f"Initializing remote LLM API, model: {model_name}")
        if resolved_base:
            print(f"API base URL: {resolved_base}")
        print(f"Request timeout: {timeout}s | max context (info): {max_model_len}")

        self._timeout = float(timeout)
        self._max_retries = int(max_retries)
        self._legacy_mode = OpenAI is None
        if self._legacy_mode:
            _legacy_openai.api_key = resolved_key
            if resolved_base:
                _legacy_openai.api_base = resolved_base
            _legacy_openai.timeout = self._timeout
            self.client = _legacy_openai
        else:
            client_kwargs = {
                "api_key": resolved_key,
                "timeout": timeout,
                "max_retries": max_retries,
            }
            if resolved_base:
                client_kwargs["base_url"] = resolved_base
            self.client = OpenAI(**client_kwargs)
        print("✓ LLM API client ready")

    def generate(
        self,
        prompt: str,
        batch_size: int = 1,
        temperature: float = 0.8,
        max_length: int = 512,
        top_p: float = 0.95,
        top_k: int = -1,
        stop: List[str] = None,
    ) -> List[str]:
        """Generate one or more completions for a single prompt (``n=batch_size``).

        On API errors (timeout, rate limit, connection failure, etc.) the method
        retries up to ``self._max_retries`` times and then returns an empty list
        so the caller can treat this generation as a failure and continue.
        """
        import time

        kwargs = {
            "model": self.model_name,
            "messages": [{"role": "user", "content": prompt}],
            "n": max(1, batch_size),
            "temperature": temperature,
            "max_tokens": max_length,
            "top_p": top_p,
        }
        if stop:
            kwargs["stop"] = stop

        last_exc = None
        for attempt in range(self._max_retries + 1):
            try:
                if self._legacy_mode:
                    completion = self.client.ChatCompletion.create(**kwargs)
                else:
                    completion = self.client.chat.completions.create(**kwargs)

                results: List[str] = []
                for choice in completion.choices:
                    msg = choice.message
                    text = (msg.content or "").strip() if msg else ""
                    if text:
                        results.append(text)
                return results
            except Exception as exc:  # noqa: BLE001 — we deliberately swallow all API errors
                last_exc = exc
                if attempt < self._max_retries:
                    wait = 2 ** attempt
                    print(
                        f"[LLM] API call failed ({type(exc).__name__}: {exc}); "
                        f"retrying in {wait}s (attempt {attempt + 1}/{self._max_retries + 1})"
                    )
                    time.sleep(wait)
                else:
                    print(
                        f"[LLM] API call failed after {self._max_retries + 1} attempts: "
                        f"{type(exc).__name__}: {exc}; returning empty result"
                    )

        # All retries exhausted — surface the last error message and return empty.
        if last_exc is not None:
            print(f"[LLM] giving up: {type(last_exc).__name__}: {last_exc}")
        return []

    def generate_batch(
        self,
        prompts: List[str],
        temperature: float = 0.8,
        max_length: int = 512,
        top_p: float = 0.95,
        top_k: int = -1,
        stop: List[str] = None,
    ) -> List[List[str]]:
        """One completion per prompt (sequential HTTP calls)."""
        results: List[List[str]] = []
        for p in prompts:
            one = self.generate(
                p,
                batch_size=1,
                temperature=temperature,
                max_length=max_length,
                top_p=top_p,
                top_k=top_k,
                stop=stop,
            )
            results.append(one)
        return results


def make_llm_model(
    model_name: str,
    device: str = None,
    max_length: int = 8192,
    tensor_parallel_size: int = 1,
    gpu_memory_utilization: float = 0.9,
    api_base_url: str = None,
    api_key: str = None,
    request_timeout: float = 120.0,
    max_retries: int = 2,
    **kwargs,
) -> LLMModel:
    """Create an LLM client for remote API inference.

    Legacy arguments ``device``, ``tensor_parallel_size``, and
    ``gpu_memory_utilization`` are ignored (kept for call-site compatibility).

    Config / environment:
        - ``api_key`` or ``OPENAI_API_KEY``
        - ``api_base_url`` or ``OPENAI_BASE_URL`` (optional; default is vendor default)
    """
    kwargs.pop("trust_remote_code", None)
    kwargs.pop("dtype", None)
    if kwargs:
        unknown = ", ".join(sorted(kwargs.keys()))
        print(f"Note: ignoring unused LLM kwargs: {unknown}")

    if device or tensor_parallel_size != 1 or gpu_memory_utilization != 0.9:
        print(
            "Note: remote API mode ignores device / tensor_parallel_size / "
            "gpu_memory_utilization when they differ from defaults."
        )

    return LLMModel(
        model_name=model_name,
        base_url=api_base_url,
        api_key=api_key,
        max_model_len=max_length,
        timeout=float(request_timeout),
        max_retries=int(max_retries),
    )
