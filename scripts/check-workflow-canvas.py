# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright==1.60.0"]
# ///
"""Run against a local AgentOS demo with Chrome: uv run scripts/check-workflow-canvas.py [port]."""

import sys

from playwright.sync_api import Page, expect, sync_playwright


def check_canvas(page: Page, port: int) -> None:
    page.goto(f"http://127.0.0.1:{port}/#workflow")
    page.locator(".account-button").click()
    page.get_by_role("button", name="管理员", exact=True).click()
    publish = page.get_by_role("button", name="发布新版本")

    def save():
        with page.expect_response(lambda r: r.url.endswith("/api/workflows") and r.request.method == "POST") as result:
            publish.click()
        assert result.value.status == 201, result.value.text()
        expect(publish).to_be_disabled()
        return result.value.json()

    def node(node_id):
        return page.get_by_test_id(f"rf__node-{node_id}")

    def center(locator):
        box = locator.bounding_box()
        assert box is not None
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    page.get_by_label("名称", exact=True).fill("画布交互验证")
    first = save()
    selected = node("answer")
    selected.click()
    expect(publish).to_be_disabled()
    x, y = center(selected)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 32, y + 42, steps=12)
    page.mouse.up()
    moved = save()
    old_node = next(n for n in first["graph"]["nodes"] if n["id"] == "answer")
    new_node = next(n for n in moved["graph"]["nodes"] if n["id"] == "answer")
    assert new_node["x"] > old_node["x"] and new_node["y"] > old_node["y"]

    node("review").click()
    page.keyboard.press("Delete")
    expect(node("review")).to_have_count(0)
    expect(publish).to_be_enabled()
    source = selected.locator(".react-flow__handle.source")
    target = node("end").locator(".react-flow__handle.target")
    expect(source).to_have_css("width", "9px")
    expect(target).to_have_css("height", "9px")
    page.mouse.move(*center(source))
    page.mouse.down()
    page.mouse.move(*center(target), steps=18)
    page.mouse.up()
    saved = save()
    assert all(n["id"] != "review" for n in saved["graph"]["nodes"])
    edges = {(e["source"], e["target"], e["when"]) for e in saved["graph"]["edges"]}
    assert ("answer", "end", None) in edges
    assert ("check", "answer", "true") in edges and ("check", "end", "false") in edges

    page.reload()
    page.get_by_label("流程版本").select_option(saved["id"])
    expect(node("review")).to_have_count(0)
    expect(node("answer")).to_be_visible()
    edge = page.get_by_test_id("rf__edge-answer::end")
    edge.press("Enter")
    expect(publish).to_be_disabled()
    page.keyboard.press("Backspace")
    expect(edge).to_have_count(0)
    expect(publish).to_be_enabled()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        check_canvas(page, int(sys.argv[1]) if len(sys.argv) > 1 else 3000)
        browser.close()
        print("Workflow canvas drag, delete, connect, save and reload passed")
