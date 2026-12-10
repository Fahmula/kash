"""Category and category-group management."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from kash.domain.models import Category, CategoryGroup, GroupKind
from kash.web.deps import CurrentProfile, Provider, get_templates, in_profile, redirect_to

router = APIRouter()

DEFAULT_COLOR = "#64748b"


@router.get("/categories", response_class=HTMLResponse)
async def categories(
    request: Request, provider: Provider, profile_id: CurrentProfile
) -> HTMLResponse:
    """All category groups and categories (including hidden ones)."""
    return get_templates(request).TemplateResponse(
        request=request,
        name="pages/categories.html",
        context={
            "active_page": "categories",
            "groups": await provider.categories.list_groups(profile_id),
            "categories": await provider.categories.list_categories(
                profile_id, include_hidden=True
            ),
        },
    )


@router.post("/categories/new")
async def create_category(
    provider: Provider,
    profile_id: CurrentProfile,
    name: Annotated[str, Form()],
    group_id: Annotated[UUID, Form()],
    icon: Annotated[str, Form()] = "tag",
    color: Annotated[str, Form()] = DEFAULT_COLOR,
) -> RedirectResponse:
    """Create a category inside a group."""
    group = in_profile(await provider.categories.get_group(group_id), profile_id)
    if name.strip() and group:
        await provider.categories.create_category(
            Category(
                id=uuid4(),
                user_id=profile_id,
                group_id=group_id,
                name=name.strip(),
                icon=icon.strip() or "tag",
                color=color.strip() or DEFAULT_COLOR,
            )
        )
    return redirect_to("/categories")


@router.post("/categories/groups/new")
async def create_category_group(
    provider: Provider,
    profile_id: CurrentProfile,
    name: Annotated[str, Form()],
    icon: Annotated[str, Form()] = "folder",
    color: Annotated[str, Form()] = DEFAULT_COLOR,
    kind: Annotated[str, Form()] = GroupKind.EXPENSE.value,
) -> RedirectResponse:
    """Create a category group at the end of the list."""
    if name.strip():
        groups = await provider.categories.list_groups(profile_id)
        await provider.categories.create_group(
            CategoryGroup(
                id=uuid4(),
                user_id=profile_id,
                name=name.strip(),
                icon=icon.strip() or "folder",
                color=color.strip() or DEFAULT_COLOR,
                kind=_kind(kind) or GroupKind.EXPENSE,
                sort_order=max((g.sort_order for g in groups), default=0) + 1,
            )
        )
    return redirect_to("/categories")


@router.post("/categories/{cat_id}/update")
async def update_category(
    request: Request, cat_id: UUID, provider: Provider, profile_id: CurrentProfile
) -> RedirectResponse:
    """Edit a category's name, icon, color, group, and flags."""
    cat = in_profile(await provider.categories.get_category(cat_id), profile_id)
    if not cat:
        return redirect_to("/categories")

    form = await request.form()
    cat.name = str(form.get("name") or cat.name).strip()
    cat.icon = str(form.get("icon") or cat.icon).strip()
    cat.color = str(form.get("color") or cat.color).strip()
    if form.get("group_id"):
        try:
            group = await provider.categories.get_group(UUID(str(form.get("group_id"))))
        except ValueError:
            group = None
        if group is not None and in_profile(group, profile_id):
            cat.group_id = group.id
    cat.is_transfer = bool(form.get("is_transfer"))
    cat.is_hidden = bool(form.get("is_hidden"))
    await provider.categories.update_category(cat)
    return redirect_to("/categories")


@router.post("/categories/{cat_id}/hide")
async def toggle_hide_category(
    cat_id: UUID, provider: Provider, profile_id: CurrentProfile
) -> RedirectResponse:
    """Toggle whether a category is hidden."""
    cat = in_profile(await provider.categories.get_category(cat_id), profile_id)
    if cat:
        cat.is_hidden = not cat.is_hidden
        await provider.categories.update_category(cat)
    return redirect_to("/categories")


@router.post("/categories/{cat_id}/delete")
async def delete_category(
    cat_id: UUID, provider: Provider, profile_id: CurrentProfile
) -> RedirectResponse:
    """Delete a category; its transactions become uncategorized."""
    if in_profile(await provider.categories.get_category(cat_id), profile_id):
        await provider.categories.delete_category(cat_id)
    return redirect_to("/categories")


@router.post("/categories/groups/{group_id}/update")
async def update_category_group(
    group_id: UUID,
    provider: Provider,
    profile_id: CurrentProfile,
    name: Annotated[str, Form()] = "",
    kind: Annotated[str, Form()] = "",
) -> RedirectResponse:
    """Rename a category group, or change what its categories count as (income,
    spending, or a business's cost of goods sold)."""
    group = in_profile(await provider.categories.get_group(group_id), profile_id)
    if group and (name.strip() or _kind(kind)):
        group.name = name.strip() or group.name
        group.kind = _kind(kind) or group.kind
        await provider.categories.update_group(group)
    return redirect_to("/categories")


def _kind(value: str) -> GroupKind | None:
    try:
        return GroupKind(value)
    except ValueError:
        return None
