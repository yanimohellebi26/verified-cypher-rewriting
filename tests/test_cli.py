import datetime as dt
import json

import pytest

from cyphertune.cli import InputError, parse_params, read_query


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


@pytest.mark.parametrize("text", ["[]", "3", "[1]", "{", '{"d": {"$date": "yesterday"}}'])
def test_unusable_parameters_are_explained(text):
    with pytest.raises(InputError, match="parameters"):
        parse_params(text)


def test_long_inline_text_is_not_taken_for_a_file_name():
    query = "MATCH (n) WHERE n.name <> '" + "x" * 5000 + "' RETURN n"
    assert read_query(query + ";\n") == query
    assert parse_params(json.dumps({"xs": ["x" * 5000]}))[0]["xs"] == ["x" * 5000]
