"""
Character card API router (M1-B). Read-only.

Endpoints (all require X-Auth-Token):
  GET /api/characters                  - summary list + discovery errors
  GET /api/characters/{card_id}        - full card (instruction, reminder, initial messages)
  GET /api/characters/{card_id}/media?kind=avatar|background
                                       - the image file itself (404 if unset or missing)

Dependencies: companion.core.characters + routers.common only.
Interface: create_characters_router(config, cards_dir=None) -> APIRouter.
cards_dir defaults to the core default; tests inject temporary dirs.
"""

from fastapi import APIRouter, Depends, HTTPException, Query

from companion.core import characters as C, artwork as A
from companion.routers.common import make_auth_dependency


def _summary(card: C.CharacterCard) -> dict:
    return {
        "id": card.id,
        "name": card.name,
        "display_name": card.raw.get("display_name"),
        "artwork": card.raw.get("artwork", {}),
        "legacy_display": A.display_slot(card) if A.display_slot(card) and card.media_path(A.display_slot(card)) else None,
        "tagline": card.tagline,
        "temperature": card.temperature,
        "has_reminder": bool(card.reminder),
        "initial_message_count": len(card.initial_messages),
        "has_avatar": card.media_path("avatar") is not None,
        "has_background": card.media_path("background") is not None,
    }


def _detail(card: C.CharacterCard) -> dict:
    d = _summary(card)
    d.update({
        "instruction": card.instruction,
        "reminder": card.reminder,
        "initial_messages": card.initial_messages,
    })
    return d


def create_characters_router(config: dict, cards_dir=None) -> APIRouter:
    auth = make_auth_dependency(config.get("env", {}).get("ui_auth_token", ""))
    router = APIRouter(prefix="/api", tags=["characters"], dependencies=[Depends(auth)])

    def _load(card_id: str) -> C.CharacterCard:
        try:
            return C.load_card(card_id, cards_dir)
        except C.CardError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @router.get("/characters")
    def list_cards():
        cards, errors = C.discover_cards(cards_dir)
        return {"cards": [_summary(c) for c in cards], "errors": errors}

    @router.get("/characters/{card_id}")
    def get_card(card_id: str):
        return _detail(_load(card_id))

    @router.get("/characters/{card_id}/media")
    def card_media(card_id: str, kind: str = Query(default="avatar")):
        if kind not in A.CHARACTER_SLOTS:
            raise HTTPException(status_code=400, detail="Invalid artwork slot")
        path = _load(card_id).media_path(kind)
        if not path:
            raise HTTPException(status_code=404, detail=f"{kind} image not found for card {card_id!r}")
        from fastapi.responses import Response
        try:
            with open(path, 'rb') as stream:
                data = stream.read(A.LIMIT + 1)
        except OSError:
            raise HTTPException(404, 'Artwork unavailable') from None
        mime = A.media_type(data)
        if not mime or len(data) > A.LIMIT:
            raise HTTPException(404, 'Artwork unavailable')
        return Response(data, media_type=mime, headers={'X-Content-Type-Options': 'nosniff',
                        'Content-Security-Policy': "default-src 'none'; sandbox", 'Cache-Control': 'no-store'})

    return router
