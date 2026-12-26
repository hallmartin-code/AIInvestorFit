"""TEN Capital design system for the Streamlit app.

Ports the brand's dark-navy one-pager design onto Streamlit: the tri-colour
logo mark, the Sora / Inter / JetBrains Mono type stack, the gradient hairline
above the card, and the ambient three-point glow that echoes the three figures
in the logo.

**Maintenance note.** Streamlit exposes no public styling API, so the rules below
reach into its DOM via ``data-testid`` attributes. Those are internal and can
change between Streamlit releases, which is why every one of them lives in this
one file and why ``streamlit`` is pinned in requirements.txt. If the app ever
renders unstyled, this is the file to fix — nothing else needs to change.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import streamlit as st

# --------------------------------------------------------------------------- #
# Design tokens - the single source of truth, mirrored in .streamlit/config.toml
# --------------------------------------------------------------------------- #

TOKENS = {
    "navy_950": "#0B1526",
    "navy_900": "#101E33",
    "navy_800": "#16283F",
    "navy_700": "#1E354F",
    "coral": "#EE5A4E",
    "coral_soft": "#F0776C",
    "amber": "#F3A22A",
    "teal": "#35BEBB",
    "ink_100": "#F3F6FA",
    "ink_300": "#C4D0E0",
    "ink_500": "#7E90A8",
    "ink_600": "#5C6E86",
    "good": "#35BEBB",
    "warn": "#F3A22A",
    "bad": "#EE5A4E",
}

# The app's public directory. Streamlit serves it at STATIC_URL when
# server.enableStaticServing is on; the same files are read from disk for the
# browser tab icon and the inline header mark.
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
BRAND_MARK_SVG = STATIC_DIR / "favicon.svg"
BRAND_MARK_PNG = STATIC_DIR / "favicon-192.png"
STATIC_URL = "/app/static"


def _load_brand_mark() -> str:
    """The logo as inline SVG, sized by CSS.

    Regenerate with ``python tools/build_brand_assets.py``; that script is also
    what produces the favicon set, so the tab icon and the header mark are always
    the same artwork.
    """
    try:
        svg = BRAND_MARK_SVG.read_text(encoding="utf-8")
    except OSError:  # pragma: no cover - asset is committed
        return ""
    return svg.replace("<svg ", '<svg class="tc-mark" ', 1).replace(
        'width="100" height="100" ', ""
    )


BRAND_MARK = _load_brand_mark()

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Sora:wght@400;600;700;800&family=Inter:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap');

:root{
  --navy-950:#0B1526; --navy-900:#101E33; --navy-800:#16283F; --navy-700:#1E354F;
  --coral:#EE5A4E; --coral-soft:#F0776C; --amber:#F3A22A; --teal:#35BEBB;
  --ink-100:#F3F6FA; --ink-300:#C4D0E0; --ink-500:#7E90A8; --ink-600:#5C6E86;
}

/* ---- app shell -------------------------------------------------------- */

.stApp, [data-testid="stAppViewContainer"]{
  background: var(--navy-950);
  font-family:'Inter',system-ui,-apple-system,sans-serif;
  color: var(--ink-100);
}

/* the ambient tri-colour glow that echoes the logo's three figures */
[data-testid="stAppViewContainer"]::before{
  content:""; position:fixed; inset:0; pointer-events:none; z-index:0;
  background:
    radial-gradient(480px 380px at 14% 8%, rgba(238,90,78,.16), transparent 60%),
    radial-gradient(480px 380px at 86% 6%, rgba(243,162,42,.13), transparent 60%),
    radial-gradient(560px 420px at 50% 100%, rgba(53,190,187,.14), transparent 60%);
}

[data-testid="stHeader"]{ background: transparent; }
[data-testid="stToolbar"]{ right: 8px; }
#MainMenu, footer{ visibility: hidden; }

[data-testid="stMainBlockContainer"], .block-container{
  position: relative; z-index: 1;
  max-width: 720px; padding-top: 3rem; padding-bottom: 3rem;
}
.tc-wide [data-testid="stMainBlockContainer"], .tc-wide .block-container{ max-width: 100%; }

/* ---- typography ------------------------------------------------------- */

h1,h2,h3,h4{ font-family:'Sora',sans-serif; color: var(--ink-100); }
p, li, label, span, div{ color: var(--ink-300); }

.tc-brand{ display:flex; align-items:center; gap:12px; margin-bottom:26px; padding-left:4px; }
.tc-mark{ width:34px; height:34px; flex-shrink:0; }
.tc-word{
  font-family:'Sora',sans-serif; font-weight:800; font-size:15px;
  letter-spacing:.04em; line-height:1.15; color:var(--ink-100); text-transform:uppercase;
}
.tc-word span{
  display:block; font-weight:600; font-size:10px; letter-spacing:.22em;
  color:var(--ink-500); margin-top:2px;
}

.tc-eyebrow{
  display:flex; align-items:center; gap:8px; font-family:'JetBrains Mono',monospace;
  font-size:11px; letter-spacing:.14em; text-transform:uppercase;
  color:var(--teal); margin-bottom:14px;
}
.tc-eyebrow::before{
  content:""; width:6px; height:6px; border-radius:50%; background:var(--teal);
  box-shadow:0 0 0 3px rgba(53,190,187,.18);
}

.tc-h1{
  font-family:'Sora',sans-serif; font-size:28px; font-weight:700; line-height:1.25;
  margin:0 0 12px; letter-spacing:-.01em; color:var(--ink-100);
}
.tc-h1 .arrow{ color:var(--ink-500); font-weight:400; margin:0 4px; }
.tc-h1 .to{
  background:linear-gradient(90deg,var(--coral-soft),var(--amber));
  -webkit-background-clip:text; background-clip:text; color:transparent;
}
.tc-lede{ color:var(--ink-300); font-size:15px; line-height:1.6; margin:0 0 26px; max-width:46ch; }

/* ---- the card --------------------------------------------------------- */

/* An unclosed <div> from st.markdown cannot wrap later widgets -- Streamlit
   puts every element in its own container. So the card is the real container
   element, selected via a marker its child markdown drops in. The `>` chain
   pins the match to the immediate container, not its ancestors. */
[data-testid="stVerticalBlock"]:has(
  > [data-testid="stElementContainer"] > [data-testid="stMarkdown"] .tc-card-marker
){
  background:linear-gradient(180deg,var(--navy-900) 0%,var(--navy-800) 100%);
  border:1px solid var(--navy-700); border-radius:20px;
  padding:38px 40px 32px;
  box-shadow:0 30px 60px -20px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.03);
  position:relative; gap:.6rem;
  /* Streamlit's vertical block is a flex column with align-items:start, which
     shrinks every child to its content width. Stretch makes the controls span
     the card, as the design intends. */
  align-items:stretch;
}
[data-testid="stVerticalBlock"]:has(
  > [data-testid="stElementContainer"] > [data-testid="stMarkdown"] .tc-card-marker
)::after{
  content:""; position:absolute; top:-1px; left:40px; right:40px; height:2px;
  background:linear-gradient(90deg,var(--coral),var(--amber),var(--teal)); border-radius:2px;
}
/* align-items:stretch alone is not enough: Streamlit gives each element
   container an explicit width, which a stretch alignment cannot override. */
[data-testid="stVerticalBlock"]:has(
  > [data-testid="stElementContainer"] > [data-testid="stMarkdown"] .tc-card-marker
) > [data-testid="stElementContainer"]{ width:100% !important; }
.tc-card-marker{ display:none; }

.tc-label{
  font-family:'JetBrains Mono',monospace; font-size:10.5px; letter-spacing:.14em;
  text-transform:uppercase; color:var(--ink-500); margin:6px 0 2px;
}

/* ---- file uploader as the dropzone ------------------------------------ */

[data-testid="stFileUploader"] label,
[data-testid="stFileUploader"] [data-testid="stWidgetLabel"]{ display:none; }

[data-testid="stFileUploaderDropzone"]{
  border:1.5px dashed var(--navy-700) !important;
  border-radius:14px !important;
  background:rgba(255,255,255,.015) !important;
  padding:30px 24px !important;
  transition:border-color .18s ease, background .18s ease;
}
[data-testid="stFileUploaderDropzone"]:hover{
  border-color:var(--teal) !important; background:rgba(53,190,187,.05) !important;
}
[data-testid="stFileUploaderDropzone"] *{ color:var(--ink-300) !important; }
/* Streamlit's stock "200MB per file - PDF, PPTX" copy is replaced with the
   design's wording. The size and formats are interpolated in inject() so this
   can never contradict the configured limit. */
[data-testid="stFileUploaderDropzoneInstructions"] span,
[data-testid="stFileUploaderDropzoneInstructions"] small{ display:none !important; }
[data-testid="stFileUploaderDropzoneInstructions"] > div::after{
  display:block; white-space:pre-line; text-align:left;
  font-family:'Inter',sans-serif; font-size:15px; font-weight:600;
  color:var(--ink-100); line-height:1.5;
}
[data-testid="stFileUploaderDropzoneInstructions"] svg{ fill:var(--ink-500); }
[data-testid="stFileUploaderDropzone"] button{
  background:transparent !important; border:1px solid var(--navy-700) !important;
  color:var(--ink-300) !important; border-radius:8px !important;
}
[data-testid="stFileUploaderFile"]{ color:var(--ink-300) !important; }

/* ---- buttons ---------------------------------------------------------- */

/* Streamlit sizes the button to its label unless the wrapper is stretched too. */
[data-testid="stButton"], [data-testid="stDownloadButton"]{ width:100%; }
.stButton > button, [data-testid="stBaseButton-secondary"]{
  width:100% !important; border-radius:12px; border:1px solid var(--navy-700);
  background:rgba(255,255,255,.02); color:var(--ink-300);
  font-family:'Sora',sans-serif; font-weight:600; font-size:14px; padding:12px 18px;
  transition:border-color .15s ease, color .15s ease, transform .15s ease;
}
.stButton > button:hover{ border-color:var(--teal); color:var(--ink-100); }

[data-testid="stBaseButton-primary"], .stButton > button[kind="primary"]{
  width:100% !important; border:none !important;
  background:linear-gradient(90deg,var(--coral) 0%,var(--coral-soft) 45%,var(--amber) 100%) !important;
  color:#17130E !important; font-family:'Sora',sans-serif; font-weight:700 !important;
  font-size:15px !important; padding:16px 20px !important; border-radius:12px !important;
  box-shadow:0 10px 24px -10px rgba(238,90,78,.45);
}
[data-testid="stBaseButton-primary"]:hover{ filter:brightness(1.06); transform:translateY(-1px); }
[data-testid="stBaseButton-primary"] p{ color:#17130E !important; font-weight:700 !important; }

[data-testid="stDownloadButton"] button{
  width:100% !important;
  background:rgba(53,190,187,.10) !important; border:1px solid var(--teal) !important;
  color:var(--ink-100) !important;
}
/* A download button may also carry the primary kind, whose dark label colour
   is meant for the coral gradient. On the dark teal fill the label must be light. */
[data-testid="stDownloadButton"] button p,
[data-testid="stDownloadButton"] button span,
[data-testid="stDownloadButton"] button div,
[data-testid="stDownloadButton"] [data-testid="stBaseButton-primary"] p{
  color:var(--ink-100) !important;
}
[data-testid="stDownloadButton"] button:hover{ background:rgba(53,190,187,.18) !important; }

/* ---- inputs ----------------------------------------------------------- */

[data-baseweb="select"] > div, [data-testid="stTextInput"] input,
[data-testid="stNumberInput"] input, [data-testid="stTextArea"] textarea{
  background:var(--navy-950) !important; border:1px solid var(--navy-700) !important;
  color:var(--ink-100) !important; border-radius:10px !important;
}
[data-baseweb="select"] svg{ fill:var(--ink-500) !important; }
[data-baseweb="popover"] li{ background:var(--navy-900) !important; color:var(--ink-300) !important; }
[data-baseweb="popover"] li:hover{ background:var(--navy-800) !important; }

/* ---- result tiles ----------------------------------------------------- */

.tc-tiles{ display:flex; gap:8px; margin:4px 0 18px; flex-wrap:wrap; }
.tc-tile{
  flex:1 1 120px; background:rgba(255,255,255,.025); border:1px solid var(--navy-700);
  border-left-width:3px; border-radius:10px; padding:12px 14px;
}
.tc-tile .k{
  font-family:'JetBrains Mono',monospace; font-size:9.5px; letter-spacing:.12em;
  text-transform:uppercase; color:var(--ink-500);
}
.tc-tile .v{ font-family:'Sora',sans-serif; font-weight:700; font-size:19px; margin-top:4px; }

/* ---- progress --------------------------------------------------------- */

.tc-steps{ margin:6px 0 4px; }
.tc-step{
  display:flex; align-items:center; gap:10px; padding:7px 0;
  font-size:13.5px; color:var(--ink-500);
}
.tc-step .dot{
  width:8px; height:8px; border-radius:50%; background:var(--navy-700); flex-shrink:0;
}
.tc-step.active{ color:var(--ink-100); }
.tc-step.active .dot{ background:var(--amber); box-shadow:0 0 0 3px rgba(243,162,42,.18); }
.tc-step.done{ color:var(--ink-300); }
.tc-step.done .dot{ background:var(--teal); }

@media (prefers-reduced-motion: no-preference){
  .tc-step.active .dot{ animation: tc-pulse 1.4s ease-in-out infinite; }
  @keyframes tc-pulse{ 0%,100%{ opacity:1 } 50%{ opacity:.45 } }
}

/* ---- disclosure, chips, footer ---------------------------------------- */

.tc-disclosure{
  margin-top:20px; padding-top:16px; border-top:1px solid var(--navy-700);
  font-size:12px; line-height:1.6; color:var(--ink-500);
}
.tc-disclosure code{
  font-family:'JetBrains Mono',monospace; background:var(--navy-950);
  border:1px solid var(--navy-700); color:var(--ink-300);
  padding:2px 6px; border-radius:5px; font-size:11.5px;
}

.tc-chips{ display:flex; gap:8px; flex-wrap:wrap; margin-top:12px; }
.tc-chip{
  font-family:'JetBrains Mono',monospace; font-size:10.5px; letter-spacing:.06em;
  padding:4px 9px; border-radius:999px; border:1px solid var(--navy-700);
  color:var(--ink-500); background:rgba(255,255,255,.02);
}
.tc-chip.on{ color:var(--teal); border-color:rgba(53,190,187,.4); }
.tc-chip.off{ color:var(--ink-600); }

.tc-footer{
  text-align:center; margin-top:22px; font-family:'JetBrains Mono',monospace;
  font-size:11px; letter-spacing:.08em; color:var(--ink-600); text-transform:uppercase;
}

/* ---- console surface -------------------------------------------------- */

[data-testid="stTabs"] button{ color:var(--ink-500); font-family:'Sora',sans-serif; }
[data-testid="stTabs"] button[aria-selected="true"]{ color:var(--ink-100); }
[data-testid="stTabs"] [data-baseweb="tab-highlight"]{ background:var(--amber); }
[data-testid="stSidebar"]{ background:var(--navy-900); border-right:1px solid var(--navy-700); }
[data-testid="stDataFrame"], [data-testid="stTable"]{ border-radius:10px; overflow:hidden; }
[data-testid="stMetricValue"]{ font-family:'Sora',sans-serif; color:var(--ink-100); }
hr{ border-color:var(--navy-700); }

/* keyboard users must be able to see where they are */
:focus-visible{ outline:2px solid var(--teal) !important; outline-offset:2px; }

@media (max-width:520px){
  .tc-card{ padding:28px 22px 6px; } .tc-card-body{ padding:0 22px 24px; }
  .tc-h1{ font-size:23px; }
}
</style>
"""


