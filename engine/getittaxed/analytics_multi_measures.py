"""Independent additive measures over one verified physical row population.

These are not a join of independently summed reports. Each requested measure
must be an admitted, complete numeric fact column; every total, breakdown and
window uses the exact primary row membership. Values with different units
are never added to each other. Ranking remains based on the primary measure.
"""
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction

from .analytics_input import COUNT_METRIC, _TextRadix, decimal_value, resolve, verify_units
from .analytics_periods import checked, ratio, text
from .contracts import fingerprint


def requested_metrics(params, base, metric, metrics):
    names=params.get("additional_metrics",[])
    if not isinstance(names,list) or len(names)>8 or any(
            not isinstance(name,str) or not name.strip() or len(name)>512 for name in names):
        raise ValueError("Choose up to eight additional named additive measures.")
    if not names:
        return []
    if params.get("accounting_sign","reject")!="reject" or params.get("currency_to") or params.get("unpivot"):
        raise ValueError("Additional measures need original numeric fields. Analyze each converted, signed or unpivoted measure separately.")
    names=[resolve(base.columns,name) for name in names]
    if len(set(names))!=len(names) or metric in names:
        raise ValueError("Additional measures must be distinct from each other and the primary measure.")
    forbidden={base.roles.get(key) for key in ("target","average_inventory","date")}
    for name in names:
        if name not in metrics or name not in base.info["columns"] or name in forbidden or name==COUNT_METRIC:
            raise ValueError(f"{name!r} is not a complete additive fact measure. Choose an original numeric amount or quantity, not an identifier, lookup or target.")
    return names


def _basis(base,records,metric):
    roles=base.roles
    money={roles.get(key) for key in ("amount","cost","returns")}
    quantity={roles.get(key) for key in ("quantity","movement","return_qty")}
    tags=[]
    for role in ("currency","unit"):
        field=roles.get(role)
        if field and not (role=="unit" and metric in money):
            tags.append(role+": "+str(records[0].fields[field]))
    return "; ".join(tags) or "Original source units (confirm basis)"


