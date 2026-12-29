"""
How buddy's layers look: colours, automatic contrast, remembered contrast and cell outlines. The rules are the ones of
the buddy desktop app (desktop/src/app_review.c and viewer.c in the buddy repo), so an image looks the same in both.
Nothing here changes data on disk. To try another look, this is the file to edit.

    distinct_colormaps   channels that ask for the same colour in the config get different ones
    spot_colours         a channel's spots in its own colour: lighter inside cells, darker outside
    RING, DOT            detected spots = thin rings, decomposed (counted) spots = small dots
    auto_contrast        limits that make spots and nuclei stand out, with DIC a little dark
    remembered contrast  limits you set by hand come back for the next image and the next session
    outline_layer        a crisp outline around the soft tint of the cell masks

setup_viewer(viewer) connects the parts that need a viewer. Light module: napari is not imported.
"""
import atexit
import json
import os
import threading
import weakref
from contextlib import contextmanager
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------------------------------------- colours
RGB = {"gray": (255, 255, 255), "red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "magenta": (255, 0, 255),
       "cyan": (0, 255, 255), "yellow": (255, 255, 0), "gold": (255, 215, 0), "lime": (0, 255, 0), "orange": (255, 165, 0)}
SPARE_COLOURS = ("magenta", "gold", "lime", "cyan", "orange", "red", "green", "yellow")

RING = {"symbol": "disc", "size": 9, "border_width": 0.1, "opacity": 0.55}        # + border_color; the face is transparent
DOT = {"symbol": "disc", "size": 3.5, "border_width": 0, "opacity": 0.95}         # + face_color


def distinct_colormaps(wanted):
    """
    One colormap name per channel, all different: the first channel that asks for a colour keeps it, a later one that
    asks for the same gets the next free colour of SPARE_COLOURS. Names this module does not know are left alone.
    """
    out = []
    for name in wanted:
        name = "gray" if name == "grey" else name
        used = {RGB.get(n, n) for n in out}                       # by colour: "green" and "lime" look the same
        if RGB.get(name, name) in used:
            name = next((s for s in SPARE_COLOURS if RGB[s] not in used), name)
        out.append(name)
    return out


def marker_colour(colormap, in_cell=True):
    """'#rrggbb' of a spot marker: the channel's colour made lighter (in a cell) or darker (outside)."""
    rgb = RGB.get(str(colormap).lower(), RGB["gray"])
    return "#" + "".join(f"{c + (255 - c) * 2 // 5 if in_cell else c * 11 // 20 + 20:02x}" for c in rgb)


def spot_colours(colormap, labels, n):
    """One colour per spot; labels: the cell label under each spot (0 = outside), None when there are no cells."""
    inside = np.ones(n, bool) if labels is None else np.asarray(labels) != 0
    return np.where(inside, marker_colour(colormap), marker_colour(colormap, in_cell=False)).tolist()


# --------------------------------------------------------------------------------------------------------- contrast
# DIC       a little dark, so that the colours of the channels show on top of it
# DAPI      the haze in the cells dark, the nuclei bright; from the maximum projection
# channels  low: the glow of the cell right around the spots; high: the brightness of the spots.
#           Without (enough) detected spots: high percentiles of the image.
PERCENTILE_LOW = {"raw": (99, 97), "filtered": (99, 90)}                        # z-stack, 2D
PERCENTILE_HIGH = (99.99, 99.9)
MIN_SPOTS, MAX_SPOTS = 10, 3000
_OFFSETS = np.array([(dy, dx) for dy in range(-7, 8) for dx in range(-7, 8) if 16 <= dy * dy + dx * dx <= 49])


