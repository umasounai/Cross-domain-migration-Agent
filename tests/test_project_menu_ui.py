"""Account menu actions through the actual local page."""
import pytest

import threading

from playwright.sync_api import expect, sync_playwright

from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from tests.test_workspace import CONFIG, PROFILE, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def test_account_menu_rename_pin_delete_and_dialog_controls(tmp_path):
    import backend.app as app
    import backend.services.profile_store as profiles

    previous_reports = profiles.STORAGE_DIR
    profiles.STORAGE_DIR = tmp_path / "reports"
    runtime = AgentRuntime(Store(tmp_path / "agent.sqlite3"), model=lambda *args, **kwargs: reply(PROFILE))
    app._agent_runtime = runtime
    server = app.ReuseAddrHTTPServer(("::1", 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1100, "height": 750})
            page.goto(f"http://localhost:{server.server_port}")
            page.evaluate("""config => {
                localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture',name:'测试模型',...config}]));
                localStorage.setItem('xtrans_active_config_id', 'fixture');
            }""", CONFIG)
            page.reload()
            page.get_by_role("button", name="＋ 新建账号项目").click()
            page.locator("#project-form [name=name]").fill("第一个账号")
            page.locator("#project-form [name=posts]").fill("真实文章样本")
            page.get_by_role("button", name="分析账号并创建项目").click()
            expect(page.locator(".project-row.active")).to_contain_text("第一个账号", timeout=15000)
            page.locator(".project-row.active").hover()
            page.locator(".project-row.active .project-more").click()
            expect(page.get_by_role("menuitem", name="重命名")).to_be_visible()
            page.screenshot(path="/tmp/xtransfer-account-menu.png")
            page.get_by_role("menuitem", name="重命名").click()
            expect(page.locator("#rename-project-dialog .close-dialog")).to_be_visible()
            page.screenshot(path="/tmp/xtransfer-rename-dialog.png")
            page.locator("#rename-project-form [name=name]").fill("改名后的账号")
            page.get_by_role("button", name="保存名称").click()
            expect(page.locator("#project-title")).to_have_text("改名后的账号")
            page.locator(".project-row.active .project-more").click()
            page.get_by_role("menuitem", name="置顶", exact=True).click()
            expect(page.locator(".project-row.active .project-pin")).to_be_visible()
            page.set_viewport_size({"width": 390, "height": 844})
            page.get_by_role("button", name="切换项目列表").click()
            page.locator(".project-row.active .project-more").click()
            bounds = page.locator("#project-action-menu").bounding_box()
            assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 390
            assert bounds["y"] >= 0 and bounds["y"] + bounds["height"] <= 844
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.set_viewport_size({"width": 1100, "height": 750})
            page.locator(".project-row.active .project-more").click()
            page.get_by_role("menuitem", name="删除项目").click()
            expect(page.locator("#delete-project-dialog")).to_be_visible()
            page.locator("#delete-project-form .destructive").click()
            expect(page.locator(".project-row")).to_have_count(0)
            expect(page.get_by_role("heading", name="让内容，更像你。")).to_be_visible()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        runtime.executor.shutdown()
        runtime.tools.browser.close()
        app._agent_runtime = None
        profiles.STORAGE_DIR = previous_reports
