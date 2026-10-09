"""Rules > Export / Import, including into a fresh database where every category has a
new id (the database was reset)."""

import copy
import html
import json
import re
from uuid import uuid4

from kash.owner import OWNER_USER_ID


def _export(client) -> list[dict]:
    return client.get("/rules/export").json()


def _category_names(run, provider) -> dict:
    return {
        c.name: c.id
        for c in run(provider.categories.list_categories, OWNER_USER_ID, include_hidden=True)
    }


def _rules(run, provider) -> dict:
    return {r.name: r for r in run(provider.rules.list_rules, OWNER_USER_ID)}


def _category_of(rule) -> str | None:
    return next((a["value"] for a in rule.actions_data if a["op"] == "set_category"), None)


def _as_if_from_another_database(data: list[dict], keep_names: bool) -> list[dict]:
    """The same rules, but every category id is one this database never had."""
    data = copy.deepcopy(data)
    new_ids: dict[str, str] = {}
    for rule in data:
        for action in rule["actions"]:
            if action["op"] == "set_category":
                action["value"] = new_ids.setdefault(action["value"], str(uuid4()))
                if not keep_names:  # exports from before names were included
                    action.pop("category", None)
                    action.pop("category_group", None)
    return data


def _preview(client, data, as_text=False):
    body = json.dumps(data)
    if as_text:
        return client.post("/rules/import/preview", data={"text": body})
    return client.post(
        "/rules/import/preview", files={"file": ("kash_rules.json", body, "application/json")}
    )


def _payload_and_choices(page: str) -> dict:
    """The form the review page would submit, with its preselected choices."""
    form = {"payload": html.unescape(re.search(r'name="payload" value="([^"]*)"', page).group(1))}
    for select in re.finditer(r'<select name="(map:[^"]+)"[^>]*>(.*?)</select>', page, re.S):
        chosen = re.search(r'<option value="([^"]*)"[^>]*\bselected\b', select.group(2))
        form[select.group(1)] = chosen.group(1) if chosen else ""
    return form


def test_export_names_each_category(client, run, provider) -> None:
    names = {str(v): k for k, v in _category_names(run, provider).items()}
    actions = [a for r in _export(client) for a in r["actions"] if a["op"] == "set_category"]
    assert actions
    for action in actions:
        assert action["category"] == names[action["value"]]
        assert action["category_group"]


def test_the_import_dialog_is_not_a_placeholder_anymore(client) -> None:
    page = client.get("/rules").text
    assert "Rules imported successfully" not in page
    assert 'action="/rules/import/preview"' in page and 'name="file"' in page


def test_restore_after_a_reset(client, run, provider) -> None:
    """A newer export (with names) into a database whose categories have new ids:
    matched by name without questions, custom categories created, nothing doubled."""
    before = _rules(run, provider)
    data = _as_if_from_another_database(_export(client), keep_names=True)
    groceries = next(r for r in data if any(a.get("category") == "Groceries" for a in r["actions"]))
    groceries["is_active"] = False  # edited before the export
    data.append(
        {
            "name": "Vet",
            "rule_type": "categorization",
            "conditions": [{"field": "description", "op": "contains", "value": "VETERINARY"}],
            "actions": [
                {
                    "op": "set_category",
                    "value": str(uuid4()),
                    "category": "Pet care",
                    "category_group": "Essentials & Living",
                }
            ],
        }
    )

    page = _preview(client, data).text
    assert "Import rules" in page and "<b>1</b> new" in page and "<b>1</b> replace" in page
    assert f"<b>{len(before) - 1}</b> already the same" in page
    assert page.count('<select name="map:') == 1  # only the category that isn't here
    assert "Create “Pet care”" in page

    form = _payload_and_choices(page)
    assert list(form.values())[1] == "create"
    done = client.post("/rules/import", data=form, follow_redirects=False)
    assert "Rules+imported%3A+1+added%2C+1+updated" in done.headers["location"]
    assert "Pet+care" in done.headers["location"]

    after = _rules(run, provider)
    assert len(after) == len(before) + 1
    categories = _category_names(run, provider)
    assert _category_of(after["Vet"]) == str(categories["Pet care"])
    assert after[groceries["name"]].is_active is False
    assert after[groceries["name"]].id == before[groceries["name"]].id  # updated in place
    group = next(
        g
        for g in run(provider.categories.list_groups, OWNER_USER_ID)
        if g.name == "Essentials & Living"
    )
    pet = next(
        c
        for c in run(provider.categories.list_categories, OWNER_USER_ID, include_hidden=True)
        if c.name == "Pet care"
    )
    assert pet.group_id == group.id

    again = _payload_and_choices(_preview(client, data).text)  # importing twice changes nothing
    assert (
        "0+added%2C+0+updated"
        in client.post("/rules/import", data=again, follow_redirects=False).headers["location"]
    )
    assert len(_rules(run, provider)) == len(before) + 1


