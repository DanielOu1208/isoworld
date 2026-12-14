"""tools/registry.py: claim issues, area files, the index, and the issue form's labels."""
import importlib.util
import json
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("registry", ROOT / "tools" / "registry.py")
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)

TERMS = "\n".join(f"- [X] term {i}" for i in range(registry.TERMS))


def body(**over):
    f = {"city": "barcelona", "name": "Barcelona", "area": "port", "lat": "41.3870", "lon": "2.1700",
         "x0": "8", "y0": "1", "x1": "20", "y1": "9", "gpu": "RTX 4080 16 GB", "notes": "", "terms": TERMS}
    f.update(over)
    ids = {v: k for k, v in registry.LABELS.items()}
    return "\n\n".join(f"### {ids[k]}\n\n{v or '_No response_'}" for k, v in f.items())


def issue(number=12, login="ana-b", **over):
    return {"number": number, "user": {"login": login}, "body": body(**over)}


PILOT = [{"author_association": "MEMBER", "body": "Looks good.\n/pilot 11,2 16,5"}]


@pytest.fixture(autouse=True)
def cities(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "CITIES", tmp_path / "cities")
    return tmp_path / "cities"


def record(iss, comments=PILOT):
    d = registry.claim(iss, comments)
    registry.write_area(d)
    registry.write_index(registry.load_all())
    return d


def test_claim_writes_the_toml_exactly_as_the_spec_shows(cities):
    record(issue())
    assert (cities / "barcelona" / "port.toml").read_text() == """\
schema = 1
city = "barcelona"
name = "Barcelona"
area = "port"
contributor = "ana-b"
issue = 12

[camera]
lat = 41.3870
lon = 2.1700

[tiles]
x0 = 8
y0 = 1
x1 = 20
y1 = 9

[pilot]
blocks = [[11, 2], [16, 5]]
"""
    index = json.loads((cities / "index.json").read_text())
    assert index == {"schema": 1, "cities": [{"city": "barcelona", "name": "Barcelona", "camera": [41.387, 2.17],
                     "areas": [{"area": "port", "tiles": [8, 1, 20, 9], "state": "claimed", "issue": 12, "contributor": "ana-b"}]}]}


def test_parse_form_handles_crlf_and_empty_fields():
    f = registry.parse_form(body(notes="").replace("\n", "\r\n"))
    assert f["city"] == "barcelona" and f["notes"] == "" and f["x1"] == "20"


@pytest.mark.parametrize("over, reason", [
    ({"city": "Barcelona"}, "slug"),
    ({"area": "port area"}, "slug"),
    ({"city": "a--b"}, "slug"),
    ({"lat": "41,387"}, "decimal"),
    ({"lat": "91"}, "latitude"),
    ({"x0": "8.5"}, "whole"),
    ({"x1": "8"}, "empty"),
    ({"x0": "0", "x1": "150", "y0": "0", "y1": "90"}, "over the limit"),
    ({"y0": "-50", "y1": "-46"}, "north"),
    ({"x0": "-500", "x1": "-490"}, "within"),
    ({"terms": "- [X] a\n- [ ] b"}, "agreement"),
    ({"gpu": ""}, "missing"),
    ({"name": "<script>"}, "not allowed"),
])
def test_bad_fields_are_refused(over, reason):
    with pytest.raises(registry.Refused, match=reason):
        registry.claim(issue(**over), PILOT)


@pytest.mark.parametrize("comments, reason", [
    ([], "no pilot blocks"),
    ([{"author_association": "NONE", "body": "/pilot 11,2"}], "no pilot blocks"),        # not a maintainer
    ([{"author_association": "OWNER", "body": "/pilot 18,2"}], "not inside"),            # 18+3 > 20
    ([{"author_association": "OWNER", "body": "/pilot 11,2 12,3"}], "overlap"),
    ([{"author_association": "OWNER", "body": "/pilot " + " ".join(f"{8 + 3 * i},1" for i in range(4)) + " 8,5 11,5 14,5"}], "1 to 6"),
])
def test_pilot_blocks(comments, reason):
    with pytest.raises(registry.Refused, match=reason):
        registry.claim(issue(), comments)


def test_last_maintainer_pilot_comment_wins():
    comments = PILOT + [{"author_association": "OWNER", "body": "/pilot 8,1 17,6"},
                        {"author_association": "CONTRIBUTOR", "body": "/pilot 9,1"}]
    assert registry.claim(issue(), comments)["pilot"]["blocks"] == [[8, 1], [17, 6]]


