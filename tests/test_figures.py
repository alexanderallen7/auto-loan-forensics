"""The pictures in docs/figures, the replay and the preview image: right size, not blank, and drawn from the site's data."""
from __future__ import annotations

import json

import numpy as np
import pytest
from PIL import Image

from alf import config, figures as G
from alf.results import load_all


def ink(path) -> float:
    """The share of a picture that isn't its background color."""
    a = np.asarray(Image.open(path).convert("RGB")).astype(int)
    return float((np.abs(a - a[2, 2]).sum(axis=2) > 30).mean())


@pytest.mark.parametrize("name", G.CHARTS)
def test_every_chart_is_drawn(name, tmp_path):
    path = G.draw(name, load_all(), tmp_path)
    assert Image.open(path).width == 1600 and ink(path) > 0.01


def test_the_preview_is_the_size_link_previews_use(tmp_path):
    path = G.preview(load_all(), tmp_path / "preview.png")
    assert Image.open(path).size == (1200, 630) and ink(path) > 0.03 and path.stat().st_size < 600_000


def test_the_replay_ends_on_the_newest_month(tmp_path):
    deal = json.loads((config.SITE_SRC / "data" / "deals" / "exeter-2022-1.json").read_text(encoding="utf-8"))
    deal = {**deal, "months": {k: v[:6] for k, v in deal["months"].items()}, "hundred": {k: v[:7] for k, v in deal["hundred"].items()}}
    path = G.replay(deal, tmp_path / "r.gif", every=2)
    gif = Image.open(path)
    assert gif.n_frames == 4 and gif.width <= 1000                             # the cutoff, months 2 and 4, and month 6 for being the last
    assert G.squares([0.055, 0.045, 0.9]) == [6, 4, 90] and sum(G.squares([1 / 3, 1 / 3, 1 / 3])) == 100


def test_the_committed_pictures_are_all_there():
    for name in G.CHARTS:
        assert (G.OUT / f"{name}.png").exists(), name
    assert (G.OUT / "replay.gif").stat().st_size < 4_000_000 and (config.SITE_SRC / "assets" / "preview.png").exists()
