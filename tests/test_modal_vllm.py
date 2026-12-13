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


@pytest.mark.parametrize("key", mv.PRESETS)
def test_stock_container_boot_matches_deploy(key):
    cfg = mv.resolve_config({"MODAL_VLLM_PRESET": key})
    env = mv.container_env(cfg)
    remote = mv.resolve_container_config(env, mv.config_digest(cfg))
    assert remote == cfg
    assert mv.build_vllm_cmd(remote, "fixture") == mv.build_vllm_cmd(cfg, "fixture")


def test_container_round_trip_only_public_overrides():
    cfg = mv.resolve_config({
        "MODAL_VLLM_PRESET": "gpt-oss-120b",
        "MODAL_VLLM_MODEL": "openai/gpt-oss-20b",
        "MODAL_VLLM_SERVED_NAME": "oss-20b",
        "MODAL_VLLM_TOOL_PARSER": "custom_parser",
        "MODAL_VLLM_REASONING_PARSER": "",
        "MODAL_VLLM_GPU": "H100",
        "MODAL_VLLM_GPU_COUNT": "2",
        "MODAL_VLLM_MAX_MODEL_LEN": "150000",
        "MODAL_VLLM_MAX_NUM_SEQS": "16",
        "MODAL_VLLM_FAST_BOOT": "true",
        "MODAL_VLLM_SCALEDOWN_WINDOW": "90",
        "MODAL_VLLM_STARTUP_TIMEOUT": "900",
        "MODAL_VLLM_APP_NAME": "test-override",
        "MODAL_VLLM_AUTH_SECRET": "private-selector",
        "MODAL_VLLM_UNKNOWN": "private-field",
        "VLLM_API_KEY": "private-key",
    })
    env = mv.container_env(cfg)
    assert "private" not in json.dumps(env)
    assert "MODAL_VLLM_AUTH_SECRET" not in env
    remote = mv.resolve_container_config(env, mv.config_digest(cfg))
    assert remote.gpu_spec == "H100:2"
    assert (remote.scaledown_window, remote.startup_timeout, remote.app_name) == (90, 900, "test-override")
    cmd = mv.build_vllm_cmd(remote, "fixture")
    assert cmd == [
        "vllm", "serve", "openai/gpt-oss-20b", "--served-model-name", "oss-20b",
        "--host", "0.0.0.0", "--port", "8000", "--api-key", "fixture",
        "--tensor-parallel-size", "2", "--max-model-len", "150000", "--max-num-seqs", "16",
        "--enable-prefix-caching", "--enable-auto-tool-choice", "--tool-call-parser", "custom_parser",
        "--uvicorn-log-level=info", "--enforce-eager",
    ]


def test_container_round_trip_explicit_zero_mtp_and_reasoning_override():
    cfg = mv.resolve_config({"MODAL_VLLM_PRESET": "qwen4-35b-a3b", "MODAL_VLLM_MTP_TOKENS": "0",
                             "MODAL_VLLM_REASONING_PARSER": "other_parser"})
    remote = mv.resolve_container_config(mv.container_env(cfg), mv.config_digest(cfg))
    assert remote == cfg
    assert "--speculative-config" not in mv.build_vllm_cmd(remote, "fixture")


def test_container_rejects_incomplete_or_stale_image_and_missing_digest():
    preset = {"MODAL_VLLM_PRESET": "gpt-oss-120b"}
    cfg = mv.resolve_config({**preset, "MODAL_VLLM_MODEL": "openai/gpt-oss-20b"})
    digest = mv.config_digest(cfg)
    env = mv.container_env(cfg)
    assert env["MODAL_VLLM_SERVED_NAME"] == "openai/gpt-oss-20b"
    for key in env:
        with pytest.raises(ValueError, match="does not match"):
            mv.resolve_container_config({k: v for k, v in env.items() if k != key}, digest)
    with pytest.raises(ValueError, match="does not match"):
        mv.resolve_container_config(mv.container_env(mv.resolve_config(preset)), digest)
    with pytest.raises(ValueError, match="does not match"):
        mv.resolve_container_config(env, "")


@pytest.mark.parametrize(("key", "value"), [
    ("MODEL", "https://user:password@host/model"), ("SERVED_NAME", "model'; echo"),
    ("MODEL", "https://host/model"), ("MODEL", "org/../model"),
    ("TOOL_PARSER", "--api-key"), ("REASONING_PARSER", "parser\nEXTRA=1"),
])
def test_container_rejects_unsafe_identifiers(key, value):
    with pytest.raises(ValueError, match="invalid identifier"):
        mv.resolve_config({"MODAL_VLLM_" + key: value})


def deploy(monkeypatch, deploy_env):
    """Simulate `modal deploy`: import the module under a fake Modal SDK with the deployer's environment."""
    import os
    import runpy
    import sys
    from unittest.mock import Mock

    modal = Mock()
    modal.App.return_value.cls.return_value = modal.web_server.return_value = lambda obj: obj
    modal.concurrent.return_value = lambda obj: obj
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(os, "environ", dict(deploy_env))
    runpy.run_path(mv.__file__)
    image = modal.Image.from_registry.return_value.entrypoint.return_value
    if not mv.resolve_config(deploy_env).docker_image:
        image = image.uv_pip_install.return_value
    return image.env.call_args.args[0], modal.App.return_value.cls.call_args.kwargs


