import datetime as dt

from cyphertune.cli import parse_params


def test_iso_datetime_strings_become_datetimes():
    (b,) = parse_params('{"d": "2012-01-01T00:00:00Z", "name": "India", "n": 3}')
    assert b["d"] == dt.datetime(2012, 1, 1, tzinfo=dt.timezone.utc)
    assert b["name"] == "India" and b["n"] == 3


def test_explicit_date_and_list_of_bindings():
    bs = parse_params('[{"d": {"$date": "2012-01-01"}}, {"d": {"$datetime": "2012-01-02"}, "xs": ["a", "b"]}]')
    assert bs[0]["d"] == dt.date(2012, 1, 1)
    assert bs[1]["d"] == dt.datetime(2012, 1, 2, tzinfo=dt.timezone.utc)
    assert bs[1]["xs"] == ["a", "b"]


def test_plain_date_strings_stay_strings():
    (b,) = parse_params('{"d": "2012-01-01"}')
    assert b["d"] == "2012-01-01"
