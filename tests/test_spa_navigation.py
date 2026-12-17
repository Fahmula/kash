"""Moving between pages without full reloads (hx-boost in base.html, static/js/kash.js).

Boosted links and forms send ``HX-Request`` and ``HX-Boosted`` but no ``HX-Target`` (the
body has no id), so they must get whole pages; saves sent from a page come back to the
exact address they were sent from.
"""

from datetime import date
from decimal import Decimal

from kash.domain.models import Account, AccountType, Transaction, TransactionType
from kash.owner import OWNER_USER_ID

BOOSTED = {"HX-Request": "true", "HX-Boosted": "true"}


def _here(url: str) -> dict[str, str]:
    """Headers of a boosted form post sent from ``url``."""
    return {**BOOSTED, "HX-Current-URL": f"http://testserver{url}"}


def _account(run, provider) -> Account:
    return run(
        provider.accounts.create_account,
        Account(
            user_id=OWNER_USER_ID,
            name="Everyday Checking",
            account_type=AccountType.CHECKING,
            current_balance=Decimal("100.00"),
        ),
    )


def _a_rule_id(run, provider) -> str:
    return str(run(provider.rules.list_rules, OWNER_USER_ID)[0].id)


def test_pages_turn_on_boosting_and_load_kash_js(client) -> None:
    html = client.get("/").text
    assert 'hx-boost="true"' in html
    assert "/static/js/kash.js?v=" in html
    assert '"historyCacheSize": 0' in html  # Back always asks the server
    assert client.get("/static/js/kash.js").status_code == 200


def test_boosted_page_requests_get_the_whole_page(client) -> None:
    for path in ("/transactions", "/transactions?search=x", "/rules", "/"):
        html = client.get(path, headers=BOOSTED).text
        assert "<!DOCTYPE html>" in html, path
    # Back/Forward reloads (no HX-Request) too
    restore = client.get("/transactions", headers={"HX-History-Restore-Request": "true"})
    assert "<!DOCTYPE html>" in restore.text


def test_the_filter_form_still_gets_just_the_list(client, run, provider) -> None:
    acc = _account(run, provider)
    run(
        provider.transactions.create_transaction,
        Transaction(
            user_id=OWNER_USER_ID,
            account_id=acc.id,
            date=date.today(),
            amount=Decimal("-5.00"),
            type=TransactionType.DEBIT,
            clean_description="Corner Coffee",
            original_description="Corner Coffee",
        ),
    )
    html = client.get(
        "/transactions?type=expense",
        headers={"HX-Request": "true", "HX-Target": "tx-table-container"},
    ).text
    assert "<!DOCTYPE html>" not in html
    assert "Corner Coffee" in html
    assert "Filtered by:" in html  # the banner is part of the list, so it stays current