def test_old_export_with_only_ids(client, run, provider) -> None:
    """Exports from before names were included: the built-in rules show which category
    each old id was (preselected); a category nothing shows has to be chosen."""
    before = _rules(run, provider)
    categories = _category_names(run, provider)
    data = _as_if_from_another_database(_export(client), keep_names=False)
    groceries_rule = next(r for r in data if r["name"] == "Groceries" or "Grocer" in r["name"])
    old_groceries_id = next(a["value"] for a in groceries_rule["actions"])
    data.append(
        {
            "name": "Corner store",
            "conditions": [{"field": "description", "op": "contains", "value": "CORNER MKT"}],
            "actions": [{"op": "set_category", "value": old_groceries_id}],
        }
    )
    orphan_id = str(uuid4())  # a category of theirs that no built-in rule uses
    data.append(
        {
            "name": "Model trains",
            "conditions": [{"field": "description", "op": "contains", "value": "HOBBYTOWN"}],
            "actions": [{"op": "set_category", "value": orphan_id}],
        }
    )

    page = _preview(client, data).text
    form = _payload_and_choices(page)
    assert form[f"map:{old_groceries_id}"] == str(_category_of(before[groceries_rule["name"]]))
    assert form[f"map:{orphan_id}"] == ""  # nothing to guess from: must be chosen
    assert "Used by: Model trains" in page

    missing = client.post("/rules/import", data=form, follow_redirects=False)
    assert "Choose+a+category" in missing.headers["location"]
    assert len(_rules(run, provider)) == len(before)  # nothing saved

    form[f"map:{orphan_id}"] = str(categories["Shopping"])
    done = client.post("/rules/import", data=form, follow_redirects=False)
    assert "2+added%2C+0+updated" in done.headers["location"]
    after = _rules(run, provider)
    assert len(after) == len(before) + 2
    assert _category_of(after["Corner store"]) == _category_of(before[groceries_rule["name"]])
    assert _category_of(after["Model trains"]) == str(categories["Shopping"])


def test_no_category_imports_the_rule_paused(client, run, provider) -> None:
    rule = {
        "name": "Mystery",
        "conditions": [{"field": "description", "op": "contains", "value": "MYSTERY"}],
        "actions": [{"op": "set_category", "value": "gone"}, {"op": "append_notes", "value": "?"}],
    }
    form = _payload_and_choices(_preview(client, [rule]).text)
    form["map:gone"] = "none"
    done = client.post("/rules/import", data=form, follow_redirects=False)
    assert "Paused" in done.headers["location"]
    imported = _rules(run, provider)["Mystery"]
    assert imported.is_active is False
    assert [a["op"] for a in imported.actions_data] == ["append_notes"]


def test_pasted_text_and_bad_files(client, run, provider) -> None:
    rule = {"name": "Pasted", "conditions": [], "actions": [{"op": "append_notes", "value": "x"}]}
    page = _preview(client, [rule], as_text=True).text
    assert "<b>1</b> new" in page
    assert client.post("/rules/import", data=_payload_and_choices(page)).status_code == 200
    assert "Pasted" in _rules(run, provider)

    for body, reason in (
        ("not json", "valid+JSON"),
        ('{"name": "x"}', "rules+export"),
        ("[]", "no+rules"),
        ("", "Choose+an+exported"),
        ('[{"name": "Bad", "priority": "high"}]', "None+of+the+rules"),
    ):
        resp = client.post("/rules/import/preview", data={"text": body}, follow_redirects=False)
        assert resp.status_code == 303 and reason in resp.headers["location"], body
