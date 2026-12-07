"""The page frame shared by every page: one rail, one main column."""

from webui.page import SYMBOLS, e, nav

SYNTHETIC_NOTE = ('<p class="syn"><b>Synthetic demo data</b>Rows marked Synthetic were built by '
                  '<code>demo/make_demo.py</code>. Not a real project.</p>')


def shell(title: str, current: str, body: str, *, live: bool = False, synthetic: bool = False,
          skip: str = "Skip to the page", rail: str = "") -> str:
    """`rail`: extra rail content under the page links (the detail page lists every
    investigation there)."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>{e(title)} · Witness</title>
<link rel="stylesheet" href="/static/app.css">
<script src="/static/app.js" defer></script>
</head>
<body{' data-live="4000"' if live else ''}>
{SYMBOLS}
<a class="skip" href="#main">{e(skip)}</a>
<div class="shell">
<nav class="rail" aria-label="Witness">
  <a class="mark" href="/">Witness</a>
  {nav(current)}
  {rail}
  {SYNTHETIC_NOTE if synthetic else ''}
</nav>
<main id="main">
{body}
</main>
</div>
</body>
</html>"""


def token_field(token: str) -> str:
    return f'<input type="hidden" name="token" value="{e(token)}">'
