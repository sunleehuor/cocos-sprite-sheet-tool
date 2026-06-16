#!/usr/bin/env python3
"""
Sprite Sheet Atlas Generator
=============================

A desktop application for slicing sprite sheets into grid-based frames and
exporting atlases:
  - Cocos2d-x: TexturePacker-compatible sprites.plist + sprites.png
  - Cocos Creator 3.x: individual per-frame PNGs + atlas_index.json
    (Creator's asset-db cannot import hand-written plist atlases, so this
    exporter sidesteps that importer entirely; see CocosCreatorExporter
    docstring for details and editor usage instructions)
Unity and JSON Atlas remain placeholders, ready to be implemented using the
same BaseExporter pattern.

Dependencies:
    pip install pillow tkinterdnd2

Build (Windows/macOS/Linux, one-file, no console window):
    pyinstaller --onefile --windowed app.py

Author: Generated for the "Sprite Sheet Atlas Generator" project.
Python: 3.11+
"""

from __future__ import annotations

import shutil
import traceback
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import (
    BOTH,
    LEFT,
    RIGHT,
    TOP,
    BOTTOM,
    X,
    Y,
    Canvas,
    Frame,
    StringVar,
    Tk,
    filedialog,
    messagebox,
    ttk,
)
from typing import  Dict, List, Optional, Tuple

from PIL import Image, ImageTk

# ---------------------------------------------------------------------------
# Optional drag & drop support (tkinterdnd2). The app must still run even if
# the dependency is missing, just without DnD capability.
# ---------------------------------------------------------------------------
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _DND_AVAILABLE = True
except ImportError:  # pragma: no cover - environment without tkinterdnd2
    _DND_AVAILABLE = False

    class TkinterDnD:  # type: ignore[no-redef]
        """Fallback stub so the rest of the module can still reference it."""

        class Tk(Tk):
            pass

    DND_FILES = None  # type: ignore[assignment]


# ===========================================================================
# Data model
# ===========================================================================


@dataclass
class FrameInfo:
    """Describes a single sliced sprite frame within the sheet."""

    index: int
    name: str
    x: int
    y: int
    width: int
    height: int


@dataclass
class SpriteSheetModel:
    """Holds the currently loaded sprite sheet and slicing configuration."""

    image_path: Optional[Path] = None
    image: Optional[Image.Image] = None
    rows: int = 1
    columns: int = 1
    frames: List[FrameInfo] = field(default_factory=list)

    @property
    def image_width(self) -> int:
        return self.image.width if self.image else 0

    @property
    def image_height(self) -> int:
        return self.image.height if self.image else 0

    @property
    def frame_width(self) -> int:
        if not self.image or self.columns <= 0:
            return 0
        return self.image_width // self.columns

    @property
    def frame_height(self) -> int:
        if not self.image or self.rows <= 0:
            return 0
        return self.image_height // self.rows

    def is_loaded(self) -> bool:
        return self.image is not None

    def recompute_frames(self) -> None:
        """Recalculate the FrameInfo list from current rows/columns settings."""
        self.frames.clear()
        if not self.is_loaded() or self.rows <= 0 or self.columns <= 0:
            return

        fw = self.frame_width
        fh = self.frame_height
        if fw <= 0 or fh <= 0:
            return

        index = 0
        for row in range(self.rows):
            for col in range(self.columns):
                x = col * fw
                y = row * fh
                self.frames.append(
                    FrameInfo(
                        index=index,
                        name=f"sprite_{index}",
                        x=x,
                        y=y,
                        width=fw,
                        height=fh,
                    )
                )
                index += 1


# ===========================================================================
# Exporters
# ===========================================================================


