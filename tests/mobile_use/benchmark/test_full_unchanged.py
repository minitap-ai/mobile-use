"""full.jsonc (version A of the AndroidWorld study) must keep resolving to the frozen system.

The only allowed difference from FROZEN_AT is the gpt-oss-120b provider routing. The P2 flags are
left out of the comparison: they default to False and full.jsonc keeps them off. The history checks
skip when FROZEN_AT (branch research/androidworld-2026) is not in the local clone.
"""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from minitap.mobile_use.benchmark.config import load_benchmark_config
from minitap.mobile_use.config import AblationConfig

ROOT = Path(__file__).resolve().parents[3]
FROZEN_AT = "982b10599ab79cf99fe4e5ccf565df8f0bf2a9f1"
GOLDEN_FULL_RESOLVED = "5f3e5a9960590bf3b0dd039f3bbe76352cc514cd966e4d1fe4a500acf5862b24"


def test_full_config_resolves_to_the_same_system():
    full = load_benchmark_config(ROOT / "benchmarks" / "configs" / "full.jsonc")
    d = json.loads(json.dumps(full.resolved))
    assert not any(v for k, v in d["ablation"].items() if k.startswith("p2_"))
    d["ablation"] = {k: v for k, v in d["ablation"].items() if not k.startswith("p2_")}
    canon = json.dumps(d, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canon.encode()).hexdigest() == GOLDEN_FULL_RESOLVED


ROUTED_MODEL = "openai/gpt-oss-120b"  # the only post-freeze change (provider routing)


def _frozen_available() -> bool:
    probe = subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "-e", f"{FROZEN_AT}^{{commit}}"], capture_output=True
    )
    return probe.returncode == 0


def test_base_config_diff_is_only_the_routing_entry():
    if not _frozen_available():
        pytest.skip("frozen commit not in local history (shallow clone)")
    out = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "-U0", FROZEN_AT, "--", "benchmarks/configs/_base.jsonc"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    changed = [
        ln[1:].strip()
        for ln in out.splitlines()
        if ln[:1] in "+-" and not ln.startswith(("+++", "---"))
    ]
    allowed_tokens = (
        ROUTED_MODEL,
        '"order"',
        '"only"',
        '"allow_fallbacks"',
        "}",
        '"p2_',
        '"legacy_v1_android_bugs": false',
    )
    for line in changed:
        assert line == "" or line.startswith("//") or any(t in line for t in allowed_tokens), line


def _resolve_at(rev: str, tmp_path: Path) -> dict:
    cfg_dir = tmp_path / rev / "benchmarks" / "configs"
    cfg_dir.mkdir(parents=True)
    for name in ("_base.jsonc", "full.jsonc"):
        blob = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{rev}:benchmarks/configs/{name}"],
            capture_output=True,
            check=True,
        ).stdout
        if name == "_base.jsonc":  # pre-P2 base: add the (off) p2 flags the loader now requires
            flags = ", ".join(
                f'"{f}": false' for f in AblationConfig.model_fields if f.startswith("p2_")
            )
            blob = blob.replace(
                b'"legacy_v1_android_bugs": false',
                b'"legacy_v1_android_bugs": false, ' + flags.encode(),
            )
        (cfg_dir / name).write_bytes(blob)
    return load_benchmark_config(cfg_dir / "full.jsonc").resolved


def test_resolved_full_differs_only_by_routing(tmp_path):
    if not _frozen_available():
        pytest.skip("frozen commit not in local history (shallow clone)")
    frozen = _resolve_at(FROZEN_AT, tmp_path)
    now = load_benchmark_config(ROOT / "benchmarks" / "configs" / "full.jsonc").resolved
    old_pins = frozen["llm_policy"]["openrouter_provider_by_model"]
    new_pins = now["llm_policy"]["openrouter_provider_by_model"]
    assert old_pins[ROUTED_MODEL] != new_pins[ROUTED_MODEL]
    for d in (frozen, now):
        d["llm_policy"]["openrouter_provider_by_model"].pop(ROUTED_MODEL)
        d["ablation"] = {k: v for k, v in d["ablation"].items() if not k.startswith("p2_")}
    assert json.dumps(frozen, sort_keys=True) == json.dumps(now, sort_keys=True)