def test_second_area_must_share_camera_and_not_overlap():
    record(issue())
    with pytest.raises(registry.Refused, match="camera"):
        registry.claim(issue(13, area="eixample", lat="41.3900", x0="20", x1="27"),
                       [{"author_association": "OWNER", "body": "/pilot 20,1"}])
    with pytest.raises(registry.Refused, match="overlaps barcelona/port"):
        registry.claim(issue(13, area="eixample", x0="19", x1="27"), [{"author_association": "OWNER", "body": "/pilot 20,1"}])
    with pytest.raises(registry.Refused, match="already claimed"):
        registry.claim(issue(13), PILOT)
    with pytest.raises(registry.Refused, match="already named"):
        registry.claim(issue(13, area="eixample", name="Barna", x0="20", x1="27"), [{"author_association": "OWNER", "body": "/pilot 20,1"}])
    d = record(issue(13, area="eixample", x0="20", x1="27"), [{"author_association": "OWNER", "body": "/pilot 20,1"}])
    assert d["tiles"]["x0"] == 20                                      # touching edges are fine


def test_new_city_on_the_same_ground_is_refused():
    record(issue())
    # another camera 500 m east: its tiles 4..12 reach into port (from 1.37 km)
    with pytest.raises(registry.Refused, match="overlaps barcelona/port"):
        registry.claim(issue(14, city="barna", name="Barna", lon="2.1760", x0="4", x1="12", y0="2", y1="9"),
                       [{"author_association": "OWNER", "body": "/pilot 4,2"}])
    # tiles west of port (-5..3) end east of Barcelona's camera, clear of port
    registry.claim(issue(14, city="barna", name="Barna", lon="2.1760", x0="-5", x1="3", y0="2", y1="9"),
                   [{"author_association": "OWNER", "body": "/pilot 0,2"}])
    record(issue(14, city="barna", name="Barna", lon="2.3000", x0="0", x1="8", y0="2", y1="9"),
           [{"author_association": "OWNER", "body": "/pilot 0,2"}])


def test_reapproving_the_same_issue_updates_its_file(cities):
    record(issue())
    record(issue(), [{"author_association": "OWNER", "body": "/pilot 8,1"}])
    assert tomllib.loads((cities / "barcelona" / "port.toml").read_text())["pilot"]["blocks"] == [[8, 1]]


def test_read_area_rejects_unknown_keys_and_wrong_paths(cities):
    record(issue())
    p = cities / "barcelona" / "port.toml"
    p.write_text(p.read_text().replace("[tiles]", "[tiles]\nz = 3"))
    with pytest.raises(registry.Refused, match="unknown key"):
        registry.load_all()
    record_path = cities / "barcelona" / "other.toml"
    p.rename(record_path)
    with pytest.raises(registry.Refused, match="file must be"):
        registry.load_all()


def test_state_is_optional_and_checked(cities):
    record(issue())
    p = cities / "barcelona" / "port.toml"
    p.write_text(p.read_text().replace("issue = 12\n", 'issue = 12\nstate = "published"\n'))
    assert registry.load_all()[0]["state"] == "published"
    p.write_text(p.read_text().replace('"published"', '"done"'))
    with pytest.raises(registry.Refused, match="state"):
        registry.load_all()


def test_names_are_escaped_in_toml(cities):
    record(issue(name='Sant "Port" Adrià'))
    assert registry.load_all()[0]["name"] == 'Sant "Port" Adrià'


def test_cli_claim_and_check(tmp_path, cities, capsys):
    (tmp_path / "issue.json").write_text(json.dumps(issue()))
    # concatenated pages, as `gh api --paginate` prints them
    (tmp_path / "comments.json").write_text(json.dumps(PILOT) + json.dumps([{"author_association": "NONE", "body": "hi"}]))
    out = tmp_path / "comment.md"
    args = ["--json", "claim", "--issue-json", str(tmp_path / "issue.json"),
            "--comments-json", str(tmp_path / "comments.json"), "--comment-out", str(out)]
    assert registry.main(args) == 0
    assert json.loads(capsys.readouterr().out)["area"] == "barcelona/port"
    assert "cities/barcelona/port.toml" in out.read_text()
    assert registry.main(["check"]) == 0
    (cities / "index.json").write_text("{}")
    assert registry.main(["check"]) == 1
    (tmp_path / "issue.json").write_text(json.dumps(issue(13, area="b", x0="10")))
    assert registry.main(args) == 1
    assert "could not be recorded" in out.read_text()
    assert registry.main(["frobnicate"]) == 3


def test_issue_form_labels_match_the_parser():
    form = (ROOT / ".github" / "ISSUE_TEMPLATE" / "claim.yml").read_text()
    pairs = re.findall(r"^\s+id: (\w+)\n\s+attributes:\n\s+label: (.+)$", form, re.M)
    assert {label: fid for fid, label in pairs} == registry.LABELS
    terms = form.split("id: terms", 1)[1]
    assert terms.count("- label:") == terms.count("required: true") == registry.TERMS


