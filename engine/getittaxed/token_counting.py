"""Provider-owned input counts and explicit context facts, without model heuristics.

Only documented counting routes are used. An unavailable route or limit stays
unknown. Counting transmits the same private input as inference and therefore
uses the same network consent and durable request budget.
"""
from __future__ import annotations

import copy
from urllib.parse import quote

from .config import check_endpoint
from .model_catalog import _facts, validate_discovery
from .prompt_encoding import prompt_json
from .providers import ProviderError, ProviderUnavailable
from .provider_contract import native_openai


class TokenCountUnavailable(ProviderUnavailable):
    pass


def _positive(value):
    return type(value) is int and value > 0


class InputTokenCounter:
    def __init__(self, gateway, profile):
        self.gateway, self.profile = gateway, copy.deepcopy(profile)
        if gateway.credentials and "api_key" not in self.profile:
            self.profile["api_key"] = gateway.credentials.get(profile.get("id", ""))
        self.protocol = profile["protocol"]
        self.base = profile["base_url"].rstrip("/")
        self.evidence = []
        limits = {key: value for key, value in profile.get("capabilities", {}).items()
                  if key in {"max_context_tokens", "max_input_tokens"} and _positive(value)}
        for key, value in limits.items():
            self.evidence.append({"field": key, "value": value, "source": "saved_profile"})
        metadata = self._metadata()
        for key, value in metadata.items():
            if key in limits:
                limits[key] = min(limits[key], value)
            else:
                limits[key] = value
        output = int(profile.get("max_output_tokens", 8192))
        capacities = []
        if "max_context_tokens" in limits:
            capacities.append(limits["max_context_tokens"] - output)
        if "max_input_tokens" in limits:
            capacities.append(limits["max_input_tokens"])
        self.input_capacity = min(capacities) if capacities else None

    def _metadata(self):
        # Discovery never sends source data. Failure does not fabricate a limit.
        mapping = validate_discovery(self.profile.get("discovery"))
        try:
            if mapping.get("metadata_path"):
                path = mapping["metadata_path"].replace("{model}", quote(self.profile["model"], safe=""))
                data = self.gateway._http("GET", self.base + path, self.profile, ai=False)
            elif self.protocol in {"openai_chat", "openai_responses"}:
                catalogue = self.gateway._http("GET", self.base + "/models", self.profile, ai=False)
                rows = catalogue.get("data", []) if isinstance(catalogue, dict) else []
                matches = [row for row in rows if isinstance(row, dict) and
                           (row.get("id") == self.profile["model"] or
                            isinstance(row.get("aliases"), list) and self.profile["model"] in row["aliases"])]
                if len(matches) != 1:
                    return {}
                data = matches[0]
            elif self.protocol in {"gemini", "anthropic"}:
                model = self.profile["model"].removeprefix("models/") if self.protocol == "gemini" else self.profile["model"]
                data = self.gateway._http("GET", self.base + "/models/" + quote(model, safe=""), self.profile, ai=False)
            else:
                return {}
        except ProviderUnavailable:
            return {}
        known, facts = _facts(data, self.protocol, mapping.get("capability_fields"))
        limits = {key: value for key, value in known.items() if key in {"max_context_tokens", "max_input_tokens"}}
        for key, value in limits.items():
            self.evidence.append({"field": key, "value": value, "source": "live_provider_metadata", "path": facts[key].get("field")})
        # llama.cpp's model inventory exposes the active per-slot context, not
        # just the GGUF's larger training context. Bind it to the matched alias.
        if isinstance(data, dict) and data.get("owned_by") == "llamacpp":
            active = data.get("meta", {}).get("n_ctx") if isinstance(data.get("meta"), dict) else None
            if _positive(active):
                limits["max_context_tokens"] = min(limits.get("max_context_tokens", active), active)
                self.evidence.append({"field": "max_context_tokens", "value": active,
                                      "source": "live_provider_metadata", "path": "meta.n_ctx"})
        return limits

    def count(self, request):
        if (request["profile"].get("id"), request["profile"].get("model"), request["profile"].get("base_url"), request["protocol"]) != (
                self.profile.get("id"), self.profile.get("model"), self.profile.get("base_url"), self.protocol):
            raise ProviderError("Token counting must use the same selected model and endpoint as the request.")
        body = copy.deepcopy(request["body"])
        if self.protocol == "openai_chat":
            if native_openai(self.protocol, self.base):
                # The native Responses counter and llama.cpp extension are
                # different protocols. Never route evidence to an invented path.
                raise TokenCountUnavailable("Use a Responses profile for native OpenAI input counts.")
            # llama.cpp's documented extension takes the full Chat request and
            # applies exactly its own chat template, grammar and special tokens.
            url, field = self.base + "/chat/completions/input_tokens", "input_tokens"
        elif self.protocol == "openai_responses":
            url, field = self.base + "/responses/input_tokens", "input_tokens"
            body = {key: value for key, value in body.items() if key not in {"max_output_tokens", "store", "temperature"}}
        elif self.protocol == "anthropic":
            url, field = self.base + "/messages/count_tokens", "input_tokens"
            body = {key: value for key, value in body.items() if key not in {"max_tokens", "temperature"}}
        elif self.protocol == "gemini":
            model = "models/" + self.profile["model"].removeprefix("models/")
            url, field = self.base + "/models/" + quote(model.removeprefix("models/"), safe="") + ":countTokens", "totalTokens"
            body = {"generateContentRequest": {**body, "model": model}}
        else:
            raise TokenCountUnavailable("This provider has no supported input-token counting API. The saved evidence-page setting is retained.")
        # Do this before reserving; a denied data transfer never happens.
        check_endpoint(url, self.gateway.settings, ai=True)
        self.gateway.budget.reserve(prompt_json(body), 512 if self.gateway.settings.get("max_run_cost_usd") else 0)
        if self.gateway.on_request:
            self.gateway.on_request(self.gateway.budget.snapshot())
        try:
            result = self.gateway._http("POST", url, self.profile, body, ai=True)
        except ProviderUnavailable as error:
            raise TokenCountUnavailable("The selected endpoint did not provide an input-token count; no context fit is claimed.") from error
        value = result.get(field) if isinstance(result, dict) else None
        if not _positive(value):
            raise TokenCountUnavailable("The selected endpoint returned an invalid input-token count; no context fit is claimed.")
        return {"input_tokens": value, "source": "provider_count_api",
                "precision": "provider_estimate" if self.protocol == "anthropic" else "provider_count"}