def auto_contrast(data, kind, spots_file=None):
    """
    ([low, high] to show, [min, max] for the slider) of an image, or None when there is nothing to choose.
    kind: "dic", "dapi", "raw" or "filtered"; spots_file: the channel's _spots.npy (z, y, x, ...).
    """
    data = np.asarray(data)
    if kind not in ("dic", "dapi", "raw", "filtered") or data.ndim not in (2, 3) or not data.size:
        return None
    full = [float(data.min()), float(data.max())]
    if not full[1] > full[0]:
        return None
    if kind in ("dic", "dapi"):
        step = max(1, round((data.shape[-2] * data.shape[-1] / 1e6) ** 0.5))    # about a million pixels are enough
        sample = data[..., ::step, ::step]
        sample = sample.max(axis=0) if sample.ndim == 3 else sample
        if kind == "dic":
            low, high = np.percentile(sample, (0.5, 99.5))
            high = low + (high - low) * 1.7
            full[1] = max(full[1], float(high))
        else:
            haze, high = np.percentile(sample, (50, 99.7))
            low = haze + (high - haze) * 0.2
        return ([max(float(low), full[0]), float(high)], full) if high > low else None

    flat = int(data.ndim == 2)
    step = max(1, round((data.size / 2e6) ** (1 / data.ndim)))
    sample = data[(slice(None, None, step),) * data.ndim]
    low, high = np.percentile(sample, (PERCENTILE_LOW[kind][flat], PERCENTILE_HIGH[flat]))
    from_spots = _limits_from_spots(data, kind, spots_file, low)
    if from_spots:
        low, high = from_spots
    low = max(float(low), full[0])
    return [low, min(max(float(high), low + 1), full[1])], full


def _limits_from_spots(data, kind, spots_file, percentile_low):
    if not spots_file or not Path(spots_file).exists():
        return None
    spots = np.load(spots_file)
    if len(spots) < MIN_SPOTS:
        return None
    take = min(len(spots), MAX_SPOTS)
    z, y, x = spots[::len(spots) // take][:take, :3].astype(np.int64).T
    h, w = data.shape[-2:]
    y, x = np.clip(y, 0, h - 1), np.clip(x, 0, w - 1)
    plane = (np.clip(z, 0, data.shape[0] - 1),) if data.ndim == 3 else ()
    values = data[(*plane, y, x)]
    ring_y, ring_x = np.clip(y[:, None] + _OFFSETS[:, 0], 0, h - 1), np.clip(x[:, None] + _OFFSETS[:, 1], 0, w - 1)
    around = np.percentile(data[(*(p[:, None] for p in plane), ring_y, ring_x)], 25, axis=1)
    glow, glow_mid = np.percentile(around, (85, 50))
    bright, mid = np.percentile(values, (90, 50))
    low, high = glow, max(bright, glow + (mid - glow_mid))
    if kind == "filtered":          # no glow left here, only noise: that stays dark too, but not at the cost of the spots
        low = min(max(low, percentile_low), glow + 0.4 * (high - glow))
    return (low, high) if high > low else None


def display_metadata(shown):
    """What apply_display_limits reads from a layer's metadata; shown: the result of auto_contrast."""
    return {"display_limits": shown[0], "data_range": shown[1]} if shown else {}


def without_display(metadata):
    """A layer's metadata for another layer made from it (its contrast does not fit the new data)."""
    return {k: v for k, v in metadata.items() if k not in ("display_limits", "data_range", "spots_file")}


def contrast_kind(name, group):
    """The `kind` of auto_contrast for a layer of the reader."""
    return {"DIC": "dic", "DAPI": "dapi"}.get(name, group)


# ---- limits set by hand, remembered per layer name (so per channel) in ~/.napari-buddy/settings.json
_applying = 0                  # > 0 while this plugin changes limits itself (those are not the user's choice)
_settings = None
_save_timer = None


def _settings_file():
    return Path(os.environ.get("NAPARI_BUDDY_SETTINGS") or Path.home() / ".napari-buddy" / "settings.json")


def _remembered():
    global _settings
    if _settings is None:
        try:
            _settings = json.loads(_settings_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):                             # not there yet, or damaged: start empty
            _settings = {}
        if not isinstance(_settings, dict):
            _settings = {}
    if not isinstance(_settings.get("contrast"), dict):
        _settings["contrast"] = {}
    return _settings["contrast"]


def save_settings():
    """Write the remembered limits now (normally done a second after the last change, and when napari closes)."""
    global _save_timer
    if _save_timer is None:
        return
    _save_timer.cancel()
    _save_timer = None
    file = _settings_file()
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(_settings, indent=1), encoding="utf-8")
    except OSError:                                               # home folder not writable: only this session then
        pass


atexit.register(save_settings)


def _save_soon():
    global _save_timer
    if _save_timer is not None:
        _save_timer.cancel()
    _save_timer = threading.Timer(1.0, save_settings)
    _save_timer.daemon = True
    _save_timer.start()


@contextmanager
def not_by_hand():
    """Contrast changes inside this block are the plugin's own and are not remembered."""
    global _applying
    _applying += 1
    try:
        yield
    finally:
        _applying -= 1