_FAVICON_LINKS = f"""
<link rel="icon" type="image/svg+xml" href="{STATIC_URL}/favicon.svg">
<link rel="icon" type="image/png" sizes="32x32" href="{STATIC_URL}/favicon-32.png">
<link rel="icon" type="image/png" sizes="16x16" href="{STATIC_URL}/favicon-16.png">
<link rel="apple-touch-icon" sizes="180x180" href="{STATIC_URL}/favicon-180.png">
<link rel="manifest" href="{STATIC_URL}/site.webmanifest">
<meta name="theme-color" content="{TOKENS['navy_950']}">
"""


def inject(wide: bool = False, upload_hint: str = "") -> None:
    """Load fonts, favicons and the design system. Safe to call on every rerun."""
    # Streamlit's page_icon already sets the tab icon; these add the higher-res
    # and platform-specific variants (apple-touch, manifest, theme colour).
    st.markdown(_FAVICON_LINKS, unsafe_allow_html=True)
    st.markdown(_CSS, unsafe_allow_html=True)
    hint = upload_hint or "Click to choose a file"
    st.markdown(
        "<style>[data-testid='stFileUploaderDropzoneInstructions'] > div::after{"
        f'content:"{hint}";' "}</style>",
        unsafe_allow_html=True,
    )
    if wide:
        st.markdown(
            "<style>[data-testid='stMainBlockContainer'],.block-container"
            "{max-width:100% !important;}</style>",
            unsafe_allow_html=True,
        )