def boot(monkeypatch, container_env):
    """Simulate Modal importing the module afresh inside a container and calling serve().

    Returns the spawned argv. A refusal must raise before anything is spawned."""
    import os
    import runpy
    from unittest.mock import Mock

    monkeypatch.setattr(os, "environ", container_env)
    spawn = Mock()
    monkeypatch.setattr(mv.subprocess, "Popen", spawn)
    try:
        runpy.run_path(mv.__file__)["VLLMServer"]().serve()
    except Exception:
        spawn.assert_not_called()
        raise
    return spawn.call_args.args[0]


def test_remote_serve_checks_deploy_intent_before_spawning(monkeypatch, capsys):
    image_env, cls = deploy(monkeypatch, {
        "MODAL_VLLM_PRESET": "gpt-oss-120b",
        "MODAL_VLLM_MODEL": "openai/gpt-oss-20b",
    })
    env = {**image_env, **cls["env"], "VLLM_API_KEY": "fixture-only"}
    cmd = boot(monkeypatch, env)
    assert cmd[2:5] == ["openai/gpt-oss-20b", "--served-model-name", "openai/gpt-oss-20b"]
    assert "fixture-only" not in capsys.readouterr().out
    env["MODAL_VLLM_MODEL"] = "openai/gpt-oss-120b"
    with pytest.raises(ValueError, match="does not match"):
        boot(monkeypatch, env)


@pytest.mark.parametrize("key", mv.PRESETS)
def test_deployed_preset_and_override_boot_the_deployed_argv(monkeypatch, key):
    overrides = {"MODAL_VLLM_PRESET": key, "MODAL_VLLM_MAX_NUM_SEQS": "8", "MODAL_VLLM_SERVED_NAME": "bench-model"}
    for deploy_env in ({"MODAL_VLLM_PRESET": key}, overrides):
        image_env, cls = deploy(monkeypatch, deploy_env)
        cmd = boot(monkeypatch, {**image_env, **cls["env"], "VLLM_API_KEY": "fixture"})
        assert cmd == mv.build_vllm_cmd(mv.resolve_config(deploy_env), "fixture")


@pytest.mark.parametrize("key", [k for k, p in mv.PRESETS.items() if p.reasoning_parser])
def test_disabled_reasoning_parser_stays_disabled_in_the_container(monkeypatch, key):
    image_env, cls = deploy(monkeypatch, {"MODAL_VLLM_PRESET": key, "MODAL_VLLM_REASONING_PARSER": ""})
    assert image_env["MODAL_VLLM_REASONING_PARSER"] == ""
    cmd = boot(monkeypatch, {**image_env, **cls["env"], "VLLM_API_KEY": "fixture"})
    assert "--reasoning-parser" not in cmd
    # A container that lost the explicit empty value would re-enable the preset's parser: refuse it.
    del image_env["MODAL_VLLM_REASONING_PARSER"]
    with pytest.raises(ValueError, match="does not match"):
        boot(monkeypatch, {**image_env, **cls["env"], "VLLM_API_KEY": "fixture"})


@pytest.mark.parametrize("fault", ["missing_digest", "empty_digest", "stale_digest", "missing_image_key",
                                   "changed_image_key", "extra_unlisted_key_changes_nothing"])
def test_container_refuses_stale_or_missing_identity_before_spawning(monkeypatch, fault):
    image_env, cls = deploy(monkeypatch, {"MODAL_VLLM_PRESET": "qwen38-27b"})
    env = {**image_env, **cls["env"], "VLLM_API_KEY": "fixture"}
    if fault == "missing_digest":
        del env["MODAL_VLLM_EXPECTED_DIGEST"]
    elif fault == "empty_digest":
        env["MODAL_VLLM_EXPECTED_DIGEST"] = ""
    elif fault == "stale_digest":
        env["MODAL_VLLM_EXPECTED_DIGEST"] = mv.config_digest(mv.resolve_config({"MODAL_VLLM_PRESET": "gpt-oss-120b"}))
    elif fault == "missing_image_key":
        del env["MODAL_VLLM_MAX_MODEL_LEN"]
    elif fault == "changed_image_key":
        env["MODAL_VLLM_GPU_COUNT"] = "2"
    else:
        env["UNRELATED"] = "1"
        assert boot(monkeypatch, env)[2] == mv.PRESETS["qwen38-27b"].model_id
        return
    with pytest.raises(ValueError, match="does not match"):
        boot(monkeypatch, env)


def test_secrets_never_enter_image_env_digest_or_class_env(monkeypatch):
    deploy_env = {"MODAL_VLLM_PRESET": "gpt-oss-120b", "MODAL_VLLM_AUTH_SECRET": "private-secret-name",
                  "VLLM_API_KEY": "private-key", "HF_TOKEN": "private-token"}
    image_env, cls = deploy(monkeypatch, deploy_env)
    assert "private" not in json.dumps(image_env) + json.dumps(cls["env"])
    assert set(cls["env"]) == {"MODAL_VLLM_EXPECTED_DIGEST"}
    # The key is bound only through the Modal secret, and never changes the deployment digest.
    plain = mv.resolve_config({"MODAL_VLLM_PRESET": "gpt-oss-120b"})
    assert cls["env"]["MODAL_VLLM_EXPECTED_DIGEST"] == mv.config_digest(plain)
