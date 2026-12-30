"""The plugin on core's Plugins page, served from this tree, with its generated settings.

The real server: the fixture server's Plugins page lists only its own made-up plugins.

Screenshots go to $SHOTS_DIR when it is set, else to the test's tmp dir.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from agentctl_core.testing import plugins
from agentctl_core.testing.web import ServerProcess, pair

TREE = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.e2e


def test_the_plugins_page_shows_it_with_its_settings(tmp_path: Path) -> None:
    from agentctl_core.testing import browser
    from playwright.sync_api import expect

    shots = Path(os.environ.get("SHOTS_DIR") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    home = plugins.home_with(TREE)
    cookies = None
    with (
        ServerProcess(env={"ACTL_HOME": str(home)}) as server,
        browser.shared_browsers(),
    ):
        for size in ("DESKTOP", "PHONE"):
            for scheme in ("light", "dark"):
                viewport = getattr(browser, size)
                with browser.browser_page(viewport=viewport, color_scheme=scheme) as page:
                    watch = browser.watch_console(page)
                    if cookies is None:  # the pairing link is good once
                        browser.paired_page(server, page)
                        cookies = page.context.cookies()
                    else:
                        page.context.add_cookies(cookies)
                    page.goto(server.url + "app/plugins")
                    row = page.locator("section[data-plugin='ssh-gateways']")
                    expect(row).to_have_attribute("data-state", "ok")
                    expect(row).to_contain_text("SSH gateways")
                    name = f"{size.lower()}-{scheme}"
                    row.scroll_into_view_if_needed()
                    page.screenshot(path=shots / f"plugins-{name}.png", full_page=True)
                    row.get_by_role("link", name="Settings").click()
                    part = page.locator('.setting-part[data-owner="ssh-gateways"]')
                    expect(part).to_be_in_viewport()
                    expect(part.get_by_label("Keep a found way (s)", exact=True)).to_have_value(
                        "30"
                    )
                    page.screenshot(path=shots / f"settings-{name}.png")
                    browser.assert_clean(watch)


def test_the_settings_page_changes_times_but_no_program_and_no_way() -> None:
    home = plugins.home_with(TREE)
    with ServerProcess(env={"ACTL_HOME": str(home)}) as server:
        session = pair(server.url, server.pair_link)

        def save(values: dict) -> int:
            body = {"owner": "ssh-gateways", "values": values}
            return session.post("/api/settings", body).status

        assert save({"cache_s": 60}) == 200
        assert save({"remote_ssh": "/tmp/program"}) == 400
        assert save({"groups": [{"id": "cluster1"}]}) == 400
