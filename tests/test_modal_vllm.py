"""Offline unit tests for scripts/modal_vllm.py (no Modal deploy or network)."""
from __future__ import annotations

import json
import pytest

from scripts import modal_vllm as mv


def test_all_presets_resolve_and_validate():
    for key, preset in mv.PRESETS.items():
        cfg = mv.resolve_config({"MODAL_VLLM_PRESET": key})
        assert cfg.model_id == preset.model_id
        assert cfg.max_model_len >= mv.MIN_CONTEXT_LEN
        assert cfg.max_containers == 1
        assert cfg.min_containers == 0
        assert mv.MIN_SCALEDOWN_SECONDS <= cfg.scaledown_window <= mv.MAX_SCALEDOWN_SECONDS
        assert cfg.tool_call_parser
        assert preset.hourly_usd > 0


def test_build_vllm_cmd_enforces_prefix_caching_parsers_and_auth():
    cfg = mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b"})
    cmd = mv.build_vllm_cmd(cfg, api_key="test-secret-token")
    assert cmd[:3] == ["vllm", "serve", "Qwen/Qwen3.8-27B-FP8"]
    assert "--enable-prefix-caching" in cmd
    assert "--enable-auto-tool-choice" in cmd
    assert cmd[cmd.index("--tool-call-parser") + 1] == "qwen3_coder"
    assert cmd[cmd.index("--reasoning-parser") + 1] == "qwen3"
    assert cmd[cmd.index("--max-model-len") + 1] == "163840"
    assert cmd[cmd.index("--max-num-seqs") + 1] == "64"
    assert cmd[cmd.index("--api-key") + 1] == "test-secret-token"
    assert cmd[cmd.index("--speculative-config") + 1] == '{"method":"mtp","num_speculative_tokens":3}'
    assert "--no-enforce-eager" in cmd


def test_startup_fixes_and_mtp_per_preset():
    assert mv.DEFAULT_VLLM_ENV["VLLM_USE_FLASHINFER_SAMPLER"] == "0"
    assert mv.DEFAULT_STARTUP_TIMEOUT_SECONDS == 600
    assert mv.DEFAULT_MAX_NUM_SEQS == 64

    # Presets with verified built-in MTP heads emit --speculative-config; others omit it.
    for key in ("qwen38-27b", "qwen4-35b-a3b", "qwen38-flash-next"):
        cfg = mv.resolve_config({"MODAL_VLLM_PRESET": key})
        assert cfg.mtp_tokens == 3
        assert cfg.startup_timeout == 600
        assert cfg.max_num_seqs == 64
        cmd = mv.build_vllm_cmd(cfg, api_key="tok")
        assert "--speculative-config" in cmd

    for key in ("gemma4-26b-a4b", "gpt-oss-120b"):
        cfg = mv.resolve_config({"MODAL_VLLM_PRESET": key})
        assert cfg.mtp_tokens == 0
        cmd = mv.build_vllm_cmd(cfg, api_key="tok")
        assert "--speculative-config" not in cmd

    # 262k/1M-native presets default to 163840/262144 headroom; gpt-oss-120b stays at 131072.
    for key in ("qwen38-27b", "gemma4-26b-a4b"):
        assert mv.resolve_config({"MODAL_VLLM_PRESET": key}).max_model_len == 163840
    for key in ("qwen4-35b-a3b", "qwen38-flash-next"):
        assert mv.resolve_config({"MODAL_VLLM_PRESET": key}).max_model_len == 262144
    assert mv.resolve_config({"MODAL_VLLM_PRESET": "gpt-oss-120b"}).max_model_len == 131072

    # Gemma-4 enables thinking in its chat template kwargs.
    g4_cmd = mv.build_vllm_cmd(mv.resolve_config({"MODAL_VLLM_PRESET": "gemma4-26b-a4b"}), api_key="tok")
    assert g4_cmd[g4_cmd.index("--default-chat-template-kwargs") + 1] == '{"enable_thinking":true}'

    # Remote container env propagates MODAL_VLLM_PRESET so non-default presets boot identically.
    q4_cfg = mv.resolve_config({"MODAL_VLLM_PRESET": "qwen4-35b-a3b"})
    cenv = mv.container_env(q4_cfg)
    assert cenv["MODAL_VLLM_PRESET"] == "qwen4-35b-a3b"
    assert cenv["VLLM_USE_FLASHINFER_SAMPLER"] == "0"

    # Env override can disable MTP explicitly.
    cfg_no_mtp = mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_MTP_TOKENS": "0"})
    assert "--speculative-config" not in mv.build_vllm_cmd(cfg_no_mtp, api_key="tok")


def test_build_vllm_cmd_rejects_empty_api_key():
    cfg = mv.resolve_config({"MODAL_VLLM_PRESET": "gpt-oss-120b"})
    with pytest.raises(ValueError, match="VLLM_API_KEY"):
        mv.build_vllm_cmd(cfg, api_key="")
    with pytest.raises(ValueError, match="VLLM_API_KEY"):
        mv.build_vllm_cmd(cfg, api_key="   ")


def test_credit_safety_and_context_bounds():
    with pytest.raises(ValueError, match="scaledown_window"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_SCALEDOWN_WINDOW": "3600"})
    with pytest.raises(ValueError, match="scaledown_window"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_SCALEDOWN_WINDOW": "10"})
    with pytest.raises(ValueError, match="max_model_len"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_MAX_MODEL_LEN": "32768"})
    with pytest.raises(ValueError, match="unsupported gpu"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_GPU": "T4"})
    with pytest.raises(ValueError, match="unknown MODAL_VLLM_PRESET"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "nonexistent"})
    with pytest.raises(ValueError, match="max_num_seqs"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_MAX_NUM_SEQS": "1024"})
    with pytest.raises(ValueError, match="startup_timeout"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_STARTUP_TIMEOUT": "30"})
    with pytest.raises(ValueError, match="mtp_tokens"):
        mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-27b", "MODAL_VLLM_MTP_TOKENS": "16"})


def test_fast_boot_and_multi_gpu_preset():
    cfg = mv.resolve_config({"MODAL_VLLM_PRESET": "qwen38-flash-next", "MODAL_VLLM_FAST_BOOT": "true"})
    assert cfg.gpu_spec == "H200:2"
    cmd = mv.build_vllm_cmd(cfg, api_key="tok")
    assert cmd[cmd.index("--tensor-parallel-size") + 1] == "2"
    assert "--enforce-eager" in cmd


def test_eval_command_example_includes_explicit_budget_and_prices():
    cfg = mv.resolve_config({"MODAL_VLLM_PRESET": "gemma4-26b-a4b"})
    example = mv.eval_command_example(cfg, endpoint_url="https://example.modal.run/v1")
    assert "OPENAI_BASE_URL=https://example.modal.run/v1" in example
    assert "--budget 25" in example
    assert "--prices" in example
    assert f"llm:{cfg.served_model_name}" in example
    # Verify prices JSON parses cleanly
    raw_prices = example.split("--prices '", 1)[1].split("'", 1)[0]
    parsed = json.loads(raw_prices)
    assert cfg.served_model_name in parsed


def test_cli_list_and_print_cmd(capsys):
    assert mv._cli(["--list-presets"]) == 0
    out = capsys.readouterr().out
    assert "qwen38-27b" in out
    assert "gpt-oss-120b" in out
    assert mv._cli(["--preset", "qwen38-27b", "--print-cmd"]) == 0
    out2 = capsys.readouterr().out
    assert "vllm serve Qwen/Qwen3.8-27B-FP8" in out2
    assert "<FROM_MODAL_SECRET>" in out2
