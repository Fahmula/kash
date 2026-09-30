"""Merchant logos: built-in lookup, custom uploads, fallbacks (services/merchant_icons.py)."""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from kash.domain.models import Bill, BillFrequency
from kash.owner import OWNER_USER_ID
from kash.services import merchant_icons as mi
from tests.test_ui import _account, _tx

STATIC = Path(mi.__file__).resolve().parents[1] / "web" / "static" / "merchants"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture(autouse=True)
def _no_custom_icons():
    mi._custom.clear()
    yield
    mi._custom.clear()


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("NETFLIX.COM 866-579", "netflix"),
        ("Spotify", "spotify"),
        ("Google Twitch Live St", "twitch"),  # billed through Google: the merchant wins
        ("GOOGLE*YOUTUBEPREMIUM", "youtube"),
        ("YouTube Music", "youtubemusic"),
        ("Google Workspace Fahmul", "google"),
        ("Transfer To Cash App", "cashapp"),
        ("Supercharger", "tesla"),
        ("Point Of Sale Withdrawal SHELL OIL 57442613", "shell"),
        ("McDonald's", "mcdonalds"),
        ("UBER *EATS", "ubereats"),
        ("Uber Trip", "uber"),
        ("Zelle Transfer", "zelle"),
    ],
)
def test_known_merchants_get_their_logo(text, slug) -> None:
    icon = mi.lookup(text)
    assert icon is not None and icon.url == f"/static/merchants/{slug}.svg"


@pytest.mark.parametrize("text", ["Panda Express", "TARGETED ADS LLC", "", None, "12345"])
def test_unknown_merchants_have_no_logo(text) -> None:
    assert mi.lookup(text) is None  # whole words only: "TARGETED" isn't Target


def test_every_catalog_logo_is_a_local_safe_svg() -> None:
    files = {p.stem for p in STATIC.glob("*.svg")}
    slugs = {b.slug for b in mi.CATALOG}
    assert slugs == files
    for path in STATIC.glob("*.svg"):
        svg = path.read_text()
        assert svg.startswith('<svg fill="#') and "<script" not in svg.lower()
        assert "http" not in svg.replace("http://www.w3.org/2000/svg", "")  # nothing external


def test_sniff_accepts_raster_images_only() -> None:
    assert mi.sniff(PNG) == "image/png"
    assert mi.sniff(b"\xff\xd8\xff\xe0rest") == "image/jpeg"
    assert mi.sniff(b"GIF89a....") == "image/gif"
    assert mi.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert mi.sniff(b"<svg onload=alert(1)>") is None
    assert mi.sniff(b"") is None


def test_upload_serve_replace_and_remove(client, run, provider) -> None:
    resp = client.post(
        "/merchant-icons",
        data={"merchant": "Panda Express"},
        files={"file": ("logo.png", PNG, "image/png")},
    )
    assert resp.json() == {"ok": True, "merchant": "PANDA EXPRESS"}
    # The icon belongs to the merchant: every store and transaction uses it.
    icon = mi.lookup("Point Of Sale Withdrawal PANDA / EXPRESS #3657 MILFORD")
    assert icon is not None and icon.custom and icon.url.startswith("/merchant-icons/")

    image = client.get(icon.url)
    assert image.status_code == 200 and image.content == PNG
    assert image.headers["content-type"] == "image/png"
    assert "immutable" in image.headers["cache-control"]
    assert image.headers["x-content-type-options"] == "nosniff"

    # Uploading again replaces it (one icon per merchant).
    client.post("/merchant-icons", data={"merchant": "PANDA EXPRESS"},
                files={"file": ("new.gif", b"GIF89a" + b"\x00" * 10, "image/gif")})  # fmt: skip
    assert len(run(provider.merchant_icons.list_icons, OWNER_USER_ID)) == 1

    client.post(f"/merchant-icons/{mi.lookup('Panda Express').custom_id}/delete")
    assert mi.lookup("Panda Express") is None
    assert run(provider.merchant_icons.list_icons, OWNER_USER_ID) == []
    assert client.get(icon.url).status_code == 404


