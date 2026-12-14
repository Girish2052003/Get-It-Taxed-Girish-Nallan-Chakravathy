"""Session-bound, checked what-if previews of already issued forecasts.

No retraining, source reopening, model calls, history writes or financial
publication occur. The preview operates on an immutable projection snapshot
issued by this host, not on caller-supplied values or verification flags.
"""
from dataclasses import dataclass
from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN
from fractions import Fraction

from .forecast_evidence import display, digest, number, receipt
from .modes import requested_mode

MAX_PAGE = 200


@dataclass(frozen=True)
class Snapshot:
    namespace: object
    context: str
    receipt: str
    metric: str
    frequency: str
    places: int
    points: tuple


def _eligible(report):
    return (report.get("status") == "ok" and report.get("verification", {}).get("passed") is True
            and report.get("verification", {}).get("forecast_is_audit_evidence") is False
            and isinstance(report.get("predictions"), list) and bool(report["predictions"]))


def _projections(forecast):
    """Offer the independently issued overall forecasts, not abbreviated group receipts."""
    if not _eligible(forecast):
        return
    yield forecast, True
    for report in forecast.get("multiresolution", {}).get("results", []):
        if report["frequency"] != forecast["frequency"]:
            yield report, False
    for entry in forecast.get("measure_forecasts", {}).get("results", []):
        if entry.get("status") != "ok":
            continue
        report = entry["report"]
        yield report, False
        for other in report.get("multiresolution", {}).get("results", []):
            if other["frequency"] != report["frequency"]:
                yield other, False


def retain(app, profiles, current, mode, params, result):
    forecast = result.get("forecast") or {}
    if not _eligible(forecast):
        return
    if profiles.root is None or current.root != profiles.root:
        result["scenario_preview"] = {"available": False, "reason": "The local account scope is unavailable."}
        return
    # Keep one immutable snapshot per offered receipt, within one shared
    # transient memory allowance. Primary first; smaller eligible children
    # remain usable even when a large secondary resolution does not fit.
    budget = min(current.learning["max_memory_mb"] * 1024**2 // 8, 64 * 1024**2)
    snapshots, choices, identities = {}, [], set()
    omitted = 0
    context = current._context_key(mode, params)
    for report, primary in _projections(forecast):
        if not _eligible(report):
            continue
        identity = report["metric"], report["frequency"]
        if identity in identities:
            raise ArithmeticError("Duplicate forecast measure and resolution in scenario choices.")
        identities.add(identity)
        points = report["predictions"]
        cost = sum(640 + sum(len(str(row[k])) * 4 for k in ("date","value","lower","upper")) for row in points)
        if cost > budget:
            if primary:
                result["scenario_preview"] = {"available": False, "reason": "This projection exceeds the transient preview budget."}
                return
            omitted += 1
            continue
        commitment = report.get("receipt_sha256")
        if not commitment or commitment != receipt(report) or commitment in snapshots:
            raise ArithmeticError("A forecast receipt changed before scenario preview admission.")
        snap = Snapshot(profiles.root, context, commitment, report["metric"], report["frequency"],
                        report["settings"]["places"],
                        tuple(tuple(row[key] for key in ("date", "value", "lower", "upper")) for row in points))
        snapshots[commitment] = snap
        choices.append({"receipt_sha256": commitment, "metric": snap.metric, "frequency": snap.frequency,
                        "periods": len(snap.points), "primary": primary})
        budget -= cost
    with app.lock:
        app.workspace_projection = snapshots
    first = choices[0]
    result["scenario_preview"] = {"available": True, "receipt_sha256": first["receipt_sha256"],
                                  "periods": first["periods"], "max_page": MAX_PAGE, "options": choices,
                                  "omitted_for_memory": omitted,
                                  "basis": "Frozen checked forecasts; separate measures and resolutions; no refit."}


def preview(app, profiles, params):
    if not isinstance(params, dict) or set(params) - {
        "mode", "company", "workspace_id", "receipt_sha256", "scenario_pct", "offset", "limit"
    }:
        raise ValueError("Choose a forecast receipt, scenario change and preview page.")
    mode = requested_mode(params, profiles.default_mode)
    key = params.get("receipt_sha256")
    snapshots = getattr(app, "workspace_projection", None)
    snap = snapshots.get(key) if isinstance(snapshots, dict) and isinstance(key, str) else None
    if (snap is None or profiles.root is None or profiles.root != snap.namespace
            or profiles._context_key(mode, params) != snap.context
            or params.get("receipt_sha256") != snap.receipt):
        raise ValueError("This forecast preview is no longer available in the current workspace. Run a fresh forecast.")
    offset, limit = params.get("offset", 0), params.get("limit", 24)
    if type(offset) is not int or type(limit) is not int or not 0 <= offset < len(snap.points) or not 1 <= limit <= MAX_PAGE:
        raise ValueError("Choose a valid preview page.")
    with localcontext() as ctx:
        ctx.prec = 256
        ctx.rounding = ROUND_HALF_EVEN
        percent = number(params.get("scenario_pct"))
        if not -100 <= percent <= 1000000:
            raise ValueError("Scenario change must be between -100 and 1000000 percent.")
        factor = 1 + percent / 100
        expected_factor = 1 + Fraction(percent) / 100
        def calculate(row):
            date, value, lower, upper = row
            result = {"date": date, "baseline": value}
            for key, raw in (("value", value), ("lower", lower), ("upper", upper)):
                amount = D(raw) * factor
                exact = Fraction(raw) * expected_factor
                if Fraction(amount) != exact:
                    raise ArithmeticError("Scenario amount disagrees with exact arithmetic.")
                displayed = display(amount, snap.places)
                if Fraction(displayed) != Fraction(round(exact * 10**snap.places), 10**snap.places):
                    raise ArithmeticError("Scenario display rounding disagrees.")
                result[key] = displayed
            if not D(result["lower"]) <= D(result["value"]) <= D(result["upper"]):
                raise ArithmeticError("Scenario interval ordering disagrees.")
            return result
        data = [calculate(row) for row in snap.points[offset:offset+limit]]
        result = {"status": "ok", "kind": "hypothetical_preview", "source_receipt_sha256": snap.receipt,
                  "metric": snap.metric, "frequency": snap.frequency, "scenario_pct": str(percent), "offset": offset,
                  "total": len(snap.points), "rows": data, "first": calculate(snap.points[0]),
                  "last": calculate(snap.points[-1]), "verified_arithmetic": True,
                  "forecast_is_audit_evidence": False,
                  "assumptions": "A proportional change applied to a frozen forecast. This is not a new fit, "
                                 "a prediction of a causal intervention, or an observed fact."}
        result["preview_sha256"] = digest(result)
        return result
