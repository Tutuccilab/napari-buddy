# Contributing to napari-buddy

napari-buddy is the napari side of [buddy](https://github.com/Tutuccilab/buddy): panels and image layers. The
[contributor guide in buddy](https://github.com/Tutuccilab/buddy/blob/main/CONTRIBUTING.md) covers both repositories:
what belongs where, setting up, and opening a pull request. This page only adds what is specific to napari-buddy.

## Where to look

| You want to change | File in `napari_buddy/` |
|---|---|
| colours, spot markers, automatic contrast, cell outlines | `_display.py` |
| which files become which layers | `_reader.py` |
| checking and correcting images | `_review.py`, `_bud_widget.py`, `_bud_links.py` |
| showing and hiding groups of layers | `_layer_groups.py` |
| the pipeline and config panels | `_pipeline_widget.py`, `_config_widget.py` |
| the spot tuning panels | `_widget.py` |
| which panels appear in the Plugins menu | `napari.yaml`, `_tabs.py` |

Calculations belong in buddy, so that the notebooks and napari give the same numbers.

## A first change to try

Open `_display.py`, change `"size": 3.5` of `DOT` to `6`, restart napari and open an `img.json`: the counted spots are
now bigger. Most changes to the look are this small.

## Tests

    pytest -m "not slow"

They run without a screen, on buddy's test image. `_tests/test_display.py` shows how to test a layer without opening
a window.