class BaseExporter(ABC):
    """
    Abstract base class for all atlas exporters.

    Subclasses implement `export()` to write whatever files their format
    requires into `output_dir`, given the loaded sprite sheet `model`.
    """

    #: Human readable label shown in the export-format dropdown.
    display_name: str = "Base Exporter"

    @abstractmethod
    def export(self, model: SpriteSheetModel, output_dir: Path) -> List[Path]:
        """
        Perform the export.

        Args:
            model: The sprite sheet model (image + rows/cols + frames).
            output_dir: Directory where output files should be written.

        Returns:
            List of file paths that were generated.

        Raises:
            ExportError: on any failure that should be surfaced to the user.
        """
        raise NotImplementedError

    # -- shared helpers -----------------------------------------------------

    @staticmethod
    def _copy_source_png(model: SpriteSheetModel, output_dir: Path, filename: str = "sprites.png") -> Path:
        """Copy the original sheet image into the output directory unmodified."""
        if not model.image_path or not model.image_path.exists():
            raise ExportError("Source image path is missing or no longer exists.")
        dest = output_dir / filename
        shutil.copyfile(model.image_path, dest)
        return dest


class ExportError(Exception):
    """Raised when an exporter fails to produce valid output."""


class Cocos2dxExporter(BaseExporter):
    """
    Exports a TexturePacker-compatible .plist (Cocos2d-x v3 / "RTTI" format)
    alongside a copy of the source PNG, named `sprites.plist` and
    `sprites.png`.

    This mirrors exactly what TexturePacker itself produces when you select
    the "Cocos2d-x" data format and pack a folder of individual frame PNGs:
      - each frame key in the `frames` dict is the frame's filename
        INCLUDING the .png extension (e.g. "sprite_0.png"), matching what
        SpriteFrameCache::addSpriteFramesWithFile() looks up by name.
      - metadata.format is integer 3 (TexturePacker's current plist format
        version for the spriteOffset/spriteSize/textureRect key set).
      - frame dicts use spriteOffset / spriteSize / spriteSourceSize /
        textureRect / textureRotated, the same keys TexturePacker writes.

    Since this tool slices a uniform grid (no trimming), spriteOffset is
    always {0,0} and spriteSize == spriteSourceSize == the frame's full
    width/height — equivalent to packing untrimmed, non-rotated sprites.
    """

    display_name = "Cocos2d-x"

    #: TexturePacker's plist format version for this key set (RTTI v3).
    PLIST_FORMAT_VERSION = 3

    def export(self, model: SpriteSheetModel, output_dir: Path) -> List[Path]:
        if not model.is_loaded():
            raise ExportError("No sprite sheet image is loaded.")
        if not model.frames:
            raise ExportError("No frames computed. Check rows/columns values.")

        png_path = self._copy_source_png(model, output_dir, "sprites.png")
        plist_path = output_dir / "sprites.plist"
        plist_xml = self._build_plist_xml(model)

        try:
            plist_path.write_text(plist_xml, encoding="utf-8")
        except OSError as exc:
            raise ExportError(f"Failed to write plist file: {exc}") from exc

        return [png_path, plist_path]

    @staticmethod
    def _frame_key(frame: FrameInfo) -> str:
        """TexturePacker keys frames by filename, including the extension."""
        return f"{frame.name}.png"

    @classmethod
    def _build_plist_xml(cls, model: SpriteSheetModel) -> str:
        frame_entries: List[str] = []
        for frame in model.frames:
            key = cls._frame_key(frame)
            entry = f"""        <key>{key}</key>
        <dict>
            <key>aliases</key>
            <array/>
            <key>spriteOffset</key>
            <string>{{0,0}}</string>
            <key>spriteSize</key>
            <string>{{{frame.width},{frame.height}}}</string>
            <key>spriteSourceSize</key>
            <string>{{{frame.width},{frame.height}}}</string>
            <key>textureRect</key>
            <string>{{{{{frame.x},{frame.y}}},{{{frame.width},{frame.height}}}}}</string>
            <key>textureRotated</key>
            <false/>
        </dict>"""
            frame_entries.append(entry)

        frames_block = "\n".join(frame_entries)

        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple Computer//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>frames</key>
    <dict>
{frames_block}
    </dict>
    <key>metadata</key>
    <dict>
        <key>format</key>
        <integer>{cls.PLIST_FORMAT_VERSION}</integer>
        <key>realTextureFileName</key>
        <string>sprites.png</string>
        <key>textureFileName</key>
        <string>sprites.png</string>
        <key>size</key>
        <string>{{{model.image_width},{model.image_height}}}</string>
    </dict>
