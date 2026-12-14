"""Arithmetic attribution of observed changes, never a causal or zero-fill claim.

For every dimension, rebuild the period partition from the actual source
records and independently compare it with the displayed group membership.
Ranking exclusions are reconciled as a distinct residual, not an actual group.
An unobserved side remains null even though its contribution to the observed
sum is the additive identity. No forecast values enter this calculation.
"""
from collections import defaultdict
from decimal import Decimal as D
from fractions import Fraction

from .analytics_periods import checked, ratio, text
from .contracts import fingerprint


def _amount(records):
    return checked(sum((r.amount for r in records), D(0)),
                   sum((Fraction(r.amount) for r in reversed(records)), Fraction(0)))


def _identity(raw):
    return ("" if raw is None else str(raw), raw is None)


def _commitment(rows):
    return fingerprint(sorted(r.ref for r in rows))


def change_drivers(records, groups, comparisons, ranking, params, warnings):
    enabled = params.get("analytics_change_drivers", True)
    if type(enabled) is not bool:
        raise ValueError("analytics_change_drivers must be true or false.")
    if not enabled or not groups or not comparisons:
        return [], []
    places = params.get("places", 2)
    by_ref = {r.ref: r for r in records}
    if len(by_ref) != len(records):
        raise ArithmeticError("Change attribution requires unique source row references.")
    dimensions = defaultdict(list)
    for group in groups:
        dimensions[group["dimension"]].append(group)
    omissions = {r["dimension"]: r["groups_omitted"] for r in ranking}
    # Bound output before expanding a report. Work includes source membership
    # maps and evidence commitments, not only the number of visible rows.
    memory = params.get("max_memory_mb", 256)
    if type(memory) is not int or memory < 1:
        raise ValueError("max_memory_mb must be a positive whole number")
    upper = len(comparisons) * sum(len(v) + 1 for v in dimensions.values())
    if upper * 2304 + len(records) * 160 > memory * 1024**2 // 4:
        warnings.append("Additional change attribution exceeds the memory budget. "
                        "Primary verified comparisons remain available.")
        return [], []
    prepared = []
    for period in comparisons:
        # Incomplete open-day windows and unobserved entire periods cannot be
        # used as a comparative total. Do not silently substitute zero.
        if period["current"] is None or period["previous"] is None:
            continue
        sides = []
        for side in ("current", "previous"):
            refs = period[side + "_evidence"]
            if len(refs) != period[side + "_lines"] or len(set(refs)) != len(refs):
                raise ArithmeticError("Change attribution period membership disagrees.")
            selected = [by_ref[ref] for ref in refs]
            if _amount(selected) != D(period[side]):
                raise ArithmeticError("Change attribution period amount disagrees.")
            sides.append(selected)
        prepared.append((period, sides))
    drivers, summaries = [], []
    # The residual sentinel cannot collide with any real field value.
    residual = None
    for dimension, visible in dimensions.items():
        labels = {(g["group"], g["missing_group"]) for g in visible}
        members = {}
        for group in visible:
            key = group["group"], group["missing_group"]
            for ref in group["evidence"]:
                if ref in members:
                    raise ArithmeticError("Change attribution has overlapping groups.")
                if _identity(by_ref[ref].fields[dimension]) != key:
                    raise ArithmeticError("Change attribution group identity disagrees.")
                members[ref] = key
        for period, sides in prepared:
            parts = [defaultdict(list), defaultdict(list)]
            omitted_labels = set()
            for index, selected in enumerate(sides):
                for record in selected:
                    # Primary assignment uses the verified displayed groups.
                    # Independent assignment uses the original column value.
                    key = members.get(record.ref, residual)
                    raw_key = _identity(record.fields[dimension])
                    expected = raw_key if raw_key in labels else residual
                    if key != expected:
                        raise ArithmeticError("Change attribution source assignment disagrees.")
                    if key is residual:
                        if not omissions.get(dimension):
                            raise ArithmeticError("An unranked group lost source rows.")
                        omitted_labels.add(raw_key)
                    parts[index][key].append(record)
            if len(omitted_labels) > omissions.get(dimension, 0):
                raise ArithmeticError("Change attribution omitted-group count disagrees.")
            current_total, previous_total = D(period["current"]), D(period["previous"])
            net = checked(current_total - previous_total, Fraction(current_total) - Fraction(previous_total))
            if period["difference"] is None or D(period["difference"]) != net:
                raise ArithmeticError("Change attribution net amount disagrees.")
            rows = []
            for key in parts[0].keys() | parts[1].keys():
                a, b = parts[0].get(key, []), parts[1].get(key, [])
                current, previous = _amount(a), _amount(b)
                delta = checked(current - previous, Fraction(current) - Fraction(previous))
                kind = "ranking_residual" if key is residual else "group"
                presence = "both" if a and b else "current_only" if a else "previous_only"
                label = "Groups not shown by ranking" if key is residual else key[0]
                rows.append({
                    "dimension": dimension, "period": period["period"], "group": label,
                    "missing_group": key[1] if key is not residual else False,
                    "kind": kind, "observed_in": presence,
                    "current": text(current) if a else None,
                    "previous": text(previous) if b else None,
                    "observed_change": text(delta),
                    "current_lines": len(a), "previous_lines": len(b),
                    "current_membership_sha256": _commitment(a),
                    "previous_membership_sha256": _commitment(b),
                    "net_change_share_pct": ratio(delta, net, places),
                })
            # Reconstruct both margins from the actual disjoint partition,
            # then cross-check the serialized changes with exact rationals.
            if (sum(Fraction(row["current"] or "0") for row in rows) != Fraction(current_total)
                    or sum(Fraction(row["previous"] or "0") for row in rows) != Fraction(previous_total)
                    or sum(Fraction(row["observed_change"]) for row in rows) != Fraction(net)):
                raise ArithmeticError("Change attribution partition does not reconcile.")
            amounts = [D(row["observed_change"]) for row in rows]
            increases = sum((x for x in amounts if x > 0), D(0))
            decreases = sum((x for x in amounts if x < 0), D(0))
            movement = checked(increases - decreases, sum(map(abs, map(Fraction, amounts))))
            if Fraction(increases + decreases) != Fraction(net):
                raise ArithmeticError("Positive and negative change contributions disagree.")
            rows.sort(key=lambda row: (-abs(D(row["observed_change"])), row["kind"], row["group"],
                                       row["missing_group"]))
            for rank, row in enumerate(rows, 1):
                row["movement_rank"] = rank
                row["absolute_movement_share_pct"] = ratio(abs(D(row["observed_change"])), movement, places)
            summaries.append({
                "dimension": dimension, "period": period["period"],
                "current": text(current_total), "previous": text(previous_total),
                "net_change": text(net), "positive_contributions": text(increases),
                "negative_contributions": text(decreases), "absolute_movement": text(movement),
                "groups_with_observations": len(rows) - int(bool(omitted_labels)),
                "omitted_groups_with_observations": len(omitted_labels),
                "current_lines": len(sides[0]), "previous_lines": len(sides[1]),
                "status": "reconciled_with_rank_residual" if omitted_labels else "reconciled",
                "basis": "Observed arithmetic only. Blank means no records for that side, not known zero activity. "
                         "Groups can offset each other; contributions are not causes.",
            })
            drivers.extend(rows)
    return summaries, drivers
