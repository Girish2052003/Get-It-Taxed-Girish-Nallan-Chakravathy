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
    places: int
    points: tuple


def retain(app, profiles, current, mode, params, result):
    forecast = result.get("forecast") or {}
    points = forecast.get("predictions")
    if (forecast.get("status") != "ok" or forecast.get("verification", {}).get("passed") is not True
            or forecast.get("verification", {}).get("forecast_is_audit_evidence") is not False
            or not isinstance(points, list) or not points):
        return
    if profiles.root is None or current.root != profiles.root:
        result["scenario_preview"] = {"available": False, "reason": "The local account scope is unavailable."}
        return
    # Retaining a transient second representation is optional. Large reports
    # still support the ordinary full scenario operation and verified export.
    budget = min(current.learning["max_memory_mb"] * 1024**2 // 8, 64 * 1024**2)
    if len(points) * 640 > budget:
        result["scenario_preview"] = {"available": False, "reason": "This projection exceeds the transient preview budget."}
        return
    commitment = forecast.get("receipt_sha256")
    if not commitment or commitment != receipt(forecast):
        raise ArithmeticError("The forecast receipt changed before scenario preview admission.")
    snapshot = Snapshot(profiles.root, current._context_key(mode, params), commitment,
                        forecast["metric"], forecast["settings"]["places"],
                        tuple(tuple(row[key] for key in ("date", "value", "lower", "upper")) for row in points))
    with app.lock:
        app.workspace_projection = snapshot
    result["scenario_preview"] = {"available": True, "receipt_sha256": commitment,
                                  "periods": len(snapshot.points), "max_page": MAX_PAGE,
                                  "basis": "Frozen checked forecast, estimates only; no refit."}


def preview(app, profiles, params):
    if not isinstance(params, dict) or set(params) - {
        "mode", "company", "workspace_id", "receipt_sha256", "scenario_pct", "offset", "limit"
    }:
        raise ValueError("Choose a forecast receipt, scenario change and preview page.")
    mode = requested_mode(params, profiles.default_mode)
    snap = getattr(app, "workspace_projection", None)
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
                  "metric": snap.metric, "scenario_pct": str(percent), "offset": offset,
                  "total": len(snap.points), "rows": data, "first": calculate(snap.points[0]),
                  "last": calculate(snap.points[-1]), "verified_arithmetic": True,
                  "forecast_is_audit_evidence": False,
                  "assumptions": "A proportional change applied to a frozen forecast. This is not a new fit, "
                                 "a prediction of a causal intervention, or an observed fact."}
        result["preview_sha256"] = digest(result)
        return result
