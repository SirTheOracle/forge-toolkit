"""D3 guard (command-center-project-inbox): every harness line that starts a session on the REAL
tmux server stamps its parent. Private-socket (-L/-S) and argv-spy sites never reach the fleet and
are deliberately not listed."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
BASH_HARNESSES = ["tests/forge-bridge/run.sh", "tests/forge-cc/run.sh", "tests/forge-infra-lock/run.sh",
                  "tests/forge-start/run.sh"]
SITE = re.compile(r"(?<![\w#-])tmux new-session\b")


@pytest.mark.parametrize("rel", BASH_HARNESSES)
def test_every_bash_real_server_new_session_carries_the_parent_env(rel):
    text = (REPO / rel).read_text()
    assert 'FORGE_PARENT_ENV=(-e "FORGE_PARENT_ROOT=$ROOT"' in text, rel
    sites = [line for line in text.splitlines()
             if SITE.search(line) and not line.lstrip().startswith("#") and "echo " not in line]
    assert sites, rel
    for line in sites:
        assert '"${FORGE_PARENT_ENV[@]}"' in line, "%s: unstamped site: %s" % (rel, line.strip())


def test_the_python_real_server_site_is_stamped():
    text = (REPO / "tests/forge-bridge/p0-tests.py").read_text()
    start = text.index("[real, 'new-session'")
    call = text[start:text.index("check=True)", start)]
    assert "'FORGE_PARENT_ROOT=' + str(ROOT)" in call and "'FORGE_PARENT_SESSION=' + parent" in call
