"""Graph schema used by the small-graph generators and the counterexample checker.

A schema has node kinds (a kind = one allowed combination of labels, named after its most specific label), relationship
kinds (type, source kinds, target kinds, property types) and a text description given to the language models.
`ACTIVE` is the schema in use; `use()` replaces it (by default the LDBC SNB schema of the pilots).
"""
from __future__ import annotations


class Schema:
    DT, DATE, INT, STR, STRLIST, FLOAT, BOOL = "datetime", "date", "int", "str", "strlist", "float", "bool"

    def __init__(self, node_kinds: dict, rel_kinds: list, text: str = "", sizes: dict | None = None):
        self.NODE_KINDS = node_kinds          # kind -> (extra labels, {property: type})
        self.REL_KINDS = rel_kinds            # [(type, source kinds, target kinds, {property: type})]
        self.text = text
        self.sizes = sizes or {k: 3 for k in node_kinds}
        groups: dict[str, list[str]] = {}
        for kind, (extra, _) in node_kinds.items():
            for label in extra:
                groups.setdefault(label, []).append(kind)
        self.label_groups = groups            # label carried by several kinds -> those kinds
        self.unique_pairs: set[str] = set()   # relationship types with at most one relationship per pair of nodes
        self.no_parallel = False              # at most one relationship of each type from a node to another
        self.mined = None                     # confirmed data constraints (cyphertune.constraints.Constraints)

    def labels_of(self, kind: str) -> list[str]:
        custom = getattr(self, "kind_labels", None)
        if custom and kind in custom:
            return list(custom[kind])
        return [kind, *self.NODE_KINDS[kind][0]]

    def kinds_with_label(self, label: str) -> list[str]:
        return [k for k in self.NODE_KINDS if label in self.labels_of(k)]

    def kind_of_label(self, label: str) -> str | None:
        """The kind named by `label`, or the only kind that carries it."""
        if label in self.NODE_KINDS:
            return label
        kinds = self.kinds_with_label(label)
        return kinds[0] if len(kinds) == 1 else None


ACTIVE = Schema({}, [])


def use(schema: Schema) -> None:
    ACTIVE.__dict__.clear()
    ACTIVE.__dict__.update(schema.__dict__)


def _default():
    from . import schema_ldbc
    use(schema_ldbc.SCHEMA)


_default()