_TYPE_LABELS = {
    "pdf": ".pdf", "pptx": ".pptx", "ppt": ".ppt", "docx": ".docx", "doc": ".doc",
    "json": ".json", "csv": ".csv",
}


def upload_hint_text(types, max_mb: Optional[int] = None, lead: str = "Click to choose a file") -> str:
    """The two-line dropzone hint for one uploader, from the types it accepts."""
    listed = "  \u00b7  ".join(_TYPE_LABELS.get(t.lower().lstrip("."), "." + t.lower().lstrip(".")) for t in types)
    tail = f"  \u00b7  up to {max_mb} MB" if max_mb else ""
    # \\A is the CSS newline escape, so the hint renders on two lines.
    return f"{lead}\\A {listed}{tail}"


def uploader_hint(key: str, types, max_mb: Optional[int] = None, lead: str = "Click to choose a file") -> None:
    """Give the uploader with this ``key`` a hint naming the types it accepts.

    Streamlit marks a keyed element's container with ``st-key-<key>``, so the
    rule beats the page-wide default hint for that one uploader only.
    """
    hint = upload_hint_text(types, max_mb, lead).replace('"', "")
    st.markdown(
        f"<style>.st-key-{key} [data-testid='stFileUploaderDropzoneInstructions'] > div::after"
        f'{{content:"{hint}" !important;}}</style>',
        unsafe_allow_html=True,
    )


