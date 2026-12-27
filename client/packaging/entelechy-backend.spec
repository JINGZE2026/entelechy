# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Entelechy desktop backend sidecar.

Build:
    pyinstaller --noconfirm --clean client/packaging/entelechy-backend.spec

Output:
    dist/entelechy-backend            (single-file executable)

The resulting binary is copied to client/src-tauri/binaries/ and renamed with
the Rust target triple so that Tauri can pick it up as a sidecar.
"""
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
SPEC_DIR = Path(os.path.abspath(SPECPATH))          # client/packaging
CLIENT_DIR = SPEC_DIR.parent                        # client
PROJECT_ROOT = CLIENT_DIR.parent                    # repository root
ENTRY = str(SPEC_DIR / "backend_entry.py")

# --------------------------------------------------------------------------
# Data files: builtin skills + any packaged non-python assets
# --------------------------------------------------------------------------
datas = []
skills_dir = PROJECT_ROOT / "entelechy" / "skills" / "builtin"
if skills_dir.is_dir():
    for skill_file in skills_dir.rglob("*"):
        if skill_file.is_file() and not skill_file.name.startswith("."):
            rel_parent = skill_file.parent.relative_to(PROJECT_ROOT)
            datas.append((str(skill_file), str(rel_parent)))

# Standalone Playwright worker script: spawned with the managed browser venv's
# own Python so compiled deps never need to match the frozen sidecar ABI.
browser_worker = PROJECT_ROOT / "entelechy" / "browser" / "worker.py"
if browser_worker.is_file():
    datas.append((str(browser_worker), "entelechy/browser"))

# Standalone stdlib-only worker for sandboxed local plugins (P4). It must be a
# real file on disk because the sandboxed subprocess runs outside PyInstaller.
plugin_worker = PROJECT_ROOT / "entelechy" / "core" / "plugin_worker.py"
if plugin_worker.is_file():
    datas.append((str(plugin_worker), "entelechy/core"))

# python-pptx loads its notes/theme XML templates via
#   os.path.join(os.path.dirname(__file__), "..", "templates", "<name>.xml")
# where dirname(__file__) is "<bundle>/pptx/oxml". PyInstaller collects the
# templates data directory but does NOT create the oxml package directory in
# onedir/onefile bundles; open(".../pptx/oxml/../templates/notes.xml") then
# fails with FileNotFoundError (swallowed by callers), silently dropping
# speaker notes in the frozen desktop backend. Bundle one oxml file so the
# directory exists at runtime.
try:
    import pptx as _pptx  # noqa: F401
    _pptx_oxml = Path(_pptx.__file__).parent / "oxml" / "__init__.py"
    if _pptx_oxml.is_file():
        datas.append((str(_pptx_oxml), "pptx/oxml"))
except Exception:
    pass

# The backend serves this build to paired phones in LAN mode. Tauri still uses
# its own bundled copy for the native desktop WebView.
web_dist = CLIENT_DIR / "dist"
if (web_dist / "index.html").is_file():
    datas.append((str(web_dist), "client/dist"))

# --------------------------------------------------------------------------
# Hidden imports
# --------------------------------------------------------------------------
hiddenimports = []
# The whole entelechy package: routes/tools are referenced indirectly.
# `web_ui` depends on gradio which is intentionally NOT shipped in the desktop
# sidecar (the Tauri UI replaces it), so it is filtered out here.
_SKIP_SUBMODULES = {"entelechy.web_ui"}
hiddenimports += [
    m for m in collect_submodules("entelechy") if m not in _SKIP_SUBMODULES
]
# uvicorn resolves its loop/protocol implementations by string name.
hiddenimports += [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
]
# websocket-client is imported lazily inside gateway bot threads (wecom/feishu).
# websocket-client has changed its internal module layout across releases.
# Only include modules that actually exist in the build environment; missing
# hidden imports turn an otherwise healthy sidecar build into noisy false
# failures.
try:
    import importlib.util as _importlib_util
    for _module in ("websocket", "websocket._http", "websocket._url"):
        if _importlib_util.find_spec(_module) is not None:
            hiddenimports.append(_module)
except (ImportError, ModuleNotFoundError, ValueError):
    pass
# Optional runtime deps that are imported lazily inside feature modules.
# They are added only when present in the build environment, so a slim build
# still succeeds (the corresponding feature degrades gracefully at runtime).
for optional in (
    "docx",           # .docx parsing
    "multipart",      # fastapi file uploads
    "structlog",      # structured logging
    "prometheus_client",
    "bs4",            # html parsing (tools.browser, unguarded import)
    "aiohttp",        # webhook gateway
    "yaml",
    "toml",
    "psutil",
    "PyPDF2",         # pdf parsing
    "fitz",           # PyMuPDF PDF page rendering (legacy import name)
    "pymupdf",        # PyMuPDF PDF page rendering (new import name)
    "PIL",            # image handling
    "pptx",           # .pptx parsing
    "openpyxl",       # .xlsx parsing
    # W12: office/data analysis (pandas + matplotlib) is shipped in the sidecar
    "pandas",
    "matplotlib",
    "matplotlib.pyplot",
    "numpy",
    "imageio_ffmpeg",  # static ffmpeg for offline video generation (P2-4)
    "qrcode",          # QR code generation for remote LAN pairing (P2-2)
    "cryptography",    # WeCom callbacks and iLink AES media uploads
):
    try:
        __import__(optional)
        hiddenimports.append(optional)
    except Exception:
        pass

# Bundle the static ffmpeg binary shipped inside imageio_ffmpeg so the frozen
# sidecar can encode video without a system ffmpeg install.
try:
    import imageio_ffmpeg as _iiff

    _iiff_bin = os.path.join(os.path.dirname(_iiff.__file__), "binaries")
    if os.path.isdir(_iiff_bin):
        datas.append((_iiff_bin, "imageio_ffmpeg/binaries"))
except Exception:
    pass

# --------------------------------------------------------------------------
# Exclusions: keep the sidecar small (no GUI/science stack in the backend)
# --------------------------------------------------------------------------
excludes = [
    # GUI / notebook stacks are never used by the headless sidecar
    "tkinter",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "IPython",
    "jupyter",
    "notebook",
    # heavyweight optional integrations, deliberately not shipped
    "gradio",
    "entelechy.web_ui",
    "plotly",
    "numpy.f2py",
    "playwright",
    "sentence_transformers",
    "torch",
    "transformers",
    "lark_oapi",
    # dev-only
    "pytest",
    "sphinx",
    "setuptools._distutils",
]

block_cipher = None

a = Analysis(
    [ENTRY],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="entelechy-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX breaks macOS codesigning / notarization
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,       # headless sidecar; Tauri hides the console on Windows
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,   # inherit the building machine's arch
    codesign_identity=None,
    entitlements_file=None,
)

# Onedir collect: avoids extracting the whole archive to a temp directory on
# every launch (onefile bootloader ~1.7s + decompression overhead).  The
# directory is bundled as a Tauri resource under Contents/Resources/backend/.
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="entelechy-backend",
)
