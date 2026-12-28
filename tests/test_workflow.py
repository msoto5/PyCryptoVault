import re
from pathlib import Path

WORKFLOWS = Path(__file__).parent.parent / ".github" / "workflows"


def test_actions_are_pinned_to_a_commit():
    """A tag can be moved to another code. Dependabot updates both."""
    used = [line for path in WORKFLOWS.glob("*.yml")
            for line in path.read_text().splitlines()
            if "uses:" in line and "uses: ./" not in line]
    assert used
    for line in used:
        assert re.search(r"uses: [\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$", line), line


def test_only_the_release_job_can_write():
    for path in WORKFLOWS.glob("*.yml"):
        before, _, jobs = path.read_text().partition("\njobs:\n")
        assert "permissions:\n  contents: read\n" in before + "\n", path.name
        assert jobs.count(": write") == (path.name == "release.yml"), path.name


def test_a_release_needs_the_tests_and_the_appimage():
    jobs = (WORKFLOWS / "release.yml").read_text().partition("\njobs:\n")[2]
    tests, _, release = jobs.partition("\n  release:\n")
    assert "  tests:\n    uses: ./.github/workflows/tests.yml\n" in tests
    assert "  appimage:\n    needs: version\n    uses: ./.github/workflows/appimage.yml\n" in tests
    assert release.startswith("    needs: [tests, appimage]\n")
