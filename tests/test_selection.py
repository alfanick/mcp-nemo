from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from mcp_nemo import selection
from mcp_nemo.paths import Policy, runtime


def test_explicit_handoff_exact_expiry_and_replacement(policy: Policy, root: Path) -> None:
    originals = [root / "Dzień 1 #ä.jpg", root / "光 02.pdf"]
    for item in originals:
        item.write_bytes(b"exact")
    with pytest.raises(ValueError, match="Send selection"):
        selection.selected(policy)
    first = selection.publish(policy, [str(root)])
    with patch("mcp_nemo.selection.time.time", return_value=1000):
        receipt = selection.publish(policy, [p.as_uri() for p in originals])
        with pytest.raises(ValueError, match="replaced"):
            selection.selected(policy, first["handle"])
        result = selection.selected(policy, receipt["handle"])
        assert result["items"] == [{"path": str(p), "uri": p.as_uri()} for p in originals]
        assert selection.selected(policy) == result
        assert receipt["expires"] == 1300
    store = runtime() / "mcp-nemo"
    slot = store / "selection.json"
    assert store.stat().st_mode & 0o777 == 0o700
    assert slot.stat().st_mode & 0o777 == 0o600
    with (
        patch("mcp_nemo.selection.time.time", return_value=1300),
        pytest.raises(ValueError, match="expired"),
    ):
        selection.selected(policy)
    assert not slot.exists()
    assert [p.read_bytes() for p in originals] == [b"exact", b"exact"]


def test_all_or_nothing_and_revalidation(root: Path, policy: Policy) -> None:
    # Deliberately model untrusted JSON with a non-string path in the final case.
    bad_inputs: list[list[str]] = [[], [str(root)] * 257, cast(list[str], [str(root), 123])]
    for items in bad_inputs:
        with pytest.raises(ValueError):
            selection.publish(policy, items)
    with pytest.raises(PermissionError):
        selection.publish(policy, [str(root), str(root.parent)])
    selection.publish(policy, [str(root)])
    with pytest.raises(PermissionError):
        selection.selected(Policy(()))


def test_reject_insecure_runtime_and_symlinks(root: Path, policy: Policy) -> None:
    runtime().chmod(0o755)
    with pytest.raises(PermissionError):
        selection.publish(policy, [str(root)])
    runtime().chmod(0o700)
    (runtime() / "mcp-nemo").symlink_to(root)
    with pytest.raises(OSError):
        selection.publish(policy, [str(root)])
    assert not list(root.iterdir())