def test_upload_is_validated(client) -> None:
    def upload(merchant, data, name="x.png"):
        return client.post(
            "/merchant-icons",
            data={"merchant": merchant},
            files={"file": (name, data, "image/png")},
        )

    assert "PNG, JPEG" in upload("Panda Express", b"<svg><script/></svg>", "x.svg").json()["error"]
    big = PNG + b"\x00" * mi.MAX_UPLOAD_BYTES
    assert "too large" in upload("Panda Express", big).json()["error"]
    assert "no merchant" in upload("   ", PNG).json()["error"]
    assert mi._custom == {}


def test_custom_icon_overrides_the_built_in_one(client) -> None:
    client.post("/merchant-icons", data={"merchant": "Netflix"},
                files={"file": ("n.png", PNG, "image/png")})  # fmt: skip
    icon = mi.lookup("NETFLIX.COM")
    assert icon is not None and icon.custom


def _bill(run, provider, name, merchant):
    return run(
        provider.bills.create_bill,
        Bill(
            id=uuid4(),
            user_id=OWNER_USER_ID,
            name=name,
            merchant_name=merchant,
            expected_amount=Decimal("15.49"),
            frequency=BillFrequency.MONTHLY,
            due_day=5,
            next_due_date=date.today() + timedelta(days=5),
        ),
    )


def test_logos_on_bills_transactions_and_dashboard(client, run, provider) -> None:
    _bill(run, provider, "Netflix", "NETFLIX")
    _bill(run, provider, "Rent", "LANDLORD LLC")
    acc = _account(run, provider)
    _tx(run, provider, acc, "GOOGLE*SPOTIFY MUSIC 650", "-11.99", merchant_name="Spotify")

    bills = client.get("/bills").text
    assert bills.count('src="/static/merchants/netflix.svg"') >= 2  # upcoming + recurring
    assert "kashLogoFailed(this)" in bills  # a broken image falls back to the normal icon
    assert '"icon": null' not in bills or "LANDLORD" in bills  # unknown merchant: category icon
    assert 'src="/static/merchants/spotify.svg"' in client.get("/transactions").text
    dashboard = client.get("/").text
    assert 'src="/static/merchants/netflix.svg"' in dashboard  # upcoming bills card
    assert 'src="/static/merchants/spotify.svg"' in dashboard  # recent transactions
    assert client.get("/static/merchants/netflix.svg").status_code == 200


def test_transaction_popup_can_set_a_merchant_icon(client, run, provider) -> None:
    acc = _account(run, provider)
    tx = _tx(run, provider, acc, "Point Of Sale Withdrawal / PRICERITE BRIDGEPORT S1", "-40",
             merchant_name="Pricerite Bridgeport")  # fmt: skip
    other = _tx(
        run, provider, acc, "PRICERITE STRATFORD", "-12", merchant_name="Pricerite Stratford"
    )
    info = mi.transaction_info(tx)
    assert info == {"merchant": "PRICERITE BRIDGEPORT", "icon": None}  # pre-filled, editable
    page = client.get("/transactions").text
    assert "Merchant icon" in page and "PRICERITE BRIDGEPORT" in page  # passed to openTxModal

    # Shortened to the brand, the upload covers every store.
    client.post("/merchant-icons", data={"merchant": "pricerite"},
                files={"file": ("p.png", PNG, "image/png")})  # fmt: skip
    for t in (tx, other):
        icon = mi.for_transaction(t)
        assert icon is not None and icon.custom
    assert mi.transaction_info(other)["merchant"] == "PRICERITE"  # remove/replace that one
    assert client.get("/transactions").text.count("/merchant-icons/") >= 2


def test_built_in_logo_is_shown_in_the_popup_info(client, run, provider) -> None:
    acc = _account(run, provider)
    tx = _tx(run, provider, acc, "NETFLIX.COM 866", "-15.49", merchant_name="Netflix")
    info = mi.transaction_info(tx)
    assert info["merchant"] == "NETFLIX" and info["icon"]["title"] == "Netflix"
    assert info["icon"]["custom"] is False
