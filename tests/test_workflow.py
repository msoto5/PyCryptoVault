import re
from pathlib import Path

WORKFLOWS = Path(__file__).parent.parent / ".github" / "workflows"


def test_actions_are_pinned_to_a_commit():
    """A tag can be moved to another code. Dependabot updates both."""
    used = [line for path in WORKFLOWS.glob("*.yml")
            for line in path.read_text().splitlines() if "uses:" in line]
    assert used
    for line in used:
        assert re.search(r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line), line
