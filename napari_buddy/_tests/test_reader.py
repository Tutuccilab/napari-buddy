"""The reader: opening an image folder processed by buddy gives the layers napari-buddy shows."""
import numpy as np
import pytest
from napari.components import ViewerModel
from napari.utils.colormaps.standardize_color import transform_color

from napari_buddy import napari_get_reader
from napari_buddy._display import marker_colour, setup_viewer
from napari_buddy._review import _load_layers, _replace_layers

CHANNELS = ("ASH1CLB2", "SRL1", "SUN4")   # the smFISH channels of the test field


def test_get_reader_pass():
    """files that are not buddy's img.json are left to other readers"""
    assert napari_get_reader("fake.file") is None


def test_reader_opens_a_processed_image(processed_field):
    """img.json after step 3: images, masks and, per channel, the stack, the filtered stack and the spots"""
    path = str(processed_field / "img.json")
    reader = napari_get_reader(path)
    assert callable(reader)
    layers = reader(path)
    assert isinstance(layers, list) and layers
    assert all(isinstance(t, tuple) and len(t) == 3 for t in layers)
    names = {kwargs["name"]: (data, kind) for data, kwargs, kind in layers}

    for name in ("DIC", "DAPI", "DIC masks", "DAPI masks"):
        assert name in names, f"layer {name!r} missing; got {sorted(names)}"
    assert names["DIC masks"][1] == "labels"
    for ch in CHANNELS:
        assert ch in names and f"{ch} background filtered" in names, f"{ch}: stack layers missing"
        spot_layers = [n for n in names if n.startswith(f"{ch} spots detected")]
        assert spot_layers, f"{ch}: no spot layer"
        spots, kind = names[spot_layers[0]]
        assert kind == "points"
        saved = np.load(processed_field / f"{ch}_spots.npy")
        assert len(spots) == len(saved), f"{ch}: {len(spots)} spots shown, {len(saved)} detected by buddy"


def test_reader_spots_match_the_reference(processed_field, field_a):
    """the spots napari shows are the ones buddy found on this field (the reference outputs of the test data)"""
    for ch in CHANNELS:
        got = np.load(processed_field / f"{ch}_spots.npy")
        want = np.load(field_a / "reference" / "step3" / f"{ch}_spots.npy")
        assert got.shape == want.shape, f"{ch}: {len(got)} spots, reference {len(want)}"


def test_fluorescence_channels_open_with_tight_contrast(processed_field):
    """raw and filtered channels: limits well inside the data range, which stays the slider range"""
    path = str(processed_field / "img.json")
    layers = {kw["name"]: (data, kw) for data, kw, kind in napari_get_reader(path)(path) if kind == "image"}
    for ch in CHANNELS:
        for name in (ch, f"{ch} background filtered"):
            data, kw = layers[name]
            low, high = kw["metadata"]["display_limits"]
            assert kw["contrast_limits"] == [float(data.min()), float(data.max())]
            assert data.min() <= low < high < data.max()
    assert all("display_limits" in layers[name][1]["metadata"] for name in ("DIC", "DAPI"))


def test_each_channel_has_its_own_colour(processed_field):
    """the test field asks for magenta three times; stacks and spots of a channel share one colour, cells have outlines"""
    path = str(processed_field / "img.json")
    layers = {kw["name"]: (data, kw) for data, kw, _ in napari_get_reader(path)(path)}
    assert [layers[ch][1]["colormap"] for ch in CHANNELS] == ["magenta", "gold", "lime"]
    for ch in CHANNELS:
        colormap = layers[ch][1]["colormap"]
        assert layers[f"{ch} background filtered"][1]["colormap"] == colormap
        shades = {marker_colour(colormap), marker_colour(colormap, in_cell=False)}
        rings = next(v for n, v in layers.items() if n.startswith(f"{ch} spots detected"))
        dots = layers[f"{ch} decomposed spots"]
        assert set(rings[1]["border_color"]) == set(dots[1]["face_color"]) == shades
        assert len(rings[1]["border_color"]) == len(rings[0]) and len(dots[1]["face_color"]) == len(dots[0])
    assert layers["DIC masks outline"][0] is layers["DIC masks"][0]


@pytest.mark.parametrize("max_project", [True, False])
def test_opening_the_next_image_updates_the_layers(processed_field, max_project):
    """the second image goes into the existing layers: other spots with their colours, no layer made twice"""
    layers = _load_layers(processed_field / "img.json", max_project)
    viewer = ViewerModel()
    setup_viewer(viewer)
    _replace_layers(viewer, layers)
    before = list(viewer.layers)
    fewer = [(d[::2], {**kw, **{k: kw[k][::2] for k in ("border_color", "face_color") if isinstance(kw.get(k), list)},
                       "features": kw["features"][::2].reset_index(drop=True)}, kind)
             if kw["metadata"]["group"] == "spots" else (d, kw, kind) for d, kw, kind in layers]
    _replace_layers(viewer, fewer)
    assert list(viewer.layers) == before
    assert [l.name for l in viewer.layers] == [kw["name"] for _, kw, _ in layers]
    for data, kw, kind in fewer:
        layer = viewer.layers[kw["name"]]
        if kw["metadata"]["group"] == "spots":
            assert len(layer.data) == len(data)
            assert np.allclose(layer.border_color if "detected" in layer.name else layer.face_color,
                               transform_color(kw["border_color" if "detected" in layer.name else "face_color"]))
        elif kind == "image":
            assert np.allclose(layer.contrast_limits, kw["metadata"]["display_limits"])
