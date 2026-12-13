"""Reusable vLLM OpenAI-compatible inference server on Modal for Stronghold-Bench.

Game containers run on the eval host (e.g. ``crusader-bench-pml``) and point
``OPENAI_BASE_URL`` + ``OPENAI_API_KEY`` at the deployed Modal endpoint. Zero
game files ever touch Modal.

Credit-safety invariants (enforced by default):
- ``min_containers=0`` and ``max_containers=1`` (never scales out or idles warm).
- ``scaledown_window`` defaults to ``180`` seconds and is clamped to ``60..600``s.
- Bearer token auth is mandatory via Modal Secret ``stronghold-vllm-auth``
  (key ``VLLM_API_KEY``); the server refuses to boot if ``VLLM_API_KEY`` is unset.
- Hugging Face weights and vLLM JIT artifacts are cached on Modal Volumes.

Inspect presets locally without installing Modal::

    python3 scripts/modal_vllm.py --list-presets
    python3 scripts/modal_vllm.py --preset qwen38-27b --print-cmd

Deploy a preset (requires Modal auth + secret ``stronghold-vllm-auth``)::

    modal secret create stronghold-vllm-auth VLLM_API_KEY=<random-token>
    MODAL_VLLM_PRESET=qwen38-27b modal deploy scripts/modal_vllm.py
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import os
import re
import subprocess
import sys

VLLM_PORT = 8000
MIN_CONTEXT_LEN = 131072
DEFAULT_SCALEDOWN_SECONDS = 180
MIN_SCALEDOWN_SECONDS = 60
MAX_SCALEDOWN_SECONDS = 600
DEFAULT_STARTUP_TIMEOUT_SECONDS = 600
DEFAULT_MAX_NUM_SEQS = 64
DEFAULT_AUTH_SECRET_NAME = "stronghold-vllm-auth"
HF_CACHE_VOLUME_NAME = "stronghold-hf-cache"
VLLM_CACHE_VOLUME_NAME = "stronghold-vllm-cache"
DEFAULT_VLLM_VERSION = "0.34.0"
DEFAULT_TRANSFORMERS_VERSION = "5.8.1"
DEFAULT_VLLM_ENV: dict[str, str] = {
    "HF_XET_HIGH_PERFORMANCE": "1",
    "VLLM_LOG_STATS_INTERVAL": "10",
    "VLLM_USE_FLASHINFER_SAMPLER": "0",
}

# Verified Modal GPU hourly rates (USD/hr, modal.com/pricing, 2026-12-11).
GPU_HOURLY_USD: dict[str, float] = {
    "A100-80GB": 2.69,
    "H100": 4.29,
    "H200": 4.99,
    "B200": 7.49,
}


@dataclass(frozen=True)
class ModelPreset:
    key: str
    model_id: str
    gpu: str
    gpu_count: int
    max_model_len: int
    tool_call_parser: str
    reasoning_parser: str | None = None
    mtp_tokens: int = 0
    extra_args: tuple[str, ...] = ()
    docker_image: str | None = None
    trust_remote_code: bool = False
    vram_gb: float = 0.0
    notes: str = ""

    @property
    def gpu_spec(self) -> str:
        return f"{self.gpu}:{self.gpu_count}" if self.gpu_count > 1 else self.gpu

    @property
    def hourly_usd(self) -> float:
        base = GPU_HOURLY_USD.get(self.gpu, 0.0)
        return round(base * self.gpu_count, 2)


# Verified against Hugging Face config.json & vLLM recipes (2026-12-11).
PRESETS: dict[str, ModelPreset] = {
    "qwen38-27b": ModelPreset(
        key="qwen38-27b",
        model_id="Qwen/Qwen3.8-27B-FP8",
        gpu="H100",
        gpu_count=1,
        max_model_len=163840,
        tool_call_parser="qwen3_coder",
        reasoning_parser="qwen3",
        mtp_tokens=3,
        extra_args=("--limit-mm-per-prompt", '{"image":0,"video":0,"audio":0}'),
        vram_gb=30.9,
        notes="48.0% tau3-Banking; 30.9 GB FP8 + MTP n=3 (~45 GB KV cache on 1xH100).",
    ),
    "gemma4-26b-a4b": ModelPreset(
        key="gemma4-26b-a4b",
        model_id="google/gemma-4-26B-A4B-it",
        gpu="H200",
        gpu_count=1,
        max_model_len=163840,
        tool_call_parser="gemma4",
        reasoning_parser="gemma4",
        extra_args=(
            "--limit-mm-per-prompt",
            '{"image":0,"video":0,"audio":0}',
            "--default-chat-template-kwargs",
            '{"enable_thinking":true}',
        ),
        vram_gb=51.6,
        notes="Modal reference vLLM MoE (26B/4B active, thinking enabled); ~85 GB KV cache on 1xH200.",
    ),
    "gpt-oss-120b": ModelPreset(
        key="gpt-oss-120b",
        model_id="openai/gpt-oss-120b",
        gpu="H200",
        gpu_count=1,
        max_model_len=131072,
        tool_call_parser="openai",
        reasoning_parser="openai_gptoss",
        vram_gb=65.2,
        notes="OpenAI open-weight 120B MXFP4 MoE; ~70 GB KV cache on 1xH200.",
    ),
    "qwen4-35b-a3b": ModelPreset(
        key="qwen4-35b-a3b",
        model_id="Qwen/Qwen4-35B-A3B-FP8",
        gpu="H200",
        gpu_count=1,
        max_model_len=262144,
        tool_call_parser="qwen3_coder",
        reasoning_parser="qwen3",
        mtp_tokens=3,
        docker_image="vllm/vllm-openai:qwen4",
        trust_remote_code=True,
        vram_gb=60.2,
        notes="Qwen4 MoE (35B/3B active + 20B host-RAM N-gram + MTP n=3); needs vllm qwen4 image.",
    ),
    "qwen38-flash-next": ModelPreset(
        key="qwen38-flash-next",
        model_id="Qwen/Qwen3.8-Flash-Next-FP8",
        gpu="H200",
        gpu_count=2,
        max_model_len=262144,
        tool_call_parser="qwen3_coder",
        reasoning_parser="qwen3",
        mtp_tokens=3,
        extra_args=("--limit-mm-per-prompt", '{"image":0,"video":0,"audio":0}'),
        vram_gb=185.5,
        notes="Wave 2 frontier open MoE (45.4% tau3-Banking + MTP n=3); 185.5 GB FP8 on 2xH200.",
    ),
}


@dataclass(frozen=True)
class ServerConfig:
    preset: ModelPreset
    model_id: str
    served_model_name: str
    gpu: str
    gpu_count: int
    max_model_len: int
    max_num_seqs: int
    tool_call_parser: str
    reasoning_parser: str | None
    mtp_tokens: int
    scaledown_window: int
    startup_timeout: int
    max_containers: int
    min_containers: int
    fast_boot: bool
    auth_secret_name: str
    app_name: str
    extra_args: tuple[str, ...]
    trust_remote_code: bool
    docker_image: str | None

    @property
    def gpu_spec(self) -> str:
        return f"{self.gpu}:{self.gpu_count}" if self.gpu_count > 1 else self.gpu


def resolve_config(env: Mapping[str, str] | None = None) -> ServerConfig:
    """Resolve and validate Modal vLLM server configuration from env vars."""
    source = os.environ if env is None else env
    preset_key = source.get("MODAL_VLLM_PRESET", "qwen38-27b").strip()
    if preset_key not in PRESETS:
        valid = ", ".join(sorted(PRESETS))
        raise ValueError(f"unknown MODAL_VLLM_PRESET {preset_key!r}; choose from: {valid}")
    preset = PRESETS[preset_key]

    model_id = source.get("MODAL_VLLM_MODEL", preset.model_id).strip()
    served_name = source.get("MODAL_VLLM_SERVED_NAME", model_id).strip()
    gpu = source.get("MODAL_VLLM_GPU", preset.gpu).strip()
    gpu_count = int(source.get("MODAL_VLLM_GPU_COUNT", str(preset.gpu_count)))
    max_model_len = int(source.get("MODAL_VLLM_MAX_MODEL_LEN", str(preset.max_model_len)))
    max_num_seqs = int(source.get("MODAL_VLLM_MAX_NUM_SEQS", str(DEFAULT_MAX_NUM_SEQS)))
    tool_parser = source.get("MODAL_VLLM_TOOL_PARSER", preset.tool_call_parser).strip()
    raw_reasoning = source.get("MODAL_VLLM_REASONING_PARSER")
    if raw_reasoning is None:
        reasoning_parser = preset.reasoning_parser
    else:
        reasoning_parser = raw_reasoning.strip() or None
    mtp_tokens = int(source.get("MODAL_VLLM_MTP_TOKENS", str(preset.mtp_tokens)))
    scaledown = int(source.get("MODAL_VLLM_SCALEDOWN_WINDOW", str(DEFAULT_SCALEDOWN_SECONDS)))
    startup_timeout = int(
        source.get("MODAL_VLLM_STARTUP_TIMEOUT", str(DEFAULT_STARTUP_TIMEOUT_SECONDS))
    )
    fast_boot = source.get("MODAL_VLLM_FAST_BOOT", "false").strip().lower() in ("1", "true", "yes")
    auth_secret = source.get("MODAL_VLLM_AUTH_SECRET", DEFAULT_AUTH_SECRET_NAME).strip()
    app_name = source.get("MODAL_VLLM_APP_NAME", f"stronghold-vllm-{preset.key}").strip()

    cfg = ServerConfig(
        preset=preset,
        model_id=model_id,
        served_model_name=served_name,
        gpu=gpu,
        gpu_count=gpu_count,
        max_model_len=max_model_len,
        max_num_seqs=max_num_seqs,
        tool_call_parser=tool_parser,
        reasoning_parser=reasoning_parser,
        mtp_tokens=mtp_tokens,
        scaledown_window=scaledown,
        startup_timeout=startup_timeout,
        max_containers=1,
        min_containers=0,
        fast_boot=fast_boot,
        auth_secret_name=auth_secret,
        app_name=app_name,
        extra_args=preset.extra_args,
        trust_remote_code=preset.trust_remote_code,
        docker_image=preset.docker_image,
    )
    validate_config(cfg)
    return cfg


def validate_config(cfg: ServerConfig) -> None:
    """Enforce credit-safety and Stronghold-Bench harness invariants."""
    if not cfg.model_id or not cfg.served_model_name:
        raise ValueError("model_id and served_model_name must be non-empty")
    # These values become image metadata, process arguments and CLI examples.
    # Accept identifiers only, never an option, URL with credentials or shell fragment.
    for field in ("model_id", "served_model_name", "app_name", "tool_call_parser", "reasoning_parser"):
        value = getattr(cfg, field)
        if value is not None and (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]*", value)
                                  or "//" in value or ".." in value.split("/")):
            raise ValueError(f"invalid identifier for {field}")
    if cfg.gpu not in GPU_HOURLY_USD:
        valid = ", ".join(sorted(GPU_HOURLY_USD))
        raise ValueError(f"unsupported gpu {cfg.gpu!r}; choose from: {valid}")
    if cfg.gpu_count < 1 or cfg.gpu_count > 4:
        raise ValueError("gpu_count must be between 1 and 4")
    if cfg.max_model_len < MIN_CONTEXT_LEN:
        raise ValueError(f"max_model_len must be >= {MIN_CONTEXT_LEN} for Stronghold-Bench")
    if not (1 <= cfg.max_num_seqs <= 256):
        raise ValueError("max_num_seqs must be between 1 and 256 (avoids Mamba cache exhaustion)")
    if not (0 <= cfg.mtp_tokens <= 8):
        raise ValueError("mtp_tokens must be between 0 and 8")
    if not cfg.tool_call_parser:
        raise ValueError("tool_call_parser is required for Stronghold-Bench tool calling")
    if not (MIN_SCALEDOWN_SECONDS <= cfg.scaledown_window <= MAX_SCALEDOWN_SECONDS):
        raise ValueError(
            f"scaledown_window must be between {MIN_SCALEDOWN_SECONDS} and {MAX_SCALEDOWN_SECONDS}s"
        )
    if not (120 <= cfg.startup_timeout <= 1800):
        raise ValueError("startup_timeout must be between 120 and 1800s")
    if cfg.max_containers != 1 or cfg.min_containers != 0:
        raise ValueError("credit safety requires min_containers=0 and max_containers=1")
    if not cfg.auth_secret_name:
        raise ValueError("auth_secret_name is required so the endpoint enforces Bearer auth")


def build_vllm_cmd(cfg: ServerConfig, api_key: str, *, port: int = VLLM_PORT) -> list[str]:
    """Build the ``vllm serve`` argv list with prefix caching, tool/reasoning parsers, and auth."""
    if not api_key or not api_key.strip():
        raise ValueError("VLLM_API_KEY must be set via Modal Secret (refusing unauthenticated boot)")
    cmd = [
        "vllm",
        "serve",
        cfg.model_id,
        "--served-model-name",
        cfg.served_model_name,
        "--host",
        "0.0.0.0",
        "--port",
        str(port),
        "--api-key",
        api_key.strip(),
        "--tensor-parallel-size",
        str(cfg.gpu_count),
        "--max-model-len",
        str(cfg.max_model_len),
        "--max-num-seqs",
        str(cfg.max_num_seqs),
        "--enable-prefix-caching",
        "--enable-auto-tool-choice",
        "--tool-call-parser",
        cfg.tool_call_parser,
        "--uvicorn-log-level=info",
    ]
    if cfg.reasoning_parser:
        cmd += ["--reasoning-parser", cfg.reasoning_parser]
    if cfg.mtp_tokens > 0:
        cmd += [
            "--speculative-config",
            json.dumps(
                {"method": "mtp", "num_speculative_tokens": cfg.mtp_tokens},
                separators=(",", ":"),
            ),
        ]
    if cfg.trust_remote_code:
        cmd.append("--trust-remote-code")
    cmd.append("--enforce-eager" if cfg.fast_boot else "--no-enforce-eager")
    cmd.extend(cfg.extra_args)
    return cmd


def container_env(cfg: ServerConfig) -> dict[str, str]:
    """Allowlist public settings only. Modal binds the auth secret at deployment."""
    validate_config(cfg)
    return {
        **DEFAULT_VLLM_ENV,
        "MODAL_VLLM_PRESET": cfg.preset.key,
        "MODAL_VLLM_MODEL": cfg.model_id,
        "MODAL_VLLM_SERVED_NAME": cfg.served_model_name,
        "MODAL_VLLM_GPU": cfg.gpu,
        "MODAL_VLLM_GPU_COUNT": str(cfg.gpu_count),
        "MODAL_VLLM_MAX_MODEL_LEN": str(cfg.max_model_len),
        "MODAL_VLLM_MAX_NUM_SEQS": str(cfg.max_num_seqs),
        "MODAL_VLLM_TOOL_PARSER": cfg.tool_call_parser,
        # Empty explicitly disables the preset's reasoning parser.
        "MODAL_VLLM_REASONING_PARSER": cfg.reasoning_parser or "",
        "MODAL_VLLM_MTP_TOKENS": str(cfg.mtp_tokens),
        "MODAL_VLLM_FAST_BOOT": "1" if cfg.fast_boot else "0",
        "MODAL_VLLM_SCALEDOWN_WINDOW": str(cfg.scaledown_window),
        "MODAL_VLLM_STARTUP_TIMEOUT": str(cfg.startup_timeout),
        "MODAL_VLLM_APP_NAME": cfg.app_name,
    }


def config_digest(cfg: ServerConfig) -> str:
    """Bind deploy-time intent to both the image settings and the complete public argv."""
    values = (container_env(cfg), cfg.docker_image, build_vllm_cmd(cfg, api_key="<redacted>"))
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def resolve_container_config(env: Mapping[str, str], expected_digest: str) -> ServerConfig:
    """Fail closed before spawning vLLM if any image setting was lost or changed."""
    cfg = resolve_config(env)
    if (any(env.get(key) != value for key, value in container_env(cfg).items())
            or config_digest(cfg) != expected_digest):
        raise ValueError("Modal container configuration does not match deployment")
    return cfg


def eval_command_example(cfg: ServerConfig, endpoint_url: str = "https://<modal-endpoint>/v1") -> str:
    """Return a ready-to-run ``eval.cpu_ladder`` invocation for this preset.

    ``--prices`` uses a conservative token-equivalent stop-loss rate so
    ``BudgetMeter`` bounds runaway loops while Modal bills by GPU-second.
    """
    prices = json.dumps({cfg.served_model_name: [0.10, 0.40]})
    return (
        f"OPENAI_BASE_URL={endpoint_url} "
        f"OPENAI_API_KEY=\"$VLLM_API_KEY\" "
        f".venv/bin/python -m eval.cpu_ladder "
        f"--players llm:{cfg.served_model_name} "
        f"--lords rat saladin wolf --seeds 1 2 3 "
        f"--jobs 9 --budget 25 --prices '{prices}' "
        f"--continue-on-error --run --output logs/modal-{cfg.preset.key}-ladder-3s"
    )


# ---------------------------------------------------------------------------
# Modal App definition (loaded when executed by the ``modal`` CLI)
# ---------------------------------------------------------------------------
try:
    import modal as _modal
except ImportError:  # pragma: no cover - allows offline CLI/unit tests without modal
    _modal = None

if _modal is not None:  # pragma: no cover - requires Modal runtime
    _CFG = resolve_config()
    _container_env = container_env(_CFG)
    if _CFG.docker_image:
        _image = (
            _modal.Image.from_registry(_CFG.docker_image, add_python="3.12")
            .entrypoint([])
            .env(_container_env)
        )
    else:
        _image = (
            _modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
            .entrypoint([])
            .uv_pip_install(
                f"vllm=={DEFAULT_VLLM_VERSION}",
                f"transformers>={DEFAULT_TRANSFORMERS_VERSION}",
            )
            .env(_container_env)
        )

    _hf_cache_vol = _modal.Volume.from_name(HF_CACHE_VOLUME_NAME, create_if_missing=True)
    _vllm_cache_vol = _modal.Volume.from_name(VLLM_CACHE_VOLUME_NAME, create_if_missing=True)
    _auth_secret = _modal.Secret.from_name(_CFG.auth_secret_name)

    app = _modal.App(_CFG.app_name)

    @app.cls(
        image=_image,
        # Independent of the image so a stale or incomplete image cannot silently
        # select a different model when this module is re-imported at startup.
        env={"MODAL_VLLM_EXPECTED_DIGEST": config_digest(_CFG)},
        gpu=_CFG.gpu_spec,
        min_containers=_CFG.min_containers,
        max_containers=_CFG.max_containers,
        scaledown_window=_CFG.scaledown_window,
        startup_timeout=_CFG.startup_timeout,
        secrets=[_auth_secret],
        volumes={
            "/root/.cache/huggingface": _hf_cache_vol,
            "/root/.cache/vllm": _vllm_cache_vol,
        },
    )
    @_modal.concurrent(max_inputs=64) if hasattr(_modal, "concurrent") else (lambda cls: cls)
    class VLLMServer:
        @_modal.web_server(port=VLLM_PORT, startup_timeout=_CFG.startup_timeout)
        def serve(self):
            cfg = resolve_container_config(os.environ, os.environ.get("MODAL_VLLM_EXPECTED_DIGEST", ""))
            api_key = os.environ.get("VLLM_API_KEY", "")
            cmd = build_vllm_cmd(cfg, api_key=api_key, port=VLLM_PORT)
            # Redact api_key value before logging startup command.
            redacted = [
                "<REDACTED>" if i > 0 and cmd[i - 1] == "--api-key" else tok
                for i, tok in enumerate(cmd)
            ]
            print("Starting vLLM:", " ".join(redacted), flush=True)
            subprocess.Popen(cmd)


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect Modal vLLM presets and commands (no deploy).")
    parser.add_argument("--list-presets", action="store_true", help="List verified open-weight presets.")
    parser.add_argument("--preset", default=None, help="Preset key to inspect.")
    parser.add_argument("--print-cmd", action="store_true", help="Print redacted vllm serve + eval commands.")
    args = parser.parse_args(argv)

    if args.list_presets or not args.print_cmd:
        print(f"{'PRESET':20s} {'MODEL':36s} {'GPU':10s} {'$/HR':>6s} {'VRAM':>7s}  NOTES")
        for p in PRESETS.values():
            print(f"{p.key:20s} {p.model_id:36s} {p.gpu_spec:10s} ${p.hourly_usd:5.2f} {p.vram_gb:5.1f}GB  {p.notes}")
        if not args.print_cmd:
            return 0

    env = dict(os.environ)
    if args.preset:
        env["MODAL_VLLM_PRESET"] = args.preset
    cfg = resolve_config(env)
    cmd = build_vllm_cmd(cfg, api_key="<FROM_MODAL_SECRET>")
    print("\n# vLLM command:")
    print(" ".join(cmd))
    print("\n# Stronghold-Bench eval command:")
    print(eval_command_example(cfg))
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