def brand_lockup() -> None:
    st.markdown(
        f'<div class="tc-brand">{BRAND_MARK}'
        '<div class="tc-word">Ten Capital<span>Network</span></div></div>',
        unsafe_allow_html=True,
    )


@contextmanager
def card(eyebrow: str, heading_html: str, lede: Optional[str] = None):
    """The hero card. Widgets written inside the ``with`` block sit inside it."""
    container = st.container()
    with container:
        lede_html = f'<p class="tc-lede">{lede}</p>' if lede else ""
        st.markdown(
            '<div class="tc-card-marker"></div>'
            f'<div class="tc-eyebrow">{eyebrow}</div>'
            f'<h1 class="tc-h1">{heading_html}</h1>{lede_html}',
            unsafe_allow_html=True,
        )
        yield container


def label(text: str) -> None:
    st.markdown(f'<div class="tc-label">{text}</div>', unsafe_allow_html=True)


def tiles(items) -> None:
    """items: iterable of (label, value, accent colour)."""
    cells = "".join(
        f'<div class="tc-tile" style="border-left-color:{color}">'
        f'<div class="k">{key}</div><div class="v" style="color:{color}">{value}</div></div>'
        for key, value, color in items
    )
    st.markdown(f'<div class="tc-tiles">{cells}</div>', unsafe_allow_html=True)


