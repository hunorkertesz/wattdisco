"""The pages, and who may ask for them: only the app's own pages, never another website."""

import logging

from fastapi import HTTPException
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers

log = logging.getLogger(__name__)


FONT_CACHE_S = 7 * 24 * 3600


class WebFiles(StaticFiles):
    """Static files from wattdisco/web. Design references are never served, even if one lands there."""

    async def get_response(self, path: str, scope):
        if path.replace("\\", "/").split("/")[0] == "design":
            raise HTTPException(status_code=404)
        response = await super().get_response(path, scope)
        # Pages and scripts are checked again on every load, so an update shows at once. The bundled fonts
        # only change with an update and every page needs them before it draws text: kept for a week.
        fonts = path.replace("\\", "/").startswith("fonts/") and response.status_code == 200
        response.headers["Cache-Control"] = f"max-age={FONT_CACHE_S}" if fonts else "no-cache"
        return response


LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


class SameSiteOnly:
    """Only the app's own pages may talk to the local server, not another website open in the rider's browser.

    A request from another site carries that site's Origin, which must be the address asked for. With `local_only`
    (the server listens on this computer only) that address must be this computer's own name too, so a site can't
    get in by pointing its own name here. A request without an Origin is a plain page visit (or not a browser).
    """

    def __init__(self, app, local_only: bool = False) -> None:
        self.app = app
        self.local_only = local_only

    def allowed(self, headers: Headers) -> bool:
        host = headers.get("host", "").lower()
        name = host if host.endswith("]") else host.rsplit(":", 1)[0]
        if self.local_only and name not in LOOPBACK:
            return False
        origin = headers.get("origin")
        return origin is None or origin.lower() in (f"http://{host}", f"https://{host}")

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket") and not self.allowed(Headers(scope=scope)):
            log.warning("refused a request from another site")
            if scope["type"] == "websocket":
                await receive()  # the connect message; closing before accepting answers 403
                await send({"type": "websocket.close", "code": 1008})
            else:
                await Response("Not from Watt Disco", status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