def test_boosted_add_transaction_redirects_back_with_the_filters(client, run, provider) -> None:
    acc = _account(run, provider)
    resp = client.post(
        "/transactions/new",
        data={
            "date": date.today().isoformat(),
            "description": "Typed by hand",
            "amount": "-3.00",
            "account_id": str(acc.id),
        },
        headers=_here("/transactions?account_id=" + str(acc.id)),
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/transactions?account_id={acc.id}"


def test_a_save_returns_to_the_exact_address_it_came_from(client, run, provider) -> None:
    rule_id = _a_rule_id(run, provider)
    resp = client.post(
        f"/rules/{rule_id}/toggle",
        headers=_here("/rules?tab=transfer&q=gas&notice=Old"),
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/rules?tab=transfer&q=gas"  # old notice dropped


def test_parameters_in_the_redirect_win_and_add_their_notice(client) -> None:
    resp = client.post("/rules/apply-all", headers=_here("/rules?tab=all"), follow_redirects=False)
    assert resp.status_code == 303  # boosted: a page, not the old HTMX snippet
    location = resp.headers["location"]
    assert location.startswith("/rules?tab=all&notice=Rules+applied")


def test_a_redirect_to_another_page_or_a_plain_post_is_unchanged(client, run, provider) -> None:
    acc = _account(run, provider)
    other_page = client.post(
        f"/accounts/{acc.id}/toggle-sync",
        headers=_here("/transactions?search=x"),
        follow_redirects=False,
    )
    assert other_page.headers["location"] == "/accounts"
    rule_id = _a_rule_id(run, provider)
    plain = client.post(f"/rules/{rule_id}/toggle", follow_redirects=False)
    assert plain.headers["location"] == "/rules"


def test_boosted_rule_delete_gets_a_redirect_not_an_empty_body(client, run, provider) -> None:
    rule_id = _a_rule_id(run, provider)
    resp = client.post(f"/rules/{rule_id}/delete", headers=_here("/rules"), follow_redirects=False)
    assert resp.status_code == 303


def test_rules_tab_comes_from_the_address(client) -> None:
    html = client.get("/rules?tab=transfer").text
    assert 'id="section-transfer" class="rule-section space-y-4"' in html
    assert 'id="section-categorization" class="rule-section space-y-4 hidden"' in html
    default = client.get("/rules").text
    assert 'id="section-categorization" class="rule-section space-y-4"' in default
    assert 'id="section-transfer" class="rule-section space-y-4 hidden"' in default


def test_rules_filters_never_put_the_search_inside_javascript(client) -> None:
    payload = "');alert(1);//"
    html = client.get("/rules", params={"q": payload, "sort": payload, "status": payload}).text
    assert "alert(1)" not in html.replace('value="&#39;);alert(1);//"', "")
    assert 'action="/rules" method="get"' in html


def test_confirmations_use_hx_confirm(client) -> None:
    """htmx sends a boosted form even when an onsubmit handler returns false."""
    for path in ("/accounts", "/settings", "/rules", "/categories", "/bills"):
        assert 'onsubmit="return confirm' not in client.get(path).text, path


def test_downloads_and_full_reloads_opt_out_of_boosting(client) -> None:
    settings = client.get("/settings").text
    assert 'href="/transactions/export.csv" hx-boost="false"' in settings
    assert 'href="/rules/export" hx-boost="false"' in settings
    # Display saves in place too: kash.js takes theme and text size from the new page
    assert 'id="display" method="post" action="/settings" hx-boost="false"' not in settings
    assert 'action="/logout" hx-boost="false"' in settings


def test_settings_menu_and_single_active_panel(client) -> None:
    menu = client.get("/settings").text
    assert 'class="ks-settings" data-section=""' in menu  # menu only on phones
    assert 'id="account" class="kash-settings-section space-y-5"' in menu  # desktop default
    assert "Light · USD" in menu and "Just you" in menu
    assert menu.index('href="/settings?section=account"') < menu.index(">Preferences</h3>")
    assert menu.index(">Automation</h3>") < menu.index('data-settings-link="sync"')
    assert ">Household</h3>" in menu
    assert 'aria-label="Back to More"' in menu
    assert menu.count('action="/logout"') == 2
    assert "/static/js/settings.js?v=" in menu

    # The same menu and forms stay mounted so switching panels needs no request.
    sections = ("display", "sync", "notifications", "ai", "account", "books", "people", "data")
    for section in sections:
        assert f'href="/settings?section={section}"' in menu
        page = client.get(f"/settings?section={section}", headers=BOOSTED).text
        assert f'class="ks-settings" data-section="{section}"' in page
        assert 'aria-label="Back to Settings"' in page
        assert page.count('class="kash-settings-section hidden') == len(sections) - 1
        active = page.split(f'id="{section}"', 1)[1].split(">", 1)[0]
        assert "kash-settings-section" in active and "hidden" not in active
        link = page.split(f'data-settings-link="{section}"', 1)[1].split(">", 1)[0]
        assert 'aria-current="page"' in link

    for unavailable in ("nope", "apps"):
        page = client.get(f"/settings?section={unavailable}").text
        assert 'class="ks-settings" data-section=""' in page
        assert 'data-settings-link="apps"' not in page


def test_more_page_tiles_and_one_settings_entry(client, run, provider) -> None:
    def page() -> str:  # the More page itself, without the desktop sidebar and header
        return client.get("/more").text.split("<main", 1)[1].split("</main>", 1)[0]

    more = page()
    for href in ("/reports", "/goals", "/categories", "/rules", "/settings?section=data#data"):
        assert f'href="{href}"' in more
    assert more.count('href="/settings"') == 1  # one Settings row, no gear as well
    assert 'href="/ai/review"' not in more  # AI is off
    assert 'action="/logout"' not in more  # Log out lives in Settings

    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    run(provider.settings.save_settings, saved.model_copy(update={"ai_enabled": True}))
    assert 'href="/ai/review"' in page()


def test_more_stays_marked_on_the_pages_opened_from_it(client) -> None:
    more_tab = 'href="/more" class="kash-nav-item active"'
    for path in ("/more", "/settings", "/reports", "/goals", "/categories", "/rules"):
        assert more_tab in client.get(path).text, path
    for path in ("/", "/bills", "/budget", "/accounts", "/transactions"):
        assert more_tab not in client.get(path).text, path


def test_a_save_from_a_settings_screen_stays_on_it(client) -> None:
    resp = client.post(
        "/settings/sync",
        data={"interval": "4", "timezone": "UTC"},
        headers={**BOOSTED, "HX-Current-URL": "http://testserver/settings?section=sync"},
        follow_redirects=False,
    )
    assert resp.headers["location"] == "/settings?section=sync&notice=Sync+settings+saved."
