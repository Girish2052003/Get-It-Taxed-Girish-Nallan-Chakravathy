"""User-authorized optional libraries and model assets, outside app updates."""
from __future__ import annotations

import copy
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
from urllib.parse import urljoin, urlsplit
import uuid

import httpx

from ..audit_memory import checked_path
from .. import __version__
from ..config import atomic_json, check_endpoint
from .library_packs import MAX_ARCHIVE_BYTES, SHA256, linked, runtime_identity, strict_json
from .resources import resources
from .store import canonical, digest, now


class ProvisionCancelled(Exception):
    pass


PUBLISHED_CATALOGUE = "https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v" + __version__ + "/ML-Catalogue.json"


class MLProvisioner:
    def __init__(self, service, settings_getter, active_audit=lambda: False, *, ownership_factory=None):
        self.service, self.settings_getter, self.active_audit = service, settings_getter, active_audit
        self.root = checked_path(service.store.root / "provisioning", directory=True, must_exist=False)
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.path = checked_path(self.root / "state.json", must_exist=False)
        self.cancel_path = checked_path(self.root / "cancel.json", must_exist=False)
        self.lock, self.cancelled = threading.RLock(), threading.Event()
        self.thread, self.closed = None, False
        self.ownership_factory, self._ownership = ownership_factory, None
        self.state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {"version": 1, "sources": [], "job": None}
        if self.state.get("version") != 1:
            raise ValueError("Unsupported ML provisioning state.")
        # A coordinated desktop may attach while the independent ALIA process
        # is still installing. Only the scheduler owner recovers that job.
        if ownership_factory is None and (self.state.get("job") or {}).get("state") == "running":
            self.state["job"].update(state="interrupted", summary="The previous installation stopped. Retry it explicitly; no success was assumed.")
            self._save()

    @property
    def busy(self):
        return bool(self.thread and self.thread.is_alive())

    def _save(self):
        atomic_json(self.path, self.state)

    def _reload(self):
        if not self.busy and self.path.exists():
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state.get("version") != 1:
                raise ValueError("Unsupported ML provisioning state.")
            self.state = state

    def status(self):
        with self.lock:
            self._reload()
            result = copy.deepcopy(self.state)
        # A status poll must not wait behind a potentially large extraction.
        result["busy"] = self.busy or (result.get("job") or {}).get("state") == "running"
        result["packs"] = [] if result["busy"] else self.service.library_packs.status()["packs"]
        return result

    def recommendations(self):
        config = self.service.config()
        measured = resources(config)
        groups = {}
        for descriptor in self.service.registry.catalogue(config):
            if descriptor["backend"] == "builtin":
                continue
            adapter = self.service.registry.get(descriptor["id"])
            libraries = sorted(getattr(adapter, "requires", ()))
            assets = bool(getattr(adapter, "needs_asset", False))
            identity = digest([libraries, assets])[:16]
            group = groups.setdefault(identity, {"id": identity, "library_names": libraries, "algorithms": [],
                                                 "needs_model_asset": assets, "available": True, "matching_sources": []})
            group["algorithms"].append({k: descriptor[k] for k in ("id", "description", "capabilities", "available", "reason")})
            group["available"] = group["available"] and descriptor["available"]
        platform = runtime_identity()
        with self.lock:
            self._reload()
            sources = copy.deepcopy(self.state["sources"])
        for group in groups.values():
            identities = {a["id"] for a in group["algorithms"]}
            group["matching_sources"] = [{k: s.get(k) for k in ("id", "title", "bytes", "platform")}
                                         for s in sources if s["platform"] == platform["platform"] and identities.intersection(s["algorithms"])]
            group["resource_guidance"] = ("Uses an explicitly selected local model directory. Model size and measured worker memory determine suitability; a GPU is optional and is not assumed to be available."
                                          if group["needs_model_asset"] else
                                          "Runs locally on the CPU within the saved learning time and memory limits. Pack size, native platform and interpreter compatibility are checked before use.")
        return {"groups": list(groups.values()), "hardware": measured, "runtime": platform,
                "network_used": False, "downloads_started": 0, "published_catalogue_url": PUBLISHED_CATALOGUE,
                "summary": "Choose an optional capability if it helps your work. The bundled algorithms remain usable offline. Import a compatible pack or explicitly authorize a configured download."}

    @staticmethod
    def _url(value):
        parsed = urlsplit(value) if isinstance(value, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Use an HTTPS pack URL without embedded credentials or a fragment.")
        return value

    def configure(self, sources, *, internal=False):
        if not isinstance(sources, list) or len(sources) > 200:
            raise ValueError("The optional pack catalogue must be a bounded list.")
        selected, seen = [], set()
        for source in sources:
            if not isinstance(source, dict) or set(source) - {"id", "title", "url", "sha256", "platform", "algorithms", "bytes", "python", "distributions"}:
                raise ValueError("Invalid optional pack catalogue entry.")
            identifier, title = source.get("id"), source.get("title")
            if not isinstance(identifier, str) or not identifier or len(identifier) > 100 or identifier in seen or not isinstance(title, str) or not title or len(title) > 200:
                raise ValueError("Each optional pack needs a unique short identity and title.")
            if not SHA256.fullmatch(str(source.get("sha256", ""))) or source.get("platform") not in {"win-x86", "win-x64", "win-arm64", "linux-x64", "linux-arm64"}:
                raise ValueError("Each optional pack needs its SHA-256 and exact supported platform.")
            algorithms = source.get("algorithms")
            if not isinstance(algorithms, list) or not algorithms or len(algorithms) > 200:
                raise ValueError("Each optional pack must identify its supported algorithms.")
            for identity in algorithms:
                self.service.registry.get(identity)
            if "bytes" in source and (type(source["bytes"]) is not int or not 1 <= source["bytes"] <= MAX_ARCHIVE_BYTES):
                raise ValueError("The declared pack size exceeds the download budget.")
            if "python" in source and source["python"] != runtime_identity()["python"]:
                raise ValueError("The optional pack targets a different private Python version.")
            if "distributions" in source and (not isinstance(source["distributions"], list) or len(canonical(source["distributions"]).encode()) > 65536):
                raise ValueError("The optional pack's distribution list is invalid or too large.")
            self._url(source.get("url"))
            seen.add(identifier)
            selected.append(copy.deepcopy(source))
        ownership = self.ownership_factory() if self.ownership_factory is not None and not internal else nullcontext()
        with ownership, self.lock:
            if self.busy and not internal:
                raise ValueError("Wait for the current optional-library operation.")
            self._reload()
            self.state["sources"] = selected
            self._save()
        return {"configured_sources": len(selected), "summary": "Saved the selected optional library catalogue. Refresh choices to see compatible packs."}

    def _check(self):
        if self.cancelled.is_set() or self.closed:
            raise ProvisionCancelled("Optional library installation was cancelled.")
        if self.cancel_path.exists():
            if self.cancel_path.stat().st_size > 4096:
                raise ProvisionCancelled("The optional operation cancellation record is invalid.")
            request = json.loads(self.cancel_path.read_text(encoding="utf-8"))
            if request.get("job_id") == (self.state.get("job") or {}).get("id"):
                raise ProvisionCancelled("Optional library installation was cancelled.")
        if self.active_audit():
            raise ProvisionCancelled("Optional library installation stopped because an audit became active.")

    def _progress(self, summary, **values):
        with self.lock:
            self.state["job"].update(summary=summary, progress=values, updated_at=now())
            self._save()

    def _asset_digest(self, path):
        content = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                self._check()
                content.update(block)
        return content.hexdigest()

    def _discover(self, url):
        self._url(url)
        with httpx.Client(timeout=httpx.Timeout(30, connect=10), trust_env=False, follow_redirects=False) as client:
            for _ in range(6):
                self._check()
                if self.settings_getter().get("network_mode") != "online":
                    raise ProvisionCancelled("Online permission was withdrawn.")
                check_endpoint(url, self.settings_getter(), ai=False)
                with client.stream("GET", url, headers={"Accept": "application/json"}) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        url = self._url(urljoin(url, response.headers.get("location", "")))
                        continue
                    if response.status_code != 200:
                        raise ValueError("The selected published catalogue is unavailable (HTTP " + str(response.status_code) + "). A local trusted catalogue or pack can still be imported.")
                    content = bytearray()
                    for block in response.iter_bytes(65536):
                        self._check()
                        if self.settings_getter().get("network_mode") != "online":
                            raise ProvisionCancelled("Online permission was withdrawn.")
                        content.extend(block)
                        if len(content) > 2 * 1024**2:
                            raise ValueError("The optional library catalogue exceeds its size limit.")
                    catalogue = strict_json(content.decode("utf-8-sig"))
                    break
            else:
                raise ValueError("The optional catalogue exceeded its redirect limit.")
        if (not isinstance(catalogue, dict) or catalogue.get("schema") != 1
                or catalogue.get("kind") != "get-it-taxed-optional-ml-catalogue"
                or catalogue.get("application_version") != __version__
                or not isinstance(catalogue.get("packs"), list) or len(catalogue["packs"]) > 200):
            raise ValueError("The selected catalogue does not match this application's supported format and version.")
        platform = runtime_identity()
        selected = []
        for pack in catalogue["packs"]:
            if not isinstance(pack, dict):
                raise ValueError("The optional library catalogue contains an invalid entry.")
            if pack.get("platform") != platform["platform"] or pack.get("python") != platform["python"]:
                continue
            selected.append({key: pack[key] for key in ("id", "title", "url", "sha256", "platform", "algorithms", "bytes", "python", "distributions") if key in pack})
        # Validate before replacing the current catalogue. The owner thread is
        # the only active provisioning writer; no pack code executes here.
        configured = self.configure(selected, internal=True)
        return {**configured, "compatible_packs": len(selected), "platform": platform,
                "packages_downloaded": 0, "summary": "Loaded compatible published choices. Select a pack and explicitly authorize its installation." if selected else
                "This catalogue has no verified pack for this private runtime. The bundled algorithms and local import remain available."}

    def _download(self, url, expected, target, *, byte_budget=None):
        if self.settings_getter().get("network_mode") != "online":
            raise ValueError("Enable online mode before an authorized pack download, or import a local pack while offline.")
        self._url(url)
        budget = MAX_ARCHIVE_BYTES if byte_budget is None else byte_budget
        if type(budget) is not int or not 1 <= budget <= MAX_ARCHIVE_BYTES:
            raise ValueError("The authorized download needs a valid byte budget.")
        total, content_digest = 0, hashlib.sha256()
        with httpx.Client(timeout=httpx.Timeout(30, connect=10), trust_env=False, follow_redirects=False) as client:
            for _ in range(6):
                self._check()
                if self.settings_getter().get("network_mode") != "online":
                    raise ProvisionCancelled("Online permission was withdrawn.")
                check_endpoint(url, self.settings_getter(), ai=False)
                with client.stream("GET", url, headers={"Accept": "application/octet-stream"}) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        url = self._url(urljoin(url, response.headers.get("location", "")))
                        continue
                    if response.status_code != 200:
                        raise ValueError("The optional library download returned HTTP " + str(response.status_code) + ".")
                    length = int(response.headers.get("content-length", "0"))
                    if length < 0 or length > budget or shutil.disk_usage(target.parent).free < max(length, 256 * 1024**2):
                        raise ValueError("The pack download exceeds the available storage or archive budget.")
                    last = 0.
                    with target.open("xb") as stream:
                        for block in response.iter_bytes(1024 * 1024):
                            self._check()
                            if self.settings_getter().get("network_mode") != "online":
                                raise ProvisionCancelled("Online permission was withdrawn.")
                            total += len(block)
                            if total > budget:
                                raise ValueError("The optional library download exceeded its byte budget.")
                            stream.write(block)
                            content_digest.update(block)
                            if time.monotonic() - last > .5:
                                self._progress("Downloading the selected optional library pack", bytes=total, total=length or None)
                                last = time.monotonic()
                    if content_digest.hexdigest() != expected:
                        raise ValueError("The downloaded pack does not match the authorized SHA-256; it was not installed.")
                    return
        raise ValueError("The optional library download exceeded its redirect limit.")

    def start(self, action, params, *, byte_budget=None):
        if params.get("consent") is not True:
            raise ValueError("Explicitly authorize this optional library or local model operation.")
        with self.lock:
            if self.closed or self.busy or self.active_audit():
                raise ValueError("Finish the active audit or optional library operation first.")
            self._ownership = self.ownership_factory() if self.ownership_factory is not None else None
            try:
                self._reload()
                if action == "install":
                    source = next((s for s in self.state["sources"] if s["id"] == params.get("source_id")), None)
                    if not source or source["platform"] != runtime_identity()["platform"]:
                        raise ValueError("Choose a configured pack for this exact application platform.")
                    action, params = "download", {"url": source["url"], "sha256": source["sha256"], "consent": True}
                if action == "discover":
                    params["url"] = self._url(params.get("url") or PUBLISHED_CATALOGUE)
                    if self.settings_getter().get("network_mode") != "online":
                        raise ValueError("Online mode is required to find published packs. Offline import remains available.")
                if action == "download":
                    self._url(params.get("url"))
                    if not SHA256.fullmatch(str(params.get("sha256", ""))):
                        raise ValueError("A downloaded executable library pack needs its expected SHA-256.")
                    if self.settings_getter().get("network_mode") != "online":
                        raise ValueError("Online mode is required for a pack download. Offline import remains available.")
                    if byte_budget is not None:
                        if type(byte_budget) is not int or not 1 <= byte_budget <= MAX_ARCHIVE_BYTES:
                            raise ValueError("The authorized download needs a valid byte budget.")
                        params = {**params, "_byte_budget": byte_budget}
                identity = uuid.uuid4().hex
                self.cancelled.clear()
                self.state["job"] = {"id": identity, "state": "running", "action": action, "created_at": now(),
                                     "summary": "Preparing the explicitly selected optional capability", "progress": {}}
                self._save()
                self.thread = threading.Thread(target=self._run, args=(action, copy.deepcopy(params)), daemon=True, name="ml-provisioning")
                self.thread.start()
            except BaseException:
                if self._ownership is not None:
                    self._ownership.close()
                    self._ownership = None
                raise
        return {"job_id": identity, "state": "running"}

    def _run(self, action, params):
        try:
            self._check()
            if action == "discover":
                result = self._discover(params["url"])
            elif action in {"download", "import"}:
                with tempfile.TemporaryDirectory(prefix="pack-", dir=self.root) as directory:
                    path = Path(directory) / "selected-pack.zip" if action == "download" else checked_path(params["path"])
                    if action == "download":
                        self._download(params["url"], params["sha256"], path, byte_budget=params.get("_byte_budget"))
                    self._progress("Checking the selected pack's files, platform and libraries")
                    with self.service.background.maintenance(), self.service.lock:
                        self._check()
                        self.service.executor.close()
                        result = self.service.library_packs.import_pack(path, params.get("sha256") or None, check_cancel=self._check)
            elif action == "asset":
                adapter = self.service.registry.get(params["algorithm_id"])
                if not getattr(adapter, "needs_asset", False):
                    raise ValueError("This algorithm does not use a local neural model directory.")
                provenance = params.get("provenance")
                if provenance is not None:
                    if not isinstance(provenance, dict) or set(provenance) != {"source", "licence"}:
                        raise ValueError("Model provenance requires a declared source and licence.")
                    source, licence = provenance["source"], provenance["licence"]
                    if (not isinstance(source, str) or len(source) > 2048 or any(ord(c) < 32 for c in source)
                            or not isinstance(licence, str) or not licence.strip() or len(licence) > 512
                            or any(ord(c) < 32 for c in licence)):
                        raise ValueError("Use a bounded public model source and licence description.")
                    self._url(source)
                    if urlsplit(source).query:
                        raise ValueError("Use the public model source URL without private query parameters.")
                    provenance = {"source": source, "licence": licence, "authority": "user_declared"}
                root = checked_path(params["path"], directory=True)
                files, total = {}, 0
                for path in root.rglob("*"):
                    self._check()
                    if linked(path):
                        raise ValueError("Local model assets must not contain filesystem links.")
                    if path.is_file():
                        total += path.stat().st_size
                        if len(files) >= 10000 or total > 64 * 1024**3:
                            raise ValueError("The selected model exceeds the explicit local asset inspection budget.")
                        files[path.relative_to(root).as_posix()] = self._asset_digest(path)
                if not files or not any(name.endswith(".safetensors") for name in files):
                    raise ValueError("Select a complete model directory with safe tensor weights.")
                aggregate = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
                if params.get("sha256") and params["sha256"].lower() != aggregate:
                    raise ValueError("The model directory does not match its expected content fingerprint.")
                self._check()
                with self.service.background.maintenance(), self.service.lock:
                    self._check()
                    self.service.executor.close()
                    config = self.service.config()
                    assets = copy.deepcopy(config["local_assets"])
                    assets[adapter.spec.id] = {"path": str(root), "sha256": aggregate, "files": files}
                    if provenance is not None:
                        assets[adapter.spec.id]["provenance"] = provenance
                    from .algorithms.optional import local_asset
                    local_asset({"local_asset": assets[adapter.spec.id]}, check_cancel=self._check)
                    self.service.store.configure({"local_assets": assets})
                result = {"algorithm_id": adapter.spec.id, "sha256": aggregate, "files": len(files), "bytes": total,
                          "availability": adapter.availability(self.service.registry.parameters(adapter.spec.id, self.service.config()))}
            elif action == "remove":
                identity = str(params.get("pack_id", ""))
                if not SHA256.fullmatch(identity):
                    raise ValueError("Choose an installed optional library pack.")
                with self.service.background.maintenance(), self.service.lock, self.service.library_packs._lock:
                    self.service.executor.close()
                    path = checked_path(self.service.library_packs.root / identity, directory=True)
                    self._check()
                    shutil.rmtree(path)
                    self.service.library_packs._cache.pop(identity, None)
                result = {"removed": identity, "models_retained": True}
            else:
                raise ValueError("Unknown optional library operation.")
            state, summary = "completed", "The selected optional capability operation completed and its result is available below."
        except ProvisionCancelled as exc:
            state, summary, result = "cancelled", str(exc), None
        except Exception as exc:
            state, summary, result = "failed", "The optional capability operation failed: " + type(exc).__name__ + ". " + str(exc)[:500], None
        try:
            with self.lock:
                self.state["job"].update(state=state, summary=summary, result=result, finished_at=now())
                self._save()
        finally:
            if self._ownership is not None:
                self._ownership.close()
                self._ownership = None

    def cancel(self):
        self.cancelled.set()
        with self.lock:
            self._reload()
            job = self.state.get("job") or {}
            if job.get("state") == "running":
                atomic_json(self.cancel_path, {"version": 1, "job_id": job["id"]})
        return {"status": "cancellation_requested", "summary": "The optional operation will stop at its next bounded file or network step."}

    def close(self):
        self.closed = True
        self.cancelled.set()
        if self.thread:
            self.thread.join(timeout=3)

    def dispatch(self, method, params):
        action = method.removeprefix("intelligence.provisioning.")
        allowed = {"status": set(), "recommendations": set(), "cancel": set(), "configure": {"sources"},
                   "discover": {"url", "consent"},
                   "install": {"source_id", "consent"}, "download": {"url", "sha256", "consent"},
                   "import": {"path", "sha256", "consent"}, "asset": {"algorithm_id", "path", "sha256", "consent", "provenance"},
                   "remove": {"pack_id", "consent"}}
        if action not in allowed or not isinstance(params, dict) or set(params) - allowed[action]:
            raise ValueError("Unknown optional library request.")
        if action == "status":
            return self.status()
        if action == "recommendations":
            return self.recommendations()
        if action == "cancel":
            return self.cancel()
        if action == "configure":
            return self.configure(params.get("sources"))
        return self.start(action, params)
