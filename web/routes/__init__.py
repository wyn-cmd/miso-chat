# One module per area of the API. make_app builds each one from the context it shares, and install() adds its router.
from web.routes import (
    account,
    admin_settings,
    admin_users,
    admin_views,
    auth,
    backup,
    branches,
    catalog,
    character_life,
    characters,
    chat,
    common,
    credits,
    gallery,
    groups,
    memory,
    minigames,
    novels,
    pages,
    palace,
    personas,
    tensions,
    twofa,
    voice,
    worlds,
)

# common first: it puts the helpers the others share on the context.
MODULES = (
    common,
    pages,
    admin_views,
    auth,
    gallery,
    account,
    voice,
    credits,
    catalog,
    groups,
    worlds,
    novels,
    tensions,
    chat,
    minigames,
    memory,
    personas,
    admin_settings,
    admin_users,
    twofa,
    backup,
    characters,
    palace,
    branches,
    character_life,
)


def install(app, ctx):
    for module in MODULES:
        app.include_router(module.build(ctx))
