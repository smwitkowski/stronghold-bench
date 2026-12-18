"""Depth-one host tool. Share one instance and the parent meter across a run."""
from decimal import Decimal, InvalidOperation
import json
from threading import Lock

from .runtime import MeterError

IO_TIMEOUT = 25.0  # below the 60s RPC deadline, even for one bridge reconnect


def billing_usage(response, reserved, failure):
    """Normalize both REPL request types before settling exactly once."""
    usage = getattr(response, "usage", None)
    extra = getattr(usage, "model_extra", None)
    extra = extra if isinstance(extra, dict) else {}
    prompt = getattr(usage, "prompt_tokens", None)
    completion = getattr(usage, "completion_tokens", None)
    valid = type(prompt) is int and prompt > 0 and type(completion) is int and completion >= 0
    if not valid:
        prompt = completion = 0
    details = getattr(usage, "prompt_tokens_details", None) or extra.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else getattr(details, "cached_tokens", None)
    cached = min(prompt, cached) if type(cached) is int and cached > 0 else 0
    cost = getattr(usage, "cost", None)
    if cost is None:
        cost = extra.get("cost")
    try:
        amount = Decimal(str(cost))
        if not amount.is_finite() or amount < 0:
            cost = None
    except InvalidOperation:
        cost = None
    byok = extra.get("is_byok")
    status = getattr(failure, "status_code", None)
    billing = dict(cost=cost, reserved_charge=reserved, cached_tokens=cached,
                   generation_id=getattr(response, "id", None), is_byok=byok)
    if status in (400, 401, 402, 403, 404, 405, 413, 415, 422, 429):
        billing["cost_basis"] = "rejected"
    elif not valid and (cost is None or byok):
        billing["cost_basis"] = "uncertain"
    return prompt, completion, billing


class SubLLM:
    def __init__(self, client, model, *, meter, sub_model=None, max_sub_llm_calls=32, timeout=IO_TIMEOUT):
        if meter is None:
            raise ValueError("llm_query requires a budget meter")
        self.timeout = min(timeout, IO_TIMEOUT)
        self.client = client
        self.model = model if sub_model is None else sub_model
        self.meter = meter
        self.max_sub_llm_calls = max_sub_llm_calls
        self.sub_llm_calls = 0
        self.sub_llm_prompt_tokens = 0
        self.sub_llm_completion_tokens = 0
        self.sub_llm_cached_tokens = 0
        self.sub_llm_cost = 0.0
        self._lock = Lock()

    def llm_query(self, prompt, *, max_output_tokens=1024, context=None):
        if not isinstance(prompt, str) or len(prompt) > 32_000:
            raise ValueError("prompt must be a string of at most 32,000 characters")
        if type(max_output_tokens) is not int:
            raise ValueError("max_output_tokens must be an integer")
        tokens = max(1, min(max_output_tokens, 4096))
        messages = [{"role": "user", "content": prompt}]
        # Allow one token per UTF-8 byte plus chat framing, even for dense input.
        size = len(json.dumps(messages, ensure_ascii=False).encode("utf-8"))
        context = context or {}
        with self._lock:
            if self.sub_llm_calls >= self.max_sub_llm_calls:
                raise ValueError("max_sub_llm_calls exceeded")
            try:
                reserved = self.meter.reserve(self.model, size + 4096 + 24, tokens, **context)
            except Exception as exc:
                raise MeterError(str(exc)) from exc
            self.sub_llm_calls += 1

        response = failure = None
        try:
            response = self.client.chat.completions.create(
                model=self.model, messages=messages, tools=None, max_completion_tokens=tokens, timeout=self.timeout)
        except Exception as exc:
            failure = exc
            raise
        finally:
            try:
                prompt_tokens, completion_tokens, billing = billing_usage(response, reserved, failure)
                charge = self.meter.record_actual(self.model, prompt_tokens, completion_tokens, **billing, **context)
                with self._lock:
                    self.sub_llm_prompt_tokens += prompt_tokens
                    self.sub_llm_completion_tokens += completion_tokens
                    self.sub_llm_cached_tokens += billing["cached_tokens"]
                    self.sub_llm_cost += float(charge)
            except Exception as exc:
                raise MeterError("subcall settlement failed") from exc
        choices = getattr(response, "choices", None)
        content = getattr(choices[0].message, "content", None) if choices else None
        if not isinstance(content, str):
            raise ValueError("llm_query returned no text")
        return content
