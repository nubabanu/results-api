# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Swagger UI at /docs under a strict Content Security Policy.

FastAPI's built-in page runs an inline script and loads Swagger UI from a CDN
without integrity hashes, so a CSP for it would need 'unsafe-inline'. This page
keeps its one line of script in a same-origin file and pins both CDN files by
version and SHA-256 (subresource integrity): a changed file is refused by the browser.
"""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, Response

SWAGGER_UI = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
SWAGGER_JS = f"{SWAGGER_UI}/swagger-ui-bundle.js"
SWAGGER_CSS = f"{SWAGGER_UI}/swagger-ui.css"
# SHA-256 of both files as listed by https://data.jsdelivr.com/v1/packages/npm/swagger-ui-dist@5.36.0
SWAGGER_JS_SRI = "sha256-sWTFoiU15A2uCMACcWdKZ+Q37BlQmMVfzt+P+sesPIg="
SWAGGER_CSS_SRI = "sha256-frn1oSXkvJs/C3GGm2bRo9fFAfly9T1E75HCrmxb2l4="

CSP = (
    f"default-src 'none'; script-src 'self' {SWAGGER_JS}; style-src {SWAGGER_CSS}; "
    "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

PAGE = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>results-api</title>
<link rel="stylesheet" href="{SWAGGER_CSS}" integrity="{SWAGGER_CSS_SRI}" crossorigin="anonymous">
</head>
<body>
<div id="swagger-ui"></div>
<script src="{SWAGGER_JS}" integrity="{SWAGGER_JS_SRI}" crossorigin="anonymous"></script>
<script src="/docs/init.js"></script>
</body>
</html>
"""
INIT_SCRIPT = 'SwaggerUIBundle({ url: "/openapi.json", dom_id: "#swagger-ui" });\n'

router = APIRouter(prefix="/docs", include_in_schema=False)


@router.get("")
def page() -> HTMLResponse:
    return HTMLResponse(PAGE)


@router.get("/init.js")
def init_script() -> Response:
    return Response(INIT_SCRIPT, media_type="text/javascript")
