"""How the layers look (_display.py): colours, contrast and outlines, on small synthetic images without a window."""
import json
import time

import numpy as np
import pytest
from napari.components import ViewerModel

from napari_buddy import _display as display


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """An empty settings file of its own, so that the tests never touch yours."""
    file = tmp_path / "home" / "settings.json"
    monkeypatch.setenv("NAPARI_BUDDY_SETTINGS", str(file))
    monkeypatch.setattr(display, "_settings", None)
    yield file
    display.save_settings()


def _viewer():
    viewer = ViewerModel()
    display.setup_viewer(viewer)
    display.setup_viewer(viewer)                                  # a second call changes nothing
    return viewer


def _add(viewer, name="SUN4", limits=(100, 200), full=(0, 1000)):
    data = np.linspace(*full, 100).reshape(10, 10)
    return viewer.add_image(data, name=name, metadata={"display_limits": list(limits), "data_range": list(full)})


def test_channels_with_the_same_colour_get_different_ones():
    assert display.distinct_colormaps(["magenta", "magenta", "magenta"]) == ["magenta", "gold", "lime"]
    assert display.distinct_colormaps(["cyan", "yellow", "red"]) == ["cyan", "yellow", "red"]      # already different
    assert display.distinct_colormaps(["magenta", "gold", "green", "green"])[3] == "cyan"          # lime = green on screen


def test_spots_have_their_channel_colour_and_are_darker_outside_cells():
    inside, outside = display.spot_colours("magenta", [3, 0], 2)
    assert (inside, outside) == ("#ff66ff", "#a014a0")
    assert display.spot_colours("magenta", None, 2) == [inside, inside]                            # no cells known


def test_contrast_makes_the_spots_stand_out(tmp_path):
    """dark below the glow of the cell, full brightness near the spots"""
    rng = np.random.default_rng(0)
    image = rng.normal(1000, 10, (200, 200))
    image[50:150, 50:150] += 500                                                                  # the glow of a cell
    y, x = np.meshgrid(np.arange(60, 150, 20), np.arange(60, 150, 20), indexing="ij")
    image[y, x] = 4000
    np.save(tmp_path / "spots.npy", np.c_[np.zeros(y.size), y.ravel(), x.ravel()].astype(int))
    (low, high), full = display.auto_contrast(image, "raw", tmp_path / "spots.npy")
    assert 1450 < low < 1600 and high == pytest.approx(4000)
    assert full == [image.min(), image.max()]
    assert display.auto_contrast(np.zeros((5, 5)), "raw") is None                                 # nothing to see


def test_dic_opens_a_little_dark():
    image = np.random.default_rng(0).normal(1000, 50, (200, 200))
    (low, high), full = display.auto_contrast(image, "dic")
    assert (1000 - low) / (high - low) < 0.35 and full[1] >= high


def test_limits_set_by_hand_come_back(settings):
    layer = _add(_viewer())
    assert layer.contrast_limits == [100, 200] and layer.contrast_limits_range == [0, 1000]
    layer.contrast_limits = [150, 700]
    display.save_settings()
    assert json.loads(settings.read_text())["contrast"] == {"SUN4": [150, 700]}

    display._settings = None                                                                      # a new session
    viewer = _viewer()
    assert _add(viewer).contrast_limits == [150, 700]
    assert _add(viewer, name="SRL1").contrast_limits == [100, 200]                                # another channel
    display.reset_contrast(viewer)                                                                # Automatic contrast
    assert viewer.layers["SUN4"].contrast_limits == [100, 200]
    display.save_settings()
    assert json.loads(settings.read_text())["contrast"] == {}


def test_automatic_limits_are_not_remembered(settings):
    _add(_viewer())
    display.save_settings()
    assert not settings.exists()


def test_remembered_limits_that_do_not_fit_are_ignored(settings):
    settings.parent.mkdir()
    settings.write_text('{"contrast": {"SUN4": [5000, 6000], "SRL1": "broken"}}')
    viewer = _viewer()
    assert _add(viewer).contrast_limits == [100, 200]
    assert _add(viewer, name="SRL1").contrast_limits == [100, 200]


def test_outline_follows_the_cell_masks(qapp):
    cells = np.zeros((40, 40), np.int32)
    cells[10:20, 10:20] = 1
    viewer = _viewer()
    masks = viewer.add_labels(cells, name=display.CELLS_LAYER)
    data, kwargs, _ = display.outline_layer(cells)
    outline = viewer.add_labels(data, **kwargs)
    assert outline.contour == 1 and not outline.editable

    def shown(y, x):
        return outline._slice.image.view[y, x] != 0

    assert shown(10, 15) and not shown(15, 15)
    masks.fill((30, 30), 2)                                        # painting changes the same array
    end = time.time() + 5
    while not shown(9, 15) and time.time() < end:                  # redrawn once the brush rests
        qapp.processEvents()
    assert shown(9, 15)
    masks.undo()
    assert not shown(9, 15)
    masks.data = np.roll(cells, 5, axis=0)                         # merging buds or the next image: a new array
    assert outline.data is masks.data and shown(15, 15)
