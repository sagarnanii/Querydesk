"""Trace repeated amounts through projections, joins and simple derived tables."""

from dataclasses import dataclass, field

from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

# Header table, grain, monetary fields, detail tables which repeat a header.
RULES = [
    ("invoice", "invoiceid", {"total"}, {"invoiceline"}),
    ("invoices", "invoice_id", {"amount_inr"}, {"invoice_lines", "payments"}),
    (
        "payables",
        "invoice_id",
        {"balance_inr", "amount_inr", "paid_inr"},
        {"invoice_lines", "payments"},
    ),
    ("departments", "department_id", {"budget_inr"}, {"purchase_orders", "employees"}),
]


@dataclass
class Source:
    detail: bool = False
    # Maps projected monetary columns to whether the amount has been repeated.
    amounts: dict[str, bool] = field(default_factory=dict)


def _amounts(expr, refs):
    for col in expr.find_all(exp.Column):
        for alias, src in refs.items():
            name = col.name.lower()
            if (not col.table or col.table.lower() == alias) and name in src.amounts:
                yield src.amounts[name]


def _one_row_per_key(scope, refs, header, grain):
    group = scope.expression.args.get("group")
    if not group or not all(isinstance(c, exp.Column) for c in group.expressions):
        return False
    if grain not in {c.name.lower() for c in group.expressions}:
        return False
    if len(group.expressions) == 1:
        return True
    # Adding attributes of the same keyed row (e.g. department and budget)
    # cannot split that row. A detail field such as po_id can, so require
    # every extra field to come from the same explicit base-table alias.
    qualifiers = {c.table.lower() for c in group.expressions}
    if len(qualifiers) != 1 or "" in qualifiers:
        return False
    alias = next(iter(qualifiers))
    if any(src.amounts for key, src in refs.items() if key != alias):
        return False
    return any(
        key.lower() == alias and isinstance(obj, exp.Table) and obj.name.lower() == header
        for key, (_, obj) in scope.selected_sources.items()
    )


def _project(scope, refs, header, grain):
    grouped = _one_row_per_key(scope, refs, header, grain)
    result = Source(detail=any(s.detail for s in refs.values()) and not grouped)
    for i, expr in enumerate(scope.expression.selects):
        if expr.is_star:
            for alias, src in refs.items():
                if isinstance(expr, exp.Star) or expr.table.lower() == alias:
                    result.amounts.update(src.amounts)
            continue
        flags = list(_amounts(expr, refs))
        if flags:
            name = scope.outer_columns[i] if i < len(scope.outer_columns) else expr.alias_or_name
            result.amounts[name.lower()] = any(flags) and not grouped
    return result


def check_business_rules(tree):
    """Conservative checks for the known one-to-many relationships in the samples."""
    scopes = traverse_scope(tree)
    for header, grain, fields, children in RULES:
        derived = {}
        for scope in scopes:
            refs = {}
            for alias, (_, obj) in scope.selected_sources.items():
                if isinstance(obj, exp.Table):
                    name = obj.name.lower()
                    src = Source(
                        name in children, dict.fromkeys(fields, False) if name == header else {}
                    )
                else:
                    src = derived.get(obj, Source())
                refs[alias.lower()] = Source(src.detail, src.amounts.copy())
            for alias, src in refs.items():
                if any(other.detail for key, other in refs.items() if key != alias):
                    src.amounts = dict.fromkeys(src.amounts, True)
            for agg in scope.expression.find_all(exp.AggFunc, exp.Anonymous):
                if agg.find_ancestor(exp.Select) is not scope.expression:
                    continue
                sensitive = isinstance(agg, (exp.Sum, exp.Avg)) or agg.name.lower() == "total"
                if sensitive and any(_amounts(agg, refs)):
                    raise ValueError(
                        "Double counting risk. Aggregate detail values by key before joining or use line-level amounts."
                    )
            derived[scope] = _project(scope, refs, header, grain)
