from __future__ import annotations

import threading
from collections.abc import Callable

import pytest
from agentctl_core.kernel.errors import Refused

from conftest import Machines
from helpers import cluster, gateway, section


@pytest.fixture
def setup(use_config: Callable[[str], None], machines: Machines):
    settings = section(use_config)
    sock = cluster(machines)
    _, ways, clock = gateway(settings)
    return ways, clock, settings.groups[0], sock


def probes(machines: Machines) -> int:
    return sum("box2" in line for line in machines.lines())


def test_a_way_is_cached_for_cache_s(setup, machines: Machines) -> None:
    ways, clock, group, sock = setup
    assert ways.choose(group).sock == sock
    clock.advance(29)
    assert ways.choose(group).via == "box2"
    assert probes(machines) == 1
    clock.advance(2)
    ways.choose(group)
    assert probes(machines) == 2


def test_no_way_is_believed_for_retry_s(setup, machines: Machines) -> None:
    ways, clock, group, _ = setup
    machines.close_masters()
    for _ in range(2):
        with pytest.raises(Refused) as refused:
            ways.choose(group)
        assert refused.value.text == group.refusal
        assert refused.value.extra == {"status": "unreachable", "group": "cluster1"}
    assert probes(machines) == 1
    clock.advance(11)
    with pytest.raises(Refused):
        ways.choose(group)
    assert probes(machines) == 2


def test_forget_and_probe(setup, machines: Machines) -> None:
    ways, _, group, _ = setup
    ways.choose(group)
    assert ways.forget("other") == []
    assert ways.forget() == ["cluster1"]
    assert ways.cached("cluster1") is None
    assert ways.probe(group).via == "box2"
    assert ways.probe(group).via == "box2"
    assert probes(machines) == 3


def test_many_callers_start_one_probe(setup, machines: Machines) -> None:
    ways, _, group, _ = setup
    found: list[str] = []
    threads = [
        threading.Thread(target=lambda: found.append(ways.choose(group).via)) for _ in range(10)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert found == ["box2"] * 10
    assert probes(machines) == 1


def test_an_entry_of_a_machine_that_is_no_candidate_is_ignored(setup, machines: Machines) -> None:
    ways, clock, group, _ = setup
    ways.store.write(
        {
            "ways": {
                "cluster1": {
                    "ok": True,
                    "via": "gone1",
                    "via_local": False,
                    "via_ssh": "gone1",
                    "sock": "/s",
                    "at": clock.now(),
                }
            }
        }
    )
    assert ways.choose(group).via == "box2"


@pytest.mark.parametrize(
    "text", ["not json", '{"ways": 5}', '{"ways": {"cluster1": {"ok": true}}}']
)
def test_a_broken_store_counts_as_empty(setup, text: str) -> None:
    ways, _, group, _ = setup
    ways.store.path.parent.mkdir(parents=True, exist_ok=True)
    ways.store.path.write_text(text)
    assert ways.cached("cluster1") is None
    assert ways.choose(group).via == "box2"