def analyze_measures(records,base,tables,metric,metrics,rows,ranking,lineage,comparisons,group_windows,params,
                     warnings,*,check_radix=False,rolling=False):
    names=requested_metrics(params,base,metric,metrics)
    if not names:
        return {"names":[],"totals":[],"groups":[],"series":[],"comparisons":[],"partitions":[]}
    population={r.ref:r for r in records}
    if len(population)!=len(records):
        raise ArithmeticError("Additional measures require unique fact row identities.")
    windows=[*comparisons,*(group_windows or [])]
    cost=(len(records)*384+len(names)*(len(rows)+len(lineage)+len(windows))*1800
          +sum(len(r["evidence"])*64 for r in rows+lineage)
          +sum((len(w["current_evidence"])+len(w["previous_evidence"]))*64 for w in windows))
    if cost>params.get("max_memory_mb",256)*1024**2//3:
        raise ValueError("Additional measures exceed the memory budget. Narrow the scope or choose fewer measures.")
    result={"names":names,"totals":[],"groups":[],"series":[],"comparisons":[],"partitions":[]}
    if params.get("action") == "forecast":
        # The private worker uses these independently read values to reconstruct
        # calendar and group histories. They are not a caller-provided series.
        if len(names)*len(records)*384+cost > params.get("max_memory_mb",256)*1024**2//3:
            raise ValueError("Additional forecast evidence exceeds the memory budget.")
        result["forecast_basis"] = {}
    primary_groups=defaultdict(list)
    for row in rows:
        primary_groups[row["dimension"]].append(row)
    rank_by_dimension={row["dimension"]:row for row in ranking}
    places=params.get("places",2)
    for name in names:
        verify_units(base,records,name,{**params,"weight_column":None,"currency_to":None})
        radix=_TextRadix([t for t in tables if t.info.get("kind")=="facts"]) if "decimal_separator" not in params else None
        values={}
        for record in records:
            raw=record.fields[name]
            value=decimal_value(raw,params.get("decimal_separator","."))
            if value is None:
                raise ValueError(f"Incomplete or invalid additional measure {name!r} at {record.ref}.")
            values[record.ref]=value
            if radix:
                radix.observe(record.ref,raw)
        if radix:
            radix.verify(name,check_radix,warnings)
        if "forecast_basis" in result:
            result["forecast_basis"][name] = {ref:text(value) for ref,value in values.items()}
        def amount(refs):
            if len(set(refs))!=len(refs) or any(ref not in values for ref in refs):
                raise ArithmeticError("Additional measure source membership disagrees.")
            return checked(sum((values[ref] for ref in refs),D(0)),
                           sum((Fraction(values[ref]) for ref in reversed(refs)),Fraction(0)))
        basis=_basis(base,records,name)
        grand=amount(list(population))
        result["totals"].append({"metric":name,"value":text(grand),"lines":len(records),"unit_basis":basis,
                                 "membership_sha256":fingerprint(sorted(population))})
        for dimension,groups in primary_groups.items():
            independently=defaultdict(list)
            for record in reversed(records):
                raw=record.fields[dimension]
                independently[("" if raw is None else str(raw),raw is None)].append(record.ref)
            shown=D(0)
            for group in groups:
                refs=group["evidence"]
                expected=independently.pop((group["group"],group["missing_group"]),None)
                if expected is None or Counter(refs)!=Counter(expected) or len(refs)!=group["lines"]:
                    raise ArithmeticError("Additional measure group membership disagrees.")
                value=amount(refs)
                shown+=value
                result["groups"].append({"metric":name,"dimension":dimension,"group":group["group"],
                    "missing_group":group["missing_group"],"primary_rank":group["rank"],
                    "value":text(value),"lines":len(refs),"unit_basis":basis,
                    "membership_sha256":fingerprint(sorted(refs))})
            omitted_refs=[ref for refs in independently.values() for ref in refs]
            omitted=amount(omitted_refs)
            rank=rank_by_dimension.get(dimension)
            if (rank is None and independently or rank is not None and
                    len(independently)!=rank["groups_omitted"]):
                raise ArithmeticError("Additional measure ranked residual disagrees.")
            if Fraction(shown)+Fraction(omitted)!=Fraction(grand):
                raise ArithmeticError("Additional measure partition does not reconcile.")
            result["partitions"].append({"metric":name,"dimension":dimension,"shown":text(shown),
                "omitted":text(omitted),"total":text(grand),"groups_omitted":len(independently),
                "unit_basis":basis,"ranking_basis":"Primary measure only"})
        series_total=D(0)
        series_refs=Counter()
        for row in lineage:
            refs=row["evidence"]
            if len(refs)!=row["lines"]:
                raise ArithmeticError("Additional measure series membership disagrees.")
            value=amount(refs)
            series_total+=value
            series_refs.update(refs)
            result["series"].append({"metric":name,"date":row["date"],"value":text(value),
                "lines":len(refs),"unit_basis":basis,"membership_sha256":fingerprint(sorted(refs))})
        if lineage and not rolling and (Fraction(series_total)!=Fraction(grand) or series_refs!=Counter(population.keys())):
            raise ArithmeticError("Additional measure series does not reconcile.")
        for window in windows:
            sides=[]
            for side in ("current","previous"):
                refs=window[side+"_evidence"]
                if len(refs)!=window[side+"_lines"]:
                    raise ArithmeticError("Additional measure comparison membership disagrees.")
                value=amount(refs)
                sides.append(value if refs and window[side] is not None else None)
            current,previous=sides
            delta=None if current is None or previous is None else checked(
                current-previous,Fraction(current)-Fraction(previous))
            result["comparisons"].append({"metric":name,"dimension":window.get("dimension"),
                "group":window.get("group"),"missing_group":window.get("missing_group"),
                "period":window["period"],"current":text(current),"previous":text(previous),
                "difference":text(delta),"change_pct":ratio(delta,previous,places),
                "current_start":window["current_start"],"current_end":window["current_end"],
                "previous_start":window["previous_start"],"previous_end":window["previous_end"],
                "unit_basis":basis})
    warnings.append("Additional measures use the same selected physical rows and their own original units. Group ranking is based only on the primary measure.")
    return result
