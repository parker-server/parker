import pytest


@pytest.mark.browser
def test_ctrl_k_opens_omnibox_and_escape_closes_it(page, browser_server):
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    omnibox = page.locator("[data-omnibox]")
    search_input = omnibox.locator("input")
    assert omnibox.is_hidden()

    page.keyboard.press("Control+k")
    omnibox.wait_for(state="visible")
    assert search_input.evaluate("input => document.activeElement === input")

    search_input.fill("Crossover")
    page.get_by_role("option", name=browser_server["seed"]["reading_list_name"]).wait_for()

    search_input.press("Escape")
    omnibox.wait_for(state="hidden")

    # Reopening brings the search back, selected so typing replaces it
    page.keyboard.press("Control+k")
    omnibox.wait_for(state="visible")
    assert search_input.input_value() == "Crossover"
    page.keyboard.type("Casey")
    assert search_input.input_value() == "Casey"


@pytest.mark.browser
def test_omnibox_arrow_keys_and_enter_open_a_result(page, browser_server):
    seed = browser_server["seed"]
    page.goto(f"{browser_server['base_url']}/", wait_until="networkidle")
    page.keyboard.press("Control+k")
    page.keyboard.type("smoke")

    series_row = page.get_by_role("option", name=seed["series_name"], exact=False).first
    series_row.wait_for()
    assert series_row.get_attribute("aria-selected") == "true"

    # Series, See all matching series, then the issues whose title matches
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    selected = page.locator("[data-omnibox-row][aria-selected='true']")
    assert selected.count() == 1
    assert selected.get_attribute("data-omnibox-row") == "issues"
    assert page.locator("[data-omnibox] input").get_attribute("aria-activedescendant") == selected.get_attribute("id")

    # Up from the first row wraps to the last one
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    assert series_row.get_attribute("aria-selected") == "true"
    page.keyboard.press("ArrowUp")
    assert series_row.get_attribute("aria-selected") == "false"
    page.keyboard.press("ArrowDown")

    page.keyboard.press("Enter")
    page.wait_for_url(f"**/series/{seed['series_id']}")


@pytest.mark.browser
def test_reader_goto_modal_focuses_input_and_submits_with_keyboard(page, browser_server):
    page.goto(
        f"{browser_server['base_url']}/reader/{browser_server['seed']['active_comic_id']}",
        wait_until="networkidle",
    )

    page.locator(".reader-container").wait_for()
    page.keyboard.press("g")

    page.get_by_role("heading", name="Go to Page").wait_for()
    page.wait_for_function(
        """
        () => {
            const modal = [...document.querySelectorAll('input[type="number"]')]
                .find((el) => el.offsetParent !== null);
            return document.activeElement === modal;
        }
        """
    )

    goto_input = page.locator('input[type="number"]').first
    goto_input.fill("2")
    page.keyboard.press("Enter")
    page.wait_for_function(
        """
        () => {
            const reader = document.querySelector('.reader-container');
            const state = reader?._x_dataStack?.[0];
            const visibleModal = [...document.querySelectorAll('input[type="number"]')]
                .find((el) => el.offsetParent !== null);
            return state?.currentPage === 1 && !visibleModal;
        }
        """
    )


@pytest.mark.browser
def test_saved_search_can_be_created_and_deleted(page, browser_server):
    page.goto(f"{browser_server['base_url']}/search", wait_until="networkidle")

    page.get_by_role("heading", name="Advanced Search").wait_for()

    first_rule = page.locator(".space-y-4 > div").first
    first_rule.locator("select").nth(0).select_option("title")
    rule_input = first_rule.locator("input[x-model='rule.value'][type='text']")
    rule_input.fill(browser_server["seed"]["active_comic_title"])

    page.get_by_role("button", name="Save").click()
    page.get_by_role("heading", name="Save Configuration").wait_for()

    modal_name_input = page.locator("input[placeholder=\"e.g. 'Alan Moore 80s'\"]")
    modal_name_input.fill("Browser Saved Search")
    page.get_by_role("button", name="Save to Search Menu").click()

    page.get_by_role("button", name="Load").click()
    saved_row = page.locator("div.cursor-pointer").filter(has_text="Browser Saved Search").first
    saved_row.wait_for()

    delete_button = saved_row.locator("button").first
    delete_button.click()

    page.get_by_role("heading", name="Delete Item?").wait_for()
    page.wait_for_function(
        """
        () => {
            const active = document.activeElement;
            return !!active && active.tagName === 'BUTTON' && active.textContent.trim() === 'Delete';
        }
        """
    )
    page.keyboard.press("Enter")

    page.wait_for_timeout(300)
    page.get_by_role("button", name="Load").click()
    page.wait_for_timeout(300)
    assert page.locator("text=Browser Saved Search").count() == 0


@pytest.mark.browser
def test_pull_list_create_modal_focuses_name_and_delete_confirms_with_keyboard(page, browser_server):
    page.goto(f"{browser_server['base_url']}/stacks", wait_until="networkidle")

    page.get_by_role("heading", name="My Stacks").wait_for()
    page.get_by_role("button", name="New Stack").click()

    page.get_by_role("heading", name="Create New Stack").wait_for()
    page.wait_for_function(
        """
        () => {
            const input = document.querySelector('input[placeholder="e.g. Saturday Morning Reading"]');
            return document.activeElement === input;
        }
        """
    )

    name_input = page.locator('input[placeholder="e.g. Saturday Morning Reading"]').first
    desc_input = page.locator('input[placeholder="Brief description (optional)..."]')
    name_input.fill("Browser Stack")
    desc_input.fill("Keyboard-created browser test list")
    desc_input.press("Enter")

    page.wait_for_selector("text=Browser Stack")
    page.locator("div.group").filter(has_text="Browser Stack").first.get_by_text("0 comics").wait_for()

    list_card = page.locator("div.group").filter(has_text="Browser Stack").first
    menu_button = list_card.locator("button").first
    menu_button.click()
    page.get_by_role("button", name="Delete").click()

    page.get_by_role("heading", name="Delete Stack?").wait_for()
    page.wait_for_function(
        """
        () => {
            const active = document.activeElement;
            return !!active && active.tagName === 'BUTTON' && active.textContent.trim() === 'Delete';
        }
        """
    )
    page.keyboard.press("Enter")

    page.wait_for_timeout(300)
    page.wait_for_selector("text=You haven't created any stacks yet.")
    assert page.locator("text=Browser Stack").count() == 0


@pytest.mark.browser
def test_legacy_pull_lists_index_redirects_to_stacks(page, browser_server):
    page.goto(f"{browser_server['base_url']}/pull-lists", wait_until="networkidle")

    page.wait_for_url("**/stacks")
    page.get_by_role("heading", name="My Stacks").wait_for()