def test_repo_registry_is_valid(monkeypatch):
    """The real cities/ folder, as CI checks it."""
    monkeypatch.setattr(registry, "CITIES", ROOT / "cities")
    assert registry.main(["check"]) == 0


# ---------------------------------------------------------------- pilot approval and upload grants

H = "ab" * 32


def upload_event(login="ana-b", number=12, text=f"/upload {H}"):
    return {"issue": {"number": number}, "comment": {"body": text, "user": {"login": login}}}


def approve_pilot():
    d = registry.set_state(12, "pilot-approved")
    registry.write_area(d)
    return d


def test_pilot_approval_sets_the_state_and_never_moves_back(cities):
    record(issue())
    approve_pilot()
    assert 'state = "pilot-approved"' in (cities / "barcelona" / "port.toml").read_text()
    assert registry.set_state(12, "published")["state"] == "published"
    registry.write_area(registry.set_state(12, "published"))
    with pytest.raises(registry.Refused, match="already published"):
        registry.set_state(12, "pilot-approved")
    with pytest.raises(registry.Refused, match="no area"):
        registry.set_state(99, "pilot-approved")


def test_claim_cannot_be_larger_than_the_cap():
    with pytest.raises(registry.Refused, match="over the limit of 2,500"):
        registry.claim(issue(x0="0", x1="51", y0="0", y1="50"), PILOT)


def test_claim_enforces_min_tiles_while_existing_small_toml_still_loads(cities):
    with pytest.raises(registry.Refused, match="below the minimum of 50"):
        registry.claim(issue(x0="0", x1="7", y0="0", y1="7"), [{"author_association": "OWNER", "body": "/pilot 0,0"}])
    # Existing legacy smaller area files remain valid in load_all()
    d = record(issue())
    p = cities / "barcelona" / "port.toml"
    p.write_text(p.read_text().replace("x1 = 20\ny1 = 9", "x1 = 14\ny1 = 4").replace("[[11, 2], [16, 5]]", "[[8, 1]]"))
    assert len(registry.load_all()) == 1


def test_upload_grant_is_signed_for_the_contributor_only(cities):
    import base64, hashlib, hmac
    record(issue())
    with pytest.raises(registry.Refused, match="not approved yet"):
        registry.upload_grant(upload_event(), "s3cret")
    approve_pilot()
    d, grant, exp = registry.upload_grant(upload_event(login="Ana-B"), "s3cret", now=1000)      # logins ignore case
    payload, sig = grant.split(".")
    assert base64.urlsafe_b64decode(sig + "=") == hmac.new(b"s3cret", payload.encode(), hashlib.sha256).digest()
    got = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert got == {"v": 1, "city": "barcelona", "area": "port", "issue": 12, "login": "ana-b", "rect": [8, 1, 20, 9], "h": H, "exp": 1000 + 72 * 3600}
    for event, why in ((upload_event(login="mallory"), "only @ana-b"), (upload_event(number=13), "no area"),
                       (upload_event(text="/upload abc"), "64-character hash"), (upload_event(text=f"/upload {H}\n/upload {H}"), "64-character hash")):
        with pytest.raises(registry.Refused, match=why):
            registry.upload_grant(event, "s3cret")
    with pytest.raises(registry.Refused, match="not set up"):
        registry.upload_grant(upload_event(), "")


def test_drawn_ground_cannot_be_claimed(cities):
    (cities / "vancouver").mkdir(parents=True)
    (cities / "vancouver" / "drawn.json").write_text(json.dumps(dict(schema=1, city="vancouver", name="Vancouver", url="https://vancouver.isoworld.xyz",
                                                                     camera=dict(lat=49.286, lon=-123.109), tiles=4, rects=[[0, 0, 20, 20]])))
    drawn = registry.load_drawn()
    here = dict(city="vancouver", name="Vancouver", area="east", camera=dict(lat=49.286, lon=-123.109), tiles=dict(x0=20, y0=0, x1=26, y1=6))
    registry.check_drawn(here, drawn)                                                        # beside it: fine
    with pytest.raises(registry.Refused, match="already drawn"):
        registry.check_drawn(here | {"tiles": dict(x0=19, y0=0, x1=26, y1=6)}, drawn)
    with pytest.raises(registry.Refused, match="camera"):
        registry.check_drawn(here | {"camera": dict(lat=49.3, lon=-123.109)}, drawn)
    with pytest.raises(registry.Refused, match="already drawn"):                             # a new city on the same ground
        registry.check_drawn(here | dict(city="burrard", name="Burrard", camera=dict(lat=49.28, lon=-123.11), tiles=dict(x0=1, y0=1, x1=5, y1=5)), drawn)
    index = json.loads(registry.build_index([]))
    assert index["cities"][0]["drawn"] == [[0, 0, 20, 20]] and index["cities"][0]["areas"] == []
