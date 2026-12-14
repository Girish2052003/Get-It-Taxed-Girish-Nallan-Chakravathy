"""Reviewed, recoverable coordination of the four existing factory reset scopes.

Each owner keeps its own durable commit and compare-and-set validation.
There is deliberately no cross-store atomicity claim. A restart or an
exception leaves a progress record, and a fresh review is required before
applying remaining changes. No credentials, source files, learned samples,
models, conversation history or forecasts enter this progress record.
"""
import hashlib
import json

from .config import atomic_json
from .intelligence.alia.policy import PolicyStore
from .intelligence.store import digest
from .modes import requested_mode

STEPS = (
    ("profiles", "All workspace profiles", {"all_modes": True}),
    ("runtime", "Shared execution limits", {"group": "runtime"}),
    ("aicl", "Shared machine learning tuning", {"group": "aicl_tuning"}),
    ("alia", "Shared autonomous intelligence resources", {"group": "alia_resources"}),
)
_VERSION = 1


def _path(profiles):
    return profiles.root / "factory-reset-progress.json" if profiles.root is not None else None


def progress(profiles):
    path = _path(profiles)
    if path is None or not path.exists():
        return None
    try:
        if path.is_symlink() or path.stat().st_size > 16384:
            raise ValueError("Invalid reset journal.")
        record = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or set(record) != {"version","operation","status","steps"}
                or record["version"] != _VERSION or record["status"] not in ("running","incomplete","complete")
                or not isinstance(record["operation"],str) or len(record["operation"]) != 64
                or not isinstance(record["steps"],list) or len(record["steps"])!=len(STEPS)):
            raise ValueError("Invalid reset journal.")
        for item, (key, label, _) in zip(record["steps"],STEPS,strict=True):
            if (not isinstance(item,dict) or set(item)!={"id","label","status"}
                    or item["id"]!=key or item["label"]!=label
                    or item["status"] not in ("pending","running","complete","needs_review")):
                raise ValueError("Invalid reset step.")
        return record
    except (OSError,ValueError,TypeError,KeyError):
        return {"status":"unavailable","steps":[]}


def _idle(app):
    if (app.active or app.workspace_cancel is not None or app.intelligence_busy or app.reconfiguring
            or app.local_models.is_busy or (app.ml_provisioner is not None and app.ml_provisioner.busy)):
        raise ValueError("Finish the current task before restoring application defaults.")


def _owner(profiles, key):
    if key=="profiles":
        return digest(profiles.data)
    if key=="runtime":
        path=profiles.app.store.path
        if path.is_symlink():
            raise ValueError("The runtime settings must be a regular local file.")
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    if key=="aicl":
        return digest(profiles.learning)
    return digest(PolicyStore(profiles.app.data_dir).get())


def _review(profiles, mode, context, selector):
    args={**context,"mode":mode,**selector}
    view=profiles.dispatch("workspace.reset",{**args,"preview":True})
    return args, view["preview"]


def restore(profiles, params, mode):
    if set(params)-{"group","mode","scope","company","workspace_id","level","search","preview","confirmation","revision"}:
        raise ValueError("Review the coordinated factory reset separately from other settings changes.")
    if type(params.get("preview",False)) is not bool:
        raise ValueError("Preview must be a boolean.")
    if "revision" in params and (type(params["revision"]) is not int or params["revision"]!=profiles.data["revision"]):
        raise ValueError("Workspace preferences changed. Review again.")
    if not profiles.available or profiles.root is None:
        raise ValueError("Restore the local settings namespace first.")
    app=profiles.app
    _idle(app)
    context={k:v for k,v in params.items() if k in ("company","workspace_id","scope","level","search")}
    existing=progress(profiles)
    if existing is not None and existing["status"]=="unavailable":
        raise ValueError("The previous factory reset progress is unreadable. Review private settings recovery before proceeding.")
    snapshots={key:_owner(profiles,key) for key,_,_ in STEPS}
    reviewed=[]
    for key,label,selector in STEPS:
        args, preview=_review(profiles,mode,context,selector)
        reviewed.append((key,label,args,preview))
    changes=[{**entry,"key":label+" / "+entry["key"],"subsystem":key}
             for key,label,_,review in reviewed for entry in review["changes"]]
    token=digest([_VERSION,"maximum_application",str(profiles.root),mode,context,
                  snapshots,existing,[(key,review["token"]) for key,_,_,review in reviewed]])
    if params.get("preview"):
        view=profiles.dispatch("workspace.settings",{**context,"mode":mode})
        consequences=[
            "Restore maximum factory defaults for all workspace profiles, shared execution limits, AICL tuning and ALIA resource settings.",
            "These are four separately committed stores. A stopped reset needs a fresh review of remaining changes; it is not automatically replayed.",
            "Provider definitions, credentials, cost ceilings, update trust, model assets, learned knowledge, reports, source files and retained history are not deleted.",
            "Shared learning and autonomy permissions stay unchanged. Workspace tracking permissions return to their safe factory choices.",
            "Specialized provider, algorithm-parameter, update and memory controls are not reset by this operation.",
        ]
        if existing and existing["status"]!="complete":
            consequences.append("A previous reset was interrupted. This new review describes the actual current settings, including any already completed steps.")
        view["preview"]={"scope":"application","token":token,"changes":changes,
                         "steps":[{"id":key,"label":label,"changes":len(p["changes"])} for key,label,_,p in reviewed],
                         "consequences":consequences}
        return view
    if params.get("confirmation")!=token:
        raise ValueError("Review the exact coordinated factory reset first. The settings may have changed.")
    path=_path(profiles)
    if path.is_symlink():
        raise ValueError("The factory reset progress must be a local regular file.")
    journal={"version":_VERSION,"operation":token,"status":"running",
             "steps":[{"id":key,"label":label,"status":"pending"} for key,label,_ in STEPS]}
    atomic_json(path,journal)
    from .workspace_settings import Profiles
    for i,(key,label,args,original_review) in enumerate(reviewed):
        item=journal["steps"][i]
        try:
            _idle(app)
            live=Profiles(app)
            if live.root!=profiles.root:
                raise ValueError("The active settings namespace changed.")
            # A different process may have changed an uncommitted owner.
            # Do not silently restore values not included in the review.
            for remaining,_,_ in STEPS[i:]:
                if _owner(live,remaining)!=snapshots[remaining]:
                    raise ValueError("An uncommitted settings store changed after review.")
            _, fresh=_review(live,mode,context,STEPS[i][2])
            if fresh["changes"]!=original_review["changes"]:
                raise ValueError("The reviewed settings change no longer matches.")
            item["status"]="running"
            atomic_json(path,journal)
            live.dispatch("workspace.reset",{**args,"confirmation":fresh["token"]})
            checked=Profiles(app)
            if checked.root!=profiles.root:
                raise ValueError("The active settings namespace changed after committing.")
            _, remaining=_review(checked,mode,context,STEPS[i][2])
            if remaining["changes"]:
                raise ValueError("A committed store did not match its factory settings.")
            item["status"]="complete"
            atomic_json(path,journal)
        except Exception:
            # Even an error after a store's commit point must not claim
            # rollback. A fresh review uses actual stores, not the journal.
            item["status"]="needs_review"
            journal["status"]="incomplete"
            atomic_json(path,journal)
            break
    else:
        journal["status"]="complete"
        atomic_json(path,journal)
    final=Profiles(app)
    if final.root!=profiles.root:
        raise ValueError("The account changed during factory restoration. Review the current account separately.")
    view=final.dispatch("workspace.settings",{**context,"mode":mode})
    view["factory_reset"]=journal
    return view
