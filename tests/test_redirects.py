"""redirect_to: a new notice/error replaces one already in the target's query."""

from kash.web.deps import redirect_to


def test_a_new_notice_replaces_the_old_one() -> None:
    url = redirect_to("/transactions?category_id=none&notice=Old+one", notice="New one").headers[
        "location"
    ]
    assert url == "/transactions?category_id=none&notice=New+one"


def test_other_parameters_and_plain_paths_are_untouched() -> None:
    assert redirect_to("/a?x=1&error=bad", notice="ok").headers["location"] == (
        "/a?x=1&error=bad&notice=ok"
    )
    assert redirect_to("/a").headers["location"] == "/a"
    assert redirect_to("/a?notice=Only", error="Oops").headers["location"] == (
        "/a?notice=Only&error=Oops"
    )
