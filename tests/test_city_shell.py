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
    data = {"name": "Sample & City", "areas": [{"contributor": "artist"}],
            "note": "</script>", "contribute": None}
    new = city_page(data)
    assert "Isometric Sample &amp; City" in new
    assert 'href="https://github.com/artist">@artist</a>' in new
    assert 'href="https://contribute.isoworld.xyz/">Contribute a city</a>' in new
    script = new.split("const C = ", 1)[1].split(";\n", 1)[0]
    assert "</script>" not in script
    assert json.loads(script) == data