def steps(stages, current: int) -> None:
    """Render the staged progress list. ``current`` is the running stage index."""
    rows = []
    for index, name in enumerate(stages):
        state = "done" if index < current else ("active" if index == current else "")
        rows.append(f'<div class="tc-step {state}"><span class="dot"></span>{name}</div>')
    st.markdown(f'<div class="tc-steps">{"".join(rows)}</div>', unsafe_allow_html=True)


def chips(items) -> None:
    """items: iterable of (text, is_on)."""
    html = "".join(
        f'<span class="tc-chip {"on" if on else "off"}">{text}</span>' for text, on in items
    )
    st.markdown(f'<div class="tc-chips">{html}</div>', unsafe_allow_html=True)


def disclosure(html: str) -> None:
    st.markdown(f'<div class="tc-disclosure">{html}</div>', unsafe_allow_html=True)


def footer(text: str = "Powered by TEN Capital Network") -> None:
    st.markdown(f'<div class="tc-footer">{text}</div>', unsafe_allow_html=True)


__all__ = [
    "BRAND_MARK",
    "BRAND_MARK_PNG",
    "STATIC_URL",
    "TOKENS",
    "brand_lockup",
    "card",
    "chips",
    "disclosure",
    "footer",
    "inject",
    "label",
    "steps",
    "tiles",
]
