"""Depth-one host tool. Share one instance and the parent meter across a run."""
import json
from threading import Lock


class SubLLM:
    def __init__(self, client, model, *, meter, sub_model=None, max_sub_llm_calls=32):
        if meter is None:
            raise ValueError("llm_query requires a budget meter")
        self.client = client
        self.model = model if sub_model is None else sub_model
        self.meter = meter
        self.max_sub_llm_calls = max_sub_llm_calls
        self.sub_llm_calls = 0
        self.sub_llm_prompt_tokens = 0
        self.sub_llm_completion_tokens = 0
        self.sub_llm_cost = 0.0
        self._lock = Lock()

    def llm_query(self, prompt, *, max_output_tokens=1024):
        if not isinstance(prompt, str) or len(prompt) > 32_000:
            raise ValueError("prompt must be a string of at most 32,000 characters")
        if type(max_output_tokens) is not int:
            raise ValueError("max_output_tokens must be an integer")
        tokens = max(1, min(max_output_tokens, 4096))
        messages = [{"role": "user", "content": prompt}]
        # Allow one token per UTF-8 byte plus chat framing, even for dense input.
        size = len(json.dumps(messages, ensure_ascii=False).encode("utf-8"))
        with self._lock:
            if self.sub_llm_calls >= self.max_sub_llm_calls:
                raise ValueError("max_sub_llm_calls exceeded")
            reserved = self.meter.reserve(self.model, size + 4096 + 24, tokens)
            self.sub_llm_calls += 1

        # Unknown usage (including transport failure) keeps the entire reservation.
        billing = {"cost": reserved}
        prompt_tokens = completion_tokens = 0
        try:
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=None, max_completion_tokens=tokens)
            usage = getattr(response, "usage", None)
            counts = getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None)
            if all(type(n) is int and n >= 0 for n in counts) and counts[0]:
                extra = getattr(usage, "model_extra", None) or {}
                details = getattr(usage, "prompt_tokens_details", None) or extra.get("prompt_tokens_details")
                cached = (details.get("cached_tokens") if isinstance(details, dict)
                          else getattr(details, "cached_tokens", None))
                cost = getattr(usage, "cost", None)
                billing = dict(cost=extra.get("cost") if cost is None else cost,
                               generation_id=getattr(response, "id", None),
                               cached_tokens=cached, is_byok=extra.get("is_byok"))
                prompt_tokens, completion_tokens = counts
            choices = getattr(response, "choices", None)
            content = getattr(choices[0].message, "content", None) if choices else None
            if not isinstance(content, str):
                raise ValueError("llm_query returned no text")
            return content
        finally:
            charge = self.meter.record_actual(self.model, prompt_tokens, completion_tokens,
                                              reserved_charge=reserved, **billing)
            with self._lock:
                self.sub_llm_prompt_tokens += prompt_tokens
                self.sub_llm_completion_tokens += completion_tokens
                self.sub_llm_cost += float(charge)
