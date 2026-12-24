"""Declared schema of the LDBC SNB graph, as given to the rewriters (pilot/schema.txt).

Only what the schema text states is declared: labels and their exclusive sub-labels, property types, relationship
endpoints. Cardinalities are NOT declared (the schema text does not say that a person has exactly one city), so a
rewrite that relies on them is not equivalent on every conforming database.
"""
from __future__ import annotations

DT, DATE, INT, STR, STRLIST = "datetime", "date", "int", "str", "strlist"

# kind -> (extra labels that the node always carries, properties)
NODE_KINDS = {
    "Person": ((), {"id": INT, "firstName": STR, "lastName": STR, "gender": STR, "birthday": DATE, "creationDate": DT,
                    "locationIP": STR, "browserUsed": STR, "speaks": STRLIST, "email": STRLIST}),
    "Post": (("Message",), {"id": INT, "creationDate": DT, "imageFile": STR, "locationIP": STR, "browserUsed": STR,
                            "language": STR, "content": STR, "length": INT}),
    "Comment": (("Message",), {"id": INT, "creationDate": DT, "locationIP": STR, "browserUsed": STR, "content": STR,
                               "length": INT}),
    "Forum": ((), {"id": INT, "title": STR, "creationDate": DT}),
    "Tag": ((), {"id": INT, "name": STR, "url": STR}),
    "TagClass": ((), {"id": INT, "name": STR, "url": STR}),
    "City": (("Place",), {"id": INT, "name": STR, "url": STR}),
    "Country": (("Place",), {"id": INT, "name": STR, "url": STR}),
    "Continent": (("Place",), {"id": INT, "name": STR, "url": STR}),
    "University": (("Organisation",), {"id": INT, "name": STR, "url": STR}),
    "Company": (("Organisation",), {"id": INT, "name": STR, "url": STR}),
}
MESSAGE = ("Post", "Comment")

# (type, source kinds, target kinds, properties)
REL_KINDS = [
    ("KNOWS", ("Person",), ("Person",), {"creationDate": DT}),
    ("HAS_CREATOR", MESSAGE, ("Person",), {"creationDate": DT}),
    ("REPLY_OF", ("Comment",), MESSAGE, {"creationDate": DT}),
    ("CONTAINER_OF", ("Forum",), ("Post",), {"creationDate": DT}),
    ("HAS_MEMBER", ("Forum",), ("Person",), {"creationDate": DT}),
    ("HAS_MODERATOR", ("Forum",), ("Person",), {"creationDate": DT}),
    ("HAS_TAG", ("Forum",), ("Tag",), {"creationDate": DT}),
    ("HAS_TAG", MESSAGE, ("Tag",), {"creationDate": DT}),
    ("HAS_INTEREST", ("Person",), ("Tag",), {"creationDate": DT}),
    ("LIKES", ("Person",), MESSAGE, {"creationDate": DT}),
    ("IS_LOCATED_IN", ("Person",), ("City",), {"creationDate": DT}),
    ("IS_LOCATED_IN", MESSAGE, ("Country",), {"creationDate": DT}),
    ("IS_LOCATED_IN", ("University",), ("City",), {}),
    ("IS_LOCATED_IN", ("Company",), ("Country",), {}),
    ("IS_PART_OF", ("City",), ("Country",), {}),
    ("IS_PART_OF", ("Country",), ("Continent",), {}),
    ("HAS_TYPE", ("Tag",), ("TagClass",), {}),
    ("IS_SUBCLASS_OF", ("TagClass",), ("TagClass",), {}),
    ("STUDY_AT", ("Person",), ("University",), {"classYear": INT, "creationDate": DT}),
    ("WORK_AT", ("Person",), ("Company",), {"workFrom": INT, "creationDate": DT}),
]


def labels_of(kind: str) -> list[str]:
    return [kind, *NODE_KINDS[kind][0]]


SIZES = {"Person": 7, "Post": 6, "Comment": 8, "Forum": 3, "Tag": 4, "TagClass": 3, "City": 3, "Country": 2,
         "Continent": 1, "University": 1, "Company": 1}


def _text() -> str:
    import pathlib
    f = pathlib.Path(__file__).resolve().parents[1] / "pilot" / "schema.txt"
    return f.read_text(encoding="utf-8") if f.exists() else ""


def _build():
    from .schema import Schema
    return Schema(NODE_KINDS, REL_KINDS, _text(), SIZES)


SCHEMA = _build()