</dict>
</plist>
"""
        return xml


class CocosCreatorExporter(BaseExporter):
    """
    Exports individual sprite-frame PNGs for Cocos Creator 3.x.

    Why not a .plist?
    ------------------
    Cocos Creator 3.x's asset-db importer does NOT understand hand-written
    TexturePacker/Cocos2d-x .plist atlases. Its "SpriteFrame"/"Texture"
    importers expect assets produced by Creator's own pipeline (a plain PNG
    with a Creator-generated .meta, or its own internal Auto Atlas format).
    Feeding it a manual plist makes the importer try to treat it as one of
    its own asset types and crash deep inside engine-extensions
    (e.g. "Cannot read properties of undefined (reading 'indexes')" in
    initVertices / createSpriteFrame).

    What this exporter does instead
    --------------------------------
    1. Slices the sheet into one PNG file per frame (sprite_0.png, sprite_1.png, ...)
       inside a "creator_frames" subfolder.
    2. Writes an "atlas_index.json" describing frame names/sizes/positions,
       useful for your own tooling or for reference when wiring up code.

    How to use the output in Cocos Creator 3.8.8
    ---------------------------------------------
    - Drag the "creator_frames" folder into your project's `assets`.
      Creator will import each PNG normally as a Texture/SpriteFrame
      (no custom importer involved, so no crash).
    - Optionally right-click the folder in the Assets panel and choose
      "Create Auto Atlas" to let Creator pack them into its own atlas
      format and generate a matching .pac asset.
    - Reference frames in code via:
          resources.load('creator_frames/sprite_0/spriteFrame', SpriteFrame, ...)
      or assign them directly in the Inspector.
    """

    display_name = "Cocos Creator"

    FRAMES_SUBFOLDER = "creator_frames"

    def export(self, model: SpriteSheetModel, output_dir: Path) -> List[Path]:
        if not model.is_loaded():
            raise ExportError("No sprite sheet image is loaded.")
        if not model.frames:
            raise ExportError("No frames computed. Check rows/columns values.")
        if model.image is None:
            raise ExportError("Sprite sheet image data is unavailable.")

        frames_dir = output_dir / self.FRAMES_SUBFOLDER
        try:
            frames_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ExportError(f"Failed to create output folder: {exc}") from exc

        generated: List[Path] = []
        sheet = model.image

        for frame in model.frames:
            box = (
                frame.x,
                frame.y,
                frame.x + frame.width,
                frame.y + frame.height,
            )
            try:
                cropped = sheet.crop(box)
                frame_path = frames_dir / f"{frame.name}.png"
                cropped.save(frame_path, format="PNG")
            except (OSError, ValueError) as exc:
                raise ExportError(
                    f"Failed to export frame '{frame.name}': {exc}"
                ) from exc
            generated.append(frame_path)

        index_path = output_dir / "atlas_index.json"
        try:
            index_path.write_text(
                self._build_index_json(model), encoding="utf-8"
            )
        except OSError as exc:
            raise ExportError(f"Failed to write atlas index: {exc}") from exc
        generated.append(index_path)

        return generated

    @staticmethod
    def _build_index_json(model: SpriteSheetModel) -> str:
        import json

        data = {
            "format": "cocos-creator-frame-index",
            "version": 1,
            "sourceImage": model.image_path.name if model.image_path else "",
            "imageWidth": model.image_width,
            "imageHeight": model.image_height,
            "rows": model.rows,
            "columns": model.columns,
            "frameWidth": model.frame_width,
            "frameHeight": model.frame_height,
            "framesFolder": CocosCreatorExporter.FRAMES_SUBFOLDER,
            "frames": [
                {
                    "name": frame.name,
                    "file": f"{frame.name}.png",
                    "x": frame.x,
                    "y": frame.y,
                    "width": frame.width,
                    "height": frame.height,
                }
                for frame in model.frames
            ],
        }
        return json.dumps(data, indent=2)


class UnityExporter(BaseExporter):
    """Placeholder exporter for Unity. Not yet implemented."""

    display_name = "Unity"

    def export(self, model: SpriteSheetModel, output_dir: Path) -> List[Path]:
        raise ExportError(
            "Unity export is not implemented yet.\n"
            "This is a placeholder for future development."
        )


class JsonAtlasExporter(BaseExporter):
    """Placeholder exporter for a generic JSON atlas format. Not yet implemented."""

    display_name = "JSON Atlas"

    def export(self, model: SpriteSheetModel, output_dir: Path) -> List[Path]:
        raise ExportError(
            "JSON Atlas export is not implemented yet.\n"
            "This is a placeholder for future development."
        )


# ---------------------------------------------------------------------------
# Exporter registry: maps display name -> exporter INSTANCE.
# To add a new format: implement a BaseExporter subclass and add it here.
# ---------------------------------------------------------------------------
EXPORTERS: Dict[str, BaseExporter] = {
    "Cocos2d-x": Cocos2dxExporter(),
    "Cocos Creator": CocosCreatorExporter(),
    "Unity": UnityExporter(),
    "JSON Atlas": JsonAtlasExporter(),
}

DEFAULT_EXPORT_FORMAT = "Cocos2d-x"


# ===========================================================================
# UI Theme constants
# ===========================================================================


class Theme:
    """Centralized color / font constants for a consistent modern look."""

    BG = "#1e1f26"
    PANEL_BG = "#262834"
    PANEL_BG_ALT = "#2e3140"
    ACCENT = "#5b8def"
    ACCENT_HOVER = "#4a78d6"
    TEXT_PRIMARY = "#e8e9ee"
    TEXT_SECONDARY = "#9a9eb5"
    SUCCESS = "#3ecf8e"
    ERROR = "#ef5b5b"
    BORDER = "#3a3d4d"
    CANVAS_BG = "#14151a"
    GRID_LINE = "#ff3b3b"

    FONT_FAMILY = "Segoe UI"
    FONT_NORMAL = (FONT_FAMILY, 10)
    FONT_BOLD = (FONT_FAMILY, 10, "bold")
    FONT_TITLE = (FONT_FAMILY, 14, "bold")
    FONT_SMALL = (FONT_FAMILY, 9)


# ===========================================================================
# Main application
# ===========================================================================


class SpriteAtlasApp:
    """Main application controller wiring the Tkinter UI to the model/exporters."""

    CANVAS_MIN_SIZE = 480

    def __init__(self, root: "TkinterDnD.Tk") -> None:
        self.root = root
        self.model = SpriteSheetModel()
        self.exporters = EXPORTERS
        self.export_format_var = StringVar(value=DEFAULT_EXPORT_FORMAT)
        self.rows_var = StringVar(value="1")
        self.cols_var = StringVar(value="1")
        self.status_var = StringVar(value="Ready. Drag & drop a sprite sheet PNG, or use 'Open File'.")

        self._tk_preview_image: Optional[ImageTk.PhotoImage] = None
        self._preview_scale: float = 1.0
        self._preview_offset: Tuple[int, int] = (0, 0)

        self._configure_root()
        self._build_style()
        self._build_layout()
        self._setup_drag_and_drop()

    # ------------------------------------------------------------------
    # Window / style setup
    # ------------------------------------------------------------------

    def _configure_root(self) -> None:
        self.root.title("Sprite Sheet Atlas Generator")
        self.root.geometry("1180x720")
        self.root.minsize(960, 600)
        self.root.configure(bg=Theme.BG)

    def _build_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "TFrame",
            background=Theme.PANEL_BG,
        )
        style.configure(
            "Root.TFrame",
            background=Theme.BG,
        )
        style.configure(
            "TLabel",
            background=Theme.PANEL_BG,
            foreground=Theme.TEXT_PRIMARY,
            font=Theme.FONT_NORMAL,
        )
        style.configure(
            "Title.TLabel",
            background=Theme.BG,
            foreground=Theme.TEXT_PRIMARY,
            font=Theme.FONT_TITLE,
        )
        style.configure(
            "Secondary.TLabel",
            background=Theme.PANEL_BG,
            foreground=Theme.TEXT_SECONDARY,
            font=Theme.FONT_SMALL,
        )
        style.configure(
            "Status.TLabel",
            background=Theme.PANEL_BG_ALT,
            foreground=Theme.TEXT_SECONDARY,
            font=Theme.FONT_SMALL,
            padding=(10, 6),
        )
        style.configure(
            "TButton",
            background=Theme.ACCENT,
            foreground="#ffffff",
            font=Theme.FONT_BOLD,
            padding=(12, 8),
            borderwidth=0,
            focuscolor=Theme.ACCENT,
        )
        style.map(
            "TButton",
            background=[("active", Theme.ACCENT_HOVER), ("pressed", Theme.ACCENT_HOVER)],
        )
        style.configure(
            "Secondary.TButton",
            background=Theme.PANEL_BG_ALT,
            foreground=Theme.TEXT_PRIMARY,
            font=Theme.FONT_NORMAL,
            padding=(10, 6),
            borderwidth=1,
        )
        style.map(
            "Secondary.TButton",
            background=[("active", Theme.BORDER)],
        )
        style.configure(
            "TEntry",
            fieldbackground=Theme.PANEL_BG_ALT,
            foreground=Theme.TEXT_PRIMARY,
            insertcolor=Theme.TEXT_PRIMARY,
            borderwidth=1,
            padding=6,
        )
        style.configure(
            "TCombobox",
            fieldbackground=Theme.PANEL_BG_ALT,
            background=Theme.PANEL_BG_ALT,
            foreground=Theme.TEXT_PRIMARY,
            arrowcolor=Theme.TEXT_PRIMARY,
            padding=6,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", Theme.PANEL_BG_ALT)],
            foreground=[("readonly", Theme.TEXT_PRIMARY)],
        )
        style.configure(
            "TLabelframe",
            background=Theme.PANEL_BG,
            foreground=Theme.TEXT_PRIMARY,
            borderwidth=1,
        )
        style.configure(
            "TLabelframe.Label",
            background=Theme.PANEL_BG,
            foreground=Theme.TEXT_SECONDARY,
            font=Theme.FONT_BOLD,
        )

    # ------------------------------------------------------------------
    # Layout construction
    # ------------------------------------------------------------------

    def _build_layout(self) -> None:
        root_frame = ttk.Frame(self.root, style="Root.TFrame")
        root_frame.pack(fill=BOTH, expand=True)

        header = ttk.Frame(root_frame, style="Root.TFrame")
        header.pack(fill=X, padx=20, pady=(16, 8))
        ttk.Label(header, text="Sprite Sheet Atlas Generator", style="Title.TLabel").pack(side=LEFT)

        body = Frame(root_frame, bg=Theme.BG)
        body.pack(fill=BOTH, expand=True, padx=20, pady=(0, 8))
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        self._build_preview_panel(body)
        self._build_controls_panel(body)
        self._build_status_bar(root_frame)

    # -- Preview (left) panel ------------------------------------------

    def _build_preview_panel(self, parent: Frame) -> None:
        panel = ttk.Frame(parent, style="TFrame")
        panel.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        header = ttk.Frame(panel, style="TFrame")
        header.pack(fill=X, padx=14, pady=(14, 6))
        ttk.Label(header, text="Preview", style="TLabel", font=Theme.FONT_BOLD).pack(side=LEFT)
        self.dims_label = ttk.Label(header, text="No image loaded", style="Secondary.TLabel")
        self.dims_label.pack(side=RIGHT)

        canvas_container = Frame(panel, bg=Theme.CANVAS_BG, highlightthickness=1, highlightbackground=Theme.BORDER)
        canvas_container.pack(fill=BOTH, expand=True, padx=14, pady=(0, 14))

        self.canvas = Canvas(
            canvas_container,
            bg=Theme.CANVAS_BG,
            highlightthickness=0,
        )
        self.canvas.pack(fill=BOTH, expand=True)
        self.canvas.bind("<Configure>", lambda _e: self._redraw_preview())

        # Placeholder text shown when no image is loaded.
        self._placeholder_text_id: Optional[int] = None
        self._draw_placeholder()

    def _draw_placeholder(self) -> None:
        self.canvas.delete("all")
        w = max(self.canvas.winfo_width(), 1)
        h = max(self.canvas.winfo_height(), 1)
        self.canvas.create_text(
            w // 2,
            h // 2,
            text="Drag & drop a sprite sheet PNG here\nor click 'Open File'",
            fill=Theme.TEXT_SECONDARY,
            font=Theme.FONT_NORMAL,
            justify="center",
        )

    # -- Controls (right) panel -----------------------------------------

    def _build_controls_panel(self, parent: Frame) -> None:
        panel = ttk.Frame(parent, style="TFrame")
        panel.grid(row=0, column=1, sticky="nsew")

        inner = ttk.Frame(panel, style="TFrame")
        inner.pack(fill=BOTH, expand=True, padx=14, pady=14)

        # -- File controls --
        file_frame = ttk.LabelFrame(inner, text="Source Image", style="TLabelframe")
        file_frame.pack(fill=X, pady=(0, 14))

        btn_row = ttk.Frame(file_frame, style="TFrame")
        btn_row.pack(fill=X, padx=10, pady=10)
        ttk.Button(btn_row, text="Open File...", command=self._on_open_file).pack(side=LEFT)

        self.file_label = ttk.Label(
            file_frame,
            text="No file selected",
            style="Secondary.TLabel",
            wraplength=260,
        )
        self.file_label.pack(fill=X, padx=10, pady=(0, 10))

        # -- Grid settings --
        grid_frame = ttk.LabelFrame(inner, text="Grid Settings", style="TLabelframe")
        grid_frame.pack(fill=X, pady=(0, 14))

        rows_row = ttk.Frame(grid_frame, style="TFrame")
        rows_row.pack(fill=X, padx=10, pady=(10, 6))
        ttk.Label(rows_row, text="Rows:", width=10).pack(side=LEFT)
        rows_entry = ttk.Entry(rows_row, textvariable=self.rows_var, width=10)
        rows_entry.pack(side=LEFT, fill=X, expand=True)
        rows_entry.bind("<KeyRelease>", lambda _e: self._on_grid_changed())

        cols_row = ttk.Frame(grid_frame, style="TFrame")
        cols_row.pack(fill=X, padx=10, pady=(0, 10))
        ttk.Label(cols_row, text="Columns:", width=10).pack(side=LEFT)
        cols_entry = ttk.Entry(cols_row, textvariable=self.cols_var, width=10)
        cols_entry.pack(side=LEFT, fill=X, expand=True)
        cols_entry.bind("<KeyRelease>", lambda _e: self._on_grid_changed())

        self.frame_size_label = ttk.Label(
            grid_frame, text="Frame size: -- x --", style="Secondary.TLabel"
        )
        self.frame_size_label.pack(fill=X, padx=10, pady=(0, 10))

        # -- Export settings --
        export_frame = ttk.LabelFrame(inner, text="Export", style="TLabelframe")
        export_frame.pack(fill=X, pady=(0, 14))

        fmt_row = ttk.Frame(export_frame, style="TFrame")
        fmt_row.pack(fill=X, padx=10, pady=(10, 10))
        ttk.Label(fmt_row, text="Format:", width=10).pack(side=LEFT)
        self.format_combo = ttk.Combobox(
            fmt_row,
            textvariable=self.export_format_var,
            values=list(self.exporters.keys()),
            state="readonly",
        )
        self.format_combo.pack(side=LEFT, fill=X, expand=True)

        ttk.Button(
            export_frame, text="Export Atlas...", command=self._on_export
        ).pack(fill=X, padx=10, pady=(0, 10))

        # -- Spacer pushes everything above to the top --
        ttk.Frame(inner, style="TFrame").pack(fill=BOTH, expand=True)

    def _build_status_bar(self, parent: Frame) -> None:
        bar = ttk.Label(parent, textvariable=self.status_var, style="Status.TLabel", anchor="w")
        bar.pack(fill=X, side=BOTTOM)

    # ------------------------------------------------------------------
    # Drag & drop wiring
    # ------------------------------------------------------------------

    def _setup_drag_and_drop(self) -> None:
        if not _DND_AVAILABLE:
            self._set_status(
                "tkinterdnd2 not installed — drag & drop disabled. Use 'Open File' instead.",
                error=True,
            )
            return
        try:
            self.canvas.drop_target_register(DND_FILES)
            self.canvas.dnd_bind("<<Drop>>", self._on_drop)
        except Exception:
            # If the underlying Tk build lacks DnD support, fail gracefully.
            self._set_status(
                "Drag & drop unavailable on this system. Use 'Open File' instead.",
                error=True,
            )

    def _on_drop(self, event) -> None:  # type: ignore[no-untyped-def]
        raw_paths = self._parse_dnd_paths(event.data)
        png_paths = [p for p in raw_paths if p.lower().endswith(".png")]
        if not png_paths:
            self._set_status("Dropped file is not a PNG image.", error=True)
            return
        self._load_image(Path(png_paths[0]))

    @staticmethod
    def _parse_dnd_paths(data: str) -> List[str]:
        """Parse the raw string tkinterdnd2 provides for dropped file paths."""
        paths: List[str] = []
        current = ""
        in_brace = False
        for ch in data:
            if ch == "{":
                in_brace = True
                current = ""
            elif ch == "}":
                in_brace = False
                paths.append(current)
                current = ""
            elif ch == " " and not in_brace:
                if current:
                    paths.append(current)
                    current = ""
            else:
                current += ch
        if current:
            paths.append(current)
        return paths

    # ------------------------------------------------------------------
    # File loading
    # ------------------------------------------------------------------

    def _on_open_file(self) -> None:
        path_str = filedialog.askopenfilename(
            title="Select Sprite Sheet PNG",
            filetypes=[("PNG Images", "*.png"), ("All Files", "*.*")],
        )
        if not path_str:
            return
        self._load_image(Path(path_str))

    def _load_image(self, path: Path) -> None:
        try:
            if not path.exists():
                raise FileNotFoundError(f"File does not exist: {path}")
            image = Image.open(path)
            image.load()
            if image.mode != "RGBA":
                image = image.convert("RGBA")
        except Exception as exc:
            self._show_error("Failed to load image", str(exc))
            self._set_status(f"Error loading image: {exc}", error=True)
            return

        self.model.image_path = path
        self.model.image = image
        self.file_label.configure(text=str(path.name))
        self.dims_label.configure(text=f"{image.width} x {image.height} px")
        self._set_status(f"Loaded: {path.name} ({image.width}x{image.height})")
        self._on_grid_changed()

    # ------------------------------------------------------------------
    # Grid handling
    # ------------------------------------------------------------------

    def _on_grid_changed(self) -> None:
        rows = self._safe_int(self.rows_var.get())
        cols = self._safe_int(self.cols_var.get())

        if rows is None or cols is None or rows <= 0 or cols <= 0:
            self.frame_size_label.configure(text="Frame size: -- x --")
            self._redraw_preview()
            return

        self.model.rows = rows
        self.model.columns = cols

        if self.model.is_loaded():
            if cols > self.model.image_width or rows > self.model.image_height:
                self._set_status(
                    "Rows/Columns exceed image dimensions.", error=True
                )
            else:
                self._set_status(
                    f"Grid: {rows} rows x {cols} cols — "
                    f"frame {self.model.frame_width}x{self.model.frame_height}px"
                )
            self.model.recompute_frames()
            self.frame_size_label.configure(
                text=f"Frame size: {self.model.frame_width} x {self.model.frame_height} px"
            )
        self._redraw_preview()

    @staticmethod
    def _safe_int(value: str) -> Optional[int]:
        try:
            return int(value.strip())
        except (ValueError, AttributeError):
            return None

    # ------------------------------------------------------------------
    # Preview rendering
    # ------------------------------------------------------------------

    def _redraw_preview(self) -> None:
        self.canvas.delete("all")

        if not self.model.is_loaded():
            self._draw_placeholder()
            return

        canvas_w = max(self.canvas.winfo_width(), 10)
        canvas_h = max(self.canvas.winfo_height(), 10)

        img = self.model.image
        assert img is not None
        scale = min(canvas_w / img.width, canvas_h / img.height, 1.0)
        if scale <= 0:
            scale = 1.0

        display_w = max(int(img.width * scale), 1)
        display_h = max(int(img.height * scale), 1)

        # Use a checkerboard-safe RGBA->RGB composite over the canvas color
        # so transparency is visible without artifacts in PhotoImage.
        resized = img.resize((display_w, display_h), Image.LANCZOS)
        self._tk_preview_image = ImageTk.PhotoImage(resized)

        offset_x = (canvas_w - display_w) // 2
        offset_y = (canvas_h - display_h) // 2
        self._preview_scale = scale
        self._preview_offset = (offset_x, offset_y)

        self.canvas.create_image(offset_x, offset_y, anchor="nw", image=self._tk_preview_image)

        self._draw_grid_overlay(offset_x, offset_y, display_w, display_h)

    def _draw_grid_overlay(self, ox: int, oy: int, dw: int, dh: int) -> None:
        rows = self.model.rows
        cols = self.model.columns
        if rows <= 0 or cols <= 0:
            return

        # Outer border
        self.canvas.create_rectangle(
            ox, oy, ox + dw, oy + dh, outline=Theme.GRID_LINE, width=2
        )

        # Vertical lines
        for col in range(1, cols):
            x = ox + (dw * col / cols)
            self.canvas.create_line(x, oy, x, oy + dh, fill=Theme.GRID_LINE, width=1)

        # Horizontal lines
        for row in range(1, rows):
            y = oy + (dh * row / rows)
            self.canvas.create_line(ox, y, ox + dw, y, fill=Theme.GRID_LINE, width=1)

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def _on_export(self) -> None:
        if not self.model.is_loaded():
            self._show_error("Export Failed", "No sprite sheet image is loaded.")
            return

        rows = self._safe_int(self.rows_var.get())
        cols = self._safe_int(self.cols_var.get())
        if rows is None or cols is None or rows <= 0 or cols <= 0:
            self._show_error("Export Failed", "Rows and Columns must be positive integers.")
            return

        if cols > self.model.image_width or rows > self.model.image_height:
            self._show_error(
                "Export Failed",
                "Rows/Columns exceed image dimensions — cannot compute valid frame sizes.",
            )
            return

        self.model.rows = rows
        self.model.columns = cols
        self.model.recompute_frames()

        if not self.model.frames:
            self._show_error("Export Failed", "No frames were generated. Check rows/columns.")
            return

        output_dir_str = filedialog.askdirectory(title="Select Output Folder")
        if not output_dir_str:
            return
        output_dir = Path(output_dir_str)

        format_name = self.export_format_var.get()
        exporter = self.exporters.get(format_name)
        if exporter is None:
            self._show_error("Export Failed", f"Unknown export format: {format_name}")
            return

        try:
            generated_files = exporter.export(self.model, output_dir)
        except ExportError as exc:
            self._show_error("Export Failed", str(exc))
            self._set_status(f"Export failed: {exc}", error=True)
            return
        except Exception as exc:  # pragma: no cover - unexpected failure path
            details = traceback.format_exc()
            self._show_error("Unexpected Export Error", f"{exc}\n\n{details}")
            self._set_status(f"Unexpected export error: {exc}", error=True)
            return

        file_list = "\n".join(f"- {p.name}" for p in generated_files)
        messagebox.showinfo(
            "Export Successful",
            f"Successfully exported using '{format_name}' to:\n{output_dir}\n\nFiles:\n{file_list}",
        )
        self._set_status(f"Exported {len(generated_files)} file(s) to {output_dir}")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _set_status(self, message: str, error: bool = False) -> None:
        self.status_var.set(message)

    def _show_error(self, title: str, message: str) -> None:
        messagebox.showerror(title, message)


# ===========================================================================
# Entry point
# ===========================================================================


def create_root() -> "TkinterDnD.Tk":
    """Create the root Tk window, using TkinterDnD if available."""
    if _DND_AVAILABLE:
        return TkinterDnD.Tk()
    return Tk()


def main() -> None:
    root = create_root()
    app = SpriteAtlasApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()