def _meta(layer):
    return layer.metadata if isinstance(layer.metadata, dict) else {}


def apply_display_limits(layer, use_remembered=True):
    """
    Show an image layer with the limits remembered for it, or else the automatic ones (metadata['display_limits']);
    the slider keeps the full range of the data (metadata['data_range']).
    """
    limits, full = _meta(layer).get("display_limits"), _meta(layer).get("data_range")
    if not limits or not full or not hasattr(layer, "contrast_limits_range"):
        return
    mine = _remembered().get(layer.name) if use_remembered else None
    try:
        low, high = (float(v) for v in mine)
        if high > low and high > full[0] and low < full[1]:       # otherwise they do not fit this image: automatic
            limits = [max(low, full[0]), min(high, full[1])]
    except (TypeError, ValueError):
        pass
    with not_by_hand():
        layer.contrast_limits_range = full
        layer.contrast_limits = limits


def reset_contrast(viewer):
    """Automatic contrast for all layers; also forgets the limits remembered for them."""
    for layer in viewer.layers:
        if _meta(layer).get("display_limits"):
            if _remembered().pop(layer.name, None) is not None:
                _save_soon()
            apply_display_limits(layer, use_remembered=False)


def _contrast_changed(event):
    layer = event.source
    if not _applying and _meta(layer).get("display_limits"):
        _remembered()[layer.name] = [float(v) for v in layer.contrast_limits]
        _save_soon()


# --------------------------------------------------------------------------------------------------------- outlines
CELLS_LAYER = "DIC masks"
OUTLINE_LAYER = "DIC masks outline"


def outline_layer(cell_mask):
    """
    Layer data tuple with the outlines of the cell masks. napari draws a labels layer filled or as outlines, not both,
    so this is a second, read-only layer on the same data; setup_viewer keeps it equal to the 'DIC masks' layer.
    """
    return (cell_mask, {"name": OUTLINE_LAYER, "opacity": 0.8, "blending": "translucent",
                        "metadata": {"group": "masks", "outline_of": CELLS_LAYER}}, "labels")


def _timer(function, ms):
    """A Qt timer that calls function once, ms after its last start(); None without a Qt application (scripts, tests)."""
    from qtpy.QtCore import QTimer
    from qtpy.QtWidgets import QApplication
    if QApplication.instance() is None:
        return None
    timer = QTimer()
    timer.setSingleShot(True)
    timer.setInterval(ms)
    timer.timeout.connect(function)
    return timer


def _link_outline(viewer):
    if CELLS_LAYER not in viewer.layers or OUTLINE_LAYER not in viewer.layers:
        return
    cells, outline = viewer.layers[CELLS_LAYER], viewer.layers[OUTLINE_LAYER]
    if _meta(outline).get("outline_of") != CELLS_LAYER:
        return
    outline.contour = 1
    outline.editable = False

    def update(event=None):
        if timer is not None:
            timer.stop()
        if outline not in viewer.layers or cells not in viewer.layers:
            return
        if outline.data is cells.data:
            outline.refresh()
        else:
            outline.data = cells.data

    def painted(event=None):
        if timer is None:
            update()
        else:
            timer.start()                                         # again from 0 while the brush moves

    # redrawing all outlines takes ~0.1 s on a full field: while painting, wait until the brush rests
    timer = _timer(update, ms=200)
    cells.events.labels_update.connect(painted)                   # painting, filling, erasing
    cells.events.set_data.connect(update)                         # new data, undo and redo
    update()


# ----------------------------------------------------------------------------------------------------------- viewer
_READY = {}                    # id(viewer.layers) -> weak reference, so that every viewer is connected once


def setup_viewer(viewer):
    """Contrast (automatic + remembered) and cell outlines for every layer of buddy that arrives in this viewer."""
    layers = viewer.layers
    known = _READY.get(id(layers))
    if known is not None and known() is layers:
        return
    _READY[id(layers)] = weakref.ref(layers)

    def inserted(event):
        layer = event.value
        if hasattr(layer, "contrast_limits_range"):
            apply_display_limits(layer)
            layer.events.contrast_limits.connect(_contrast_changed)
        elif layer.name in (CELLS_LAYER, OUTLINE_LAYER):
            _link_outline(viewer)

    layers.events.inserted.connect(inserted)
