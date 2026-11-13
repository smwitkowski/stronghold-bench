#!/usr/bin/env python3
"""Offline tests for isolated container naming and Docker invocation."""
import os
from unittest.mock import patch

import mvm_container as container


def main():
    with patch.dict(os.environ, {"BENCH_SIDE": "test-side", "CRUSADER_CONTAINER": "test-other"}, clear=True):
        assert container.smoke_names() == ("test-side", "test-other")
        assert container.smoke_names(extra=("test-side-simultaneous",)) == ("test-side", "test-other")
        try:
            container.smoke_names(extra=("test-other",))
        except ValueError:
            pass
        else:
            raise AssertionError("duplicate generated name accepted")
    with patch.dict(os.environ, {"CRUSADER_CONTAINER": "test-other"}, clear=True):
        assert container.smoke_names(fallback_side=True) == ("test-otherr", "test-other")
    with patch("mvm_container.subprocess.run") as run:
        run.return_value.stdout = "abc123\n"
        args = ["-e", "SCENARIO=test", "image:tag"]
        assert container.start_container("test-side", args) == "abc123"
        run.assert_called_once_with(["docker", "run", "-d", "--name", "test-side", "-p", "127.0.0.1::8000", *args],
                                    check=True, capture_output=True, text=True)
        for name in ("", "sc", "rg", "peek8", "g5walls"):
            try:
                container.start_container(name, args)
            except ValueError:
                pass
            else:
                raise AssertionError(f"reserved name accepted: {name!r}")
        assert run.call_count == 1
    print("MVM-CONTAINER PASS")


if __name__ == "__main__":
    main()
