import json

import pytest

from tools.city_shell import city_page, vancouver_page


def test_vancouver_shell_refresh_preserves_city_content():
    original = ('<head></head><div id="info" class="panel"><h1>Isometric Vancouver</h1>'
                '<div class="byline">By <a href="/artist">Artist</a></div><div class="more">Details</div></div>')
    new = vancouver_page(original)
    assert new == vancouver_page(new)
    assert new.count("Contribute a city") == new.count("World map") == 1
    assert '<a href="/artist">Artist</a>' in new and '<div class="more">Details</div>' in new
    with pytest.raises(ValueError):
        vancouver_page(original.replace('id="info"', 'id="changed"'))


def test_city_shell_renders_data_and_credits_before_javascript():
    data = {"city": "sample", "name": "Sample & City", "have": [["0_0", "1_0"]],
            "areas": [{"contributor": "artist"}], "note": "</script>", "contribute": None}
    new = city_page(data)
    assert "<title>Isometric Sample &amp; City</title>" in new
    assert '<meta property="og:title" content="Isometric Sample &amp; City">' in new
    assert '<meta property="og:image" content="https://sample.isoworld.xyz/preview.jpg">' in new
    assert '<meta property="og:url" content="https://sample.isoworld.xyz/">' in new
    assert '<meta name="twitter:card" content="summary_large_image">' in new
    assert "(2 tiles)" in new
    assert 'href="https://github.com/artist">@artist</a>' in new
    assert 'href="https://contribute.isoworld.xyz/">Contribute a city</a>' in new
    script = new.split("const C = ", 1)[1].split(";\n", 1)[0]
    assert "</script>" not in script
    assert json.loads(script) == data


def test_shared_renderer_refresh_and_classic_fallback():
    from tools.city_shell import install_renderer, shared_renderer

    city = {"name": "York", "areas": [{"contributor": "artist"}]}
    primary = city_page(city)
    assert shared_renderer() in primary
    assert install_renderer(primary) == primary
    classic = city_page(city, classic=True)
    assert "openseadragon.min.js" in classic and shared_renderer() not in classic
    with pytest.raises(ValueError, match="recorded version"):
        install_renderer(primary.replace("const AVIF_PROBE =", "const CHANGED_PROBE ="))
    with pytest.raises(ValueError, match="Unknown Vancouver renderer"):
        install_renderer("<script>const AVIF_PROBE = false;</script>")


def test_failed_viewer_check_keeps_deployable_build(tmp_path, monkeypatch):
    from tools import publish

    monkeypatch.setenv("ISOWORLD_HOME", str(tmp_path))
    area = tmp_path / "intake/york/centre"
    (area / "tiles").mkdir(parents=True)
    (area / "run.json").write_text(json.dumps({
        "area": "centre", "camera": {}, "tiles": [0, 0, 1, 1], "tile_sha256": {"0_0": "fixture"}
    }))
    (area / "check.json").write_text('{"passed":true,"contributor":"artist","issue":4}')
    publish.Image.new("RGB", (1024, 1024)).save(area / "tiles/0_0.webp")
    old = tmp_path / "site/york/index.html"
    old.parent.mkdir(parents=True)
    old.write_text("last passing release")
    config = tmp_path / "site/york.wrangler.jsonc"
    config.write_text("last passing config")

    def fail(output):
        assert (output / "classic.html").is_file()
        assert (output / "preview.jpg").is_file()
        with publish.Image.open(output / "preview.jpg") as preview:
            assert preview.size == (1200, 630)
        raise RuntimeError("synthetic browser failure")

    monkeypatch.setattr(publish, "check_viewer", fail)
    with pytest.raises(ValueError, match="at least 200 tiles"):
        publish.build("york", publish.ROOT / "web/city/openseadragon.min.js")
    with pytest.raises(RuntimeError, match="synthetic browser failure"):
        publish.build("york", publish.ROOT / "web/city/openseadragon.min.js", allow_small=True)
    assert old.read_text() == "last passing release"
    assert config.read_text() == "last passing config"
