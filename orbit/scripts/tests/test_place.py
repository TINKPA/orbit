"""Tests for place.py — the household place book.

The book and the ledgers live in tmp_path; MapKit is never reached
(resolve is replaced by a stub).

  python3 -m pytest scripts/tests/test_place.py -v
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ek_sync  # noqa: E402
import orbit_config  # noqa: E402
import place  # noqa: E402

BOOK = '''# the household place book
places:
- slug: happypaw-club-westside
  title: "Happypaw! Club Westside"
  address: "1200 Sample Ave, Springfield, CA 90000, United States"
  lat: 34.111111
  lon: -118.222222
  aliases: ["Happypaw! Club", "Happy Paw", "Milo's spot"]
  confirmed: "2026-12-16"
- slug: home
  title: "Home"
  address: "1 Example St, Springfield, CA 90000, United States"
  aliases: ["家"]
  confirmed: "2026-09-12"
'''

CAND = {"title": "Lakeside School of Dentistry Faculty Practice",
        "address": "400 W 10th St, Unit 401, Springfield, CA 90000, United States",
        "lat": 34.333333, "lon": -118.444444}


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "20_Areas/Pet").mkdir(parents=True)
    book = tmp_path / "vocab/places.yaml"
    book.parent.mkdir()
    book.write_text(BOOK, encoding="utf-8")
    c = orbit_config.Config({"root": str(root), "places_vocab": str(book)})
    monkeypatch.setattr(ek_sync, "SCAN_GLOBS", (
        str(root / "20_Areas/*/admin/calendar.html"),))
    return c


def ledger(cfg, rel, divs):
    p = os.path.join(cfg.root, rel, "admin", "calendar.html")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w", encoding="utf-8").write("<html><body>\n%s\n</body></html>"
                                         % "\n".join(divs))


def ev(i, title, start, loc=None, cal="Family"):
    attr = (" data-structuredLocation='%s'" % json.dumps(loc)) if loc else ""
    return ('<div class="ek-event" id="%s" data-calendar="%s" data-start="%s" '
            'data-end="%s"%s>%s</div>' % (i, cal, start, start, attr, title))


def lines(capsys):
    return [json.loads(l) for l in capsys.readouterr().out.splitlines() if l]


def test_book_reads_with_floats_and_quotes(cfg):
    ps = place.load(cfg)
    assert [p["slug"] for p in ps] == ["happypaw-club-westside", "home"]
    assert ps[0]["lat"] == 34.111111 and ps[1]["lat"] is None
    assert ps[0]["aliases"][2] == "Milo's spot"
    assert place.structured(ps[0]) == {
        "title": "Happypaw! Club Westside",
        "address": "1200 Sample Ave, Springfield, CA 90000, United States",
        "lat": 34.111111, "lon": -118.222222}
    assert "lat" not in place.structured(ps[1])


def test_find_by_alias_ignores_case_and_punctuation(cfg):
    hits = place.find_places(place.load(cfg), "at happy paw")
    assert hits and hits[0][0]["slug"] == "happypaw-club-westside"
    assert place.find_places(place.load(cfg), "happypaw")[0][2] == "exact"
    assert place.find_places(place.load(cfg), "家")[0][0]["slug"] == "home"
    assert place.find_places(place.load(cfg), "Dentist") == []


def test_find_reports_the_series_and_used_locations(cfg, capsys):
    loc = {"title": "Happypaw! Club", "address": "1200 Sample Ave, Springfield, CA 90000"}
    ledger(cfg, "20_Areas/Pet", [
        ev("pet-happypaw-20260601", "Milo grooming (Happypaw! Club)",
           "2026-06-01T10:00:00-07:00", loc),
        ev("pet-happypaw-20261001", "Milo grooming (Happypaw! Club)",
           "2026-10-01T10:00:00-07:00", loc),
        ev("pet-happypaw-20261218", "Milo paw trim", "2026-12-18T15:30:00-08:00"),
        ev("pet-vet-20261101", "Milo vet", "2026-11-01T10:00:00-07:00"),
    ])
    assert place.main(["find", "Happypaw", "--id", "pet-happypaw-20261218"],
                      cfg=cfg) == 0
    out = lines(capsys)
    kinds = [o["match"] for o in out]
    assert kinds[0] == "place"
    ser = [o for o in out if o["match"] == "series"]
    assert [s["id"] for s in ser] == ["pet-happypaw-20261001",
                                      "pet-happypaw-20260601"]
    assert ser[0]["location"]["address"].startswith("1200 Sample")
    assert ser[0]["calendar"] == "Family"
    used = [o for o in out if o["match"] == "used"]
    assert len(used) == 1 and used[0]["id"] == "pet-happypaw-20261001"


def test_find_nothing_exits_1(cfg, capsys):
    assert place.main(["find", "Nowhere Special"], cfg=cfg) == 1
    assert lines(capsys)[-1]["match"] is None


def test_add_appends_in_place_and_reads_back(cfg, monkeypatch, capsys):
    monkeypatch.setattr(place, "resolve", lambda q: [CAND])
    ino = os.stat(cfg.places_vocab).st_ino
    rc = place.main(["add", "lakeside-faculty-practice",
                     "Lakeside Faculty Practice", "--title",
                     "Lakeside Faculty Practice", "--alias", "Lakeside 牙科",
                     "--alias", "Lakeside", "--expect",
                     "400 W. 10th St., Suite 401, Springfield, CA 90000"],
                    cfg=cfg)
    assert rc == 0, capsys.readouterr()
    assert os.stat(cfg.places_vocab).st_ino == ino        # same file, ACL kept
    p = place.by_slug(place.load(cfg), "lakeside-faculty-practice")
    assert p["address"].startswith("400 W 10th St, Unit 401")
    assert p["aliases"] == ["Lakeside 牙科", "Lakeside"] and p["lon"] == -118.444444
    assert open(cfg.places_vocab).read().startswith("# the household")


def test_add_refuses_a_candidate_at_another_address(cfg, monkeypatch, capsys):
    monkeypatch.setattr(place, "resolve", lambda q: [CAND])
    rc = place.main(["add", "lakeside", "Lakeside", "--expect",
                     "300 W 10th St, Springfield"], cfg=cfg)
    assert rc == 1 and "NOT added" in lines(capsys)[-1]["err"]
    assert place.by_slug(place.load(cfg), "lakeside") is None


def test_add_refuses_a_slug_or_place_already_there(cfg, monkeypatch, capsys):
    cd = {"title": "Happypaw! Club Westside",
          "address": "1200 Sample Ave, Springfield, CA 90000, United States"}
    monkeypatch.setattr(place, "resolve", lambda q: [cd])
    assert place.main(["add", "home", "x"], cfg=cfg) == 1
    assert place.main(["add", "happypaw-2", "Happypaw"], cfg=cfg) == 1
    errs = [o["err"] for o in lines(capsys)]
    assert "already in the book" in errs[0] and "happypaw-club-westside" in errs[1]


def test_member_side_add_prints_the_entry_and_writes_nothing(
        cfg, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(place, "resolve", lambda q: [CAND])
    cfg.shared_mount = str(tmp_path / "vocab")      # the book is on the mount
    before = open(cfg.places_vocab).read()
    assert place.main(["add", "lakeside", "Lakeside"], cfg=cfg) == place.OWNER_ONLY
    out = lines(capsys)[-1]
    assert out["add"] == "owner-only" and "- slug: lakeside" in out["yaml"]
    assert open(cfg.places_vocab).read() == before


def test_entry_yaml_round_trips_through_the_small_parser(tmp_path):
    e = place.make_entry([], "odd-one", dict(CAND, title='O\'Neil "Dental"'),
                         "q", aliases=["a, b", "c#d"], today="2026-12-16")
    text = "places:\n" + place.entry_yaml(e)
    back = orbit_config.parse_yaml(text)["places"][0]
    assert back["title"] == 'O\'Neil "Dental"'
    assert back["aliases"] == ["a, b", "c#d"]
    assert float(back["lat"]) == CAND["lat"]


def test_street_check():
    a = "400 W 10th St, Unit 401, Springfield, CA 90000, United States"
    assert place.street_matches(a, "400 W 10th St, Suite 401, Springfield")
    assert not place.street_matches(a, "400 W 10th St, Suite 402")
    assert not place.street_matches(a, "300 W 10th St")
