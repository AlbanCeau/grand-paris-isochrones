"""The Grand Paris Express station pages (station_pages.py): their images' addresses."""

import re

import pytest

from idf_transit import station_pages as sp


def test_an_images_address_follows_its_content(tmp_path, monkeypatch):
    """Browsers keep an image for hours: one made again must have another address, and the same one must not."""
    monkeypatch.setattr(sp, "IMAGES", tmp_path)
    f, s = tmp_path / "bondy-gpe2031.jpg", {"slug": "bondy"}
    f.write_bytes(b"cut")
    before = sp._src(s, "gpe2031")
    f.write_bytes(b"whole")
    after = sp._src(s, "gpe2031")
    assert re.fullmatch(r"bondy-gpe2031\.jpg\?v=[0-9a-f]{10}", before) and before != after
    f.write_bytes(b"cut")
    assert sp._src(s, "gpe2031") == before


@pytest.mark.skipif(not sp.FIGURES.exists(), reason="missing data: the station pages' (uv run idf-transit stations)")
def test_every_image_of_a_page_has_its_address():
    seen = 0
    for path, page in sp.pages().items():
        assert "provisoire" not in page.lower(), path
        for name, mark in re.findall(r'/?img/([^"?]+\.jpg)(\?v=[0-9a-f]{10})?"', page):
            seen += 1
            assert mark, (path, name)
            assert sp.serve(f"/gares/img/{name}")[0] == 200, (path, name)
    assert seen or not list(sp.IMAGES.glob("*.jpg"))
