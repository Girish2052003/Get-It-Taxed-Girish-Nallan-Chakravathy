"""Capability-aware AI adapters. The model may propose data, never executable code."""
from __future__ import annotations

import copy
import json
import math
import re
import threading
from urllib.parse import quote

import httpx

from .config import ConfigurationError, check_endpoint, effective_token_limit, cost_budget_receipt
from .json_adapter import extract_response, render_request, validate_adapter
from .provider_contract import closed_contract, native_openai
from .prompt_encoding import prompt_json, prompt_schema


class ProviderError(RuntimeError):
    pass


class ProviderUnavailable(ProviderError):
    """No usable proposal arrived; checkpoint and wait instead of semantic repair."""


class TransportInterrupted(ProviderUnavailable):
    """Redacted transport failure. Planning decides which kinds can be retried."""

    category = "model_interrupted"

    def __init__(self, kind, message):
        self.details = {"interruption": kind}
        super().__init__(message)


class ProviderBudgetExhausted(ProviderUnavailable):
    """A resource reservation was denied before this request was sent."""

    category = "model_budget_exhausted"

    def __init__(self, message, *, details=None):
        self.details = {**(details or {}), "request_sent": False}
        super().__init__(message)


# Both public exception names identify the same pre-send reservation refusal.
ModelBudgetExhausted = ProviderBudgetExhausted


class ModelResponseIncomplete(ProviderUnavailable):
    """Explicit endpoint completion metadata contradicts a finished answer."""

    category = "model_response_incomplete"

    def __init__(self, details, message=None):
        self.details = copy.deepcopy(details)
        super().__init__(message or (
            "The endpoint did not return a completed model answer "
            f"({details['protocol']}: status={details['response_status']}, "
            f"stop={details['stop_reason']}). No proposed financial values were accepted. "
            "Review the endpoint or selected model before resuming; completed requests remain charged."
        ))


class ModelOutputCapacityExceeded(ModelResponseIncomplete):
    """The endpoint explicitly stopped before completing the charged answer."""

    category = "model_output_capacity"

    def __init__(self, details):
        super().__init__(details,
            "The model reported an incomplete answer at its output or context capacity "
            f"({details['protocol']}: {details['stop_reason']}). The configured output limit "
            f"remains {details['max_output_tokens']} tokens. Review the model's output/context "
            "settings or choose another model before resuming. Completed requests remain charged."
        )


def _response_metadata(protocol, response, role, output_limit):
    """Retain only protocol enums and numeric usage, never model or prompt text.

    Token counts alone do not prove truncation. Custom JSON mappings have no
    native stop-field contract, so an arbitrary field named finish_reason must
    not acquire OpenAI semantics merely because it appears in their payload.
    """
    def field(*path):
        try:
            return extract_response(response, path)
        except (KeyError, IndexError, TypeError):
            return None

    def known(value, choices):
        if value is None:
            return "not_reported"
        return value if isinstance(value, str) and value in choices else "other"

    status = "not_reported"
    reason = "not_reported"
    completion = "not_reported"
    limited = False
    usage_paths = {}
    if protocol == "openai_chat":
        reason = known(field("choices", 0, "finish_reason"),
                       {"stop", "length", "tool_calls", "content_filter", "function_call"})
        limited = reason == "length"
        completion = "complete" if reason == "stop" else "not_reported" if reason == "not_reported" else "incomplete"
        usage_paths = {"input_tokens": ("usage", "prompt_tokens"), "output_tokens": ("usage", "completion_tokens"),
                       "total_tokens": ("usage", "total_tokens"),
                       "reasoning_tokens": ("usage", "completion_tokens_details", "reasoning_tokens")}
    elif protocol == "openai_responses":
        status = known(field("status"), {"completed", "failed", "in_progress", "cancelled", "queued", "incomplete"})
        reason = known(field("incomplete_details", "reason"), {"max_output_tokens", "content_filter"})
        limited = status == "incomplete" and reason == "max_output_tokens"
        if status == "completed" and reason == "not_reported":
            completion = "complete"
        elif status != "not_reported" or reason != "not_reported":
            completion = "incomplete"
        usage_paths = {"input_tokens": ("usage", "input_tokens"), "output_tokens": ("usage", "output_tokens"),
                       "total_tokens": ("usage", "total_tokens"),
                       "reasoning_tokens": ("usage", "output_tokens_details", "reasoning_tokens")}
    elif protocol == "anthropic":
        reason = known(field("stop_reason"), {"end_turn", "max_tokens", "stop_sequence", "tool_use",
                       "pause_turn", "refusal", "model_context_window_exceeded"})
        limited = reason in {"max_tokens", "model_context_window_exceeded"}
        completion = "complete" if reason in {"end_turn", "stop_sequence"} else "not_reported" if reason == "not_reported" else "incomplete"
        usage_paths = {"input_tokens": ("usage", "input_tokens"), "output_tokens": ("usage", "output_tokens")}
    elif protocol == "gemini":
        reason = known(field("candidates", 0, "finishReason"), {"STOP", "MAX_TOKENS", "CONTINUATION", "SAFETY",
                       "RECITATION", "LANGUAGE", "OTHER", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
                       "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS"})
        limited = reason in {"MAX_TOKENS", "CONTINUATION"}
        completion = "complete" if reason == "STOP" else "not_reported" if reason == "not_reported" else "incomplete"
        usage_paths = {"input_tokens": ("usageMetadata", "promptTokenCount"),
                       "output_tokens": ("usageMetadata", "candidatesTokenCount"),
                       "total_tokens": ("usageMetadata", "totalTokenCount"),
                       "reasoning_tokens": ("usageMetadata", "thoughtsTokenCount")}
    elif protocol == "ollama":
        reason = known(field("done_reason"), {"stop", "length", "load", "unload"})
        limited = reason == "length"
        done = field("done")
        if done is not None:
            status = "completed" if done is True else "in_progress" if done is False else "other"
        if status in {"in_progress", "other"} or reason not in {"stop", "not_reported"}:
            completion = "incomplete"
        elif status == "completed" or reason == "stop":
            completion = "complete"
        usage_paths = {"input_tokens": ("prompt_eval_count",), "output_tokens": ("eval_count",)}
    if protocol in ("openai_chat", "openai_responses"):
        path = "prompt_tokens_details" if protocol == "openai_chat" else "input_tokens_details"
        cached = field("usage", path, "cached_tokens")
        total = field(*usage_paths["input_tokens"])
        if type(cached) is int and type(total) is int and 0 <= cached <= total < (1 << 63):
            usage_paths["cached_input_tokens"] = ("usage", path, "cached_tokens")
    usage = {name: value for name, path in usage_paths.items()
             if type(value := field(*path)) is int and 0 <= value < (1 << 63)}
    return {"protocol": protocol, "role": role if role in {"planner", "verifier", "repair"} else "other",
            "max_output_tokens": output_limit, "stop_reason": reason, "response_status": status,
            "completion_state": completion, "capacity_limited": limited, "usage": usage}


class Budget:
    def __init__(self, max_calls=100, max_tokens=1000000, *, calls=0, tokens=0, settings=None):
        self.cost_settings = {key: (settings or {})[key] for key in
                              ("max_run_cost_usd", "max_usd_per_million_tokens", "max_tokens_per_run")
                              if key in (settings or {})}
        if self.cost_settings:
            max_tokens = min(max_tokens, effective_token_limit(self.cost_settings))
        self.max_calls, self.max_tokens = max_calls, max_tokens
        self.calls, self.tokens = calls, tokens
        self.lock = threading.Lock()

    def reserve(self, prompt: str, output_tokens: int) -> int:
        # UTF-8 bytes are deliberately conservative for prompt token estimation.
        if not isinstance(prompt, str) or type(output_tokens) is not int or output_tokens < 0:
            raise ProviderError("Invalid request reservation.")
        estimate = len(prompt.encode("utf-8")) + output_tokens
        with self.lock:
            if self.calls + 1 > self.max_calls or self.tokens + estimate > self.max_tokens:
                raise ProviderBudgetExhausted("This run's model request or token budget is exhausted. No request was sent.",
                    details={"budget_scope": "run", "max_calls": self.max_calls, "used_calls": self.calls,
                             "max_reserved_tokens": self.max_tokens, "reserved_tokens": self.tokens,
                             "requested_reserved_tokens": estimate})
            self.calls += 1
            self.tokens += estimate
        return estimate

    def snapshot(self):
        with self.lock:
            return {"calls": self.calls, "reserved_tokens": self.tokens,
                    "token_accounting": "conservative UTF-8 bytes plus maximum output tokens",
                    **cost_budget_receipt(self.cost_settings, self.tokens)}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key in model output")
        result[key] = value
    return result


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite number in model output")
    return number


def _native_answer(protocol, response, metadata):
    """Validate all parts before parsing any text as an audit proposal."""
    def reject():
        raise ProviderError("The model response did not contain a complete text answer.")

    def unfinished():
        metadata["completion_state"] = "incomplete"
        raise ModelResponseIncomplete(metadata)

    def objects(parts, *, single=False):
        if (not isinstance(parts, list) or not parts or (single and len(parts) != 1)
                or not all(isinstance(item, dict) for item in parts)):
            reject()
        return parts

    def check_message(message):
        if not isinstance(message, dict):
            reject()
        if (message.get("refusal") or message.get("tool_calls") or message.get("function_call")
                or message.get("status", "completed") != "completed"):
            unfinished()

    if not isinstance(response, dict):
        reject()
    if response.get("error"):
        unfinished()
    if protocol in ("openai_chat", "ollama"):
        envelope = objects(response.get("choices"), single=True)[0] if protocol == "openai_chat" else response
        message = envelope.get("message")
        check_message(message)
        if not isinstance(message.get("content"), str):
            reject()
        return message["content"]

    text = []
    if protocol == "openai_responses":
        for item in objects(response.get("output")):
            check_message(item)
            kind = item.get("type", "message")
            if kind == "reasoning" and not item.get("content"):
                continue
            if kind != "message":
                unfinished()
            for block in objects(item.get("content")):
                if block.get("type") == "refusal":
                    unfinished()
                if block.get("type") != "output_text":
                    reject()
                text.append(block.get("text"))
    elif protocol == "anthropic":
        for block in objects(response.get("content")):
            kind = block.get("type")
            if kind in ("tool_use", "server_tool_use", "refusal"):
                unfinished()
            if kind == "thinking" and isinstance(block.get("thinking"), str):
                continue
            if kind == "redacted_thinking" and isinstance(block.get("data"), str):
                continue
            if kind != "text":
                reject()
            text.append(block.get("text"))
    elif protocol == "gemini":
        content = objects(response.get("candidates"), single=True)[0].get("content")
        if not isinstance(content, dict):
            reject()
        for block in objects(content.get("parts")):
            if any(k in block for k in ("functionCall", "functionResponse", "executableCode", "codeExecutionResult")):
                unfinished()
            if (not isinstance(block.get("text"), str) or type(block.get("thought", False)) is not bool
                    or "inlineData" in block or "fileData" in block):
                reject()
            if not block.get("thought"):
                text.append(block["text"])
    if not text or not all(isinstance(value, str) for value in text):
        reject()
    return "".join(text)


def parse_json(text: str):
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[text.find("\n") + 1:-3].strip()
    try:
        return json.loads(text, object_pairs_hook=_unique_pairs, parse_float=_finite_float,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (ValueError, RecursionError) as exc:
        raise ProviderError("The model returned invalid JSON; no proposed values were accepted.") from exc


def _validate_shape(value, schema, path="response"):
    """Strict subset of JSON Schema used by all our audit contracts."""
    if not schema:
        return
    for operator in ("anyOf", "oneOf", "allOf"):
        if operator not in schema:
            continue
        matched = 0
        failures = []
        for alternative in schema[operator]:
            try:
                _validate_shape(value, alternative, path)
                matched += 1
            except ProviderError as exc:
                failures.append(str(exc))
        if ((operator == "anyOf" and not matched) or
            (operator == "oneOf" and matched != 1) or
            (operator == "allOf" and matched != len(schema[operator]))):
            detail = " ".join(dict.fromkeys(failures))[:1500]
            raise ProviderError(f"{path} does not match the permitted response alternatives." + (" " + detail if detail else ""))
    type_name = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "integer": int,
             "number": (int, float), "boolean": bool, "null": type(None)}
    if isinstance(type_name, list):
        if not any(isinstance(value, types[t]) and not (isinstance(value, bool) and t in ("number", "integer"))
                   for t in type_name):
            raise ProviderError(f"{path} has an invalid type.")
    elif type_name in types and (not isinstance(value, types[type_name]) or
                                type_name in {"number", "integer"} and isinstance(value, bool)):
        raise ProviderError(f"{path} has an invalid type.")
    if "enum" in schema and not any(value == option and isinstance(value, bool) == isinstance(option, bool)
                                    for option in schema["enum"]):
        raise ProviderError(f"{path} is not an allowed value.")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ProviderError(f"{path} must be at least {schema['minimum']}.")
        if "maximum" in schema and value > schema["maximum"]:
            raise ProviderError(f"{path} must be at most {schema['maximum']}.")
    if isinstance(value, str) and "maxLength" in schema and len(value) > schema["maxLength"]:
        raise ProviderError(f"{path} exceeds its maximum string length.")
    if isinstance(value, str) and "minLength" in schema and len(value) < schema["minLength"]:
        raise ProviderError(f"{path} must contain at least {schema['minLength']} character(s).")
    if isinstance(value, str) and "pattern" in schema and re.search(schema["pattern"], value) is None:
        detail = schema.get("description", "The value does not match the required string pattern.")
        raise ProviderError(f"{path}: {detail}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise ProviderError(f"{path}.{key} is missing.")
        properties = schema.get("properties", {})
        for key, item in value.items():
            if key not in properties and schema.get("additionalProperties") is False:
                raise ProviderError(f"{path}.{key} is not allowed.")
            if key in properties:
                _validate_shape(item, properties[key], f"{path}.{key}")
            elif isinstance(schema.get("additionalProperties"), dict):
                _validate_shape(item, schema["additionalProperties"], f"{path}.{key}")
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ProviderError(f"{path} exceeds its maximum item count.")
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ProviderError(f"{path} must contain at least {schema['minItems']} item(s).")
        for index, item in enumerate(value):
            _validate_shape(item, schema.get("items", {}), f"{path}[{index}]")


def _portable_schema(schema):
    """Distribute shared constraints into our required-only response alternatives.

    Some grammar-constrained endpoints process anyOf before its sibling fields.
    A branch consisting only of `required` then becomes unconstrained JSON. The
    audit/read contract has a precise equivalent with all shared constraints in
    each alternative; neither the accepted values nor local validation change.
    Other, potentially interacting JSON Schema constructs are left untouched.
    """
    if isinstance(schema, list):
        return [_portable_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return copy.deepcopy(schema)
    result = {key: _portable_schema(value) for key, value in schema.items()}
    for operator in ("anyOf", "oneOf"):
        alternatives = result.get(operator)
        if (result.get("type") != "object" or not isinstance(alternatives, list) or not alternatives
            or any(not isinstance(branch, dict) or set(branch) != {"required"} for branch in alternatives)
            or any(other in result for other in ("allOf", "not", "$ref", "if", "then", "else"))):
            continue
        common = {key: value for key, value in result.items() if key != operator}
        expanded = []
        for branch in alternatives:
            variant = copy.deepcopy(common)
            variant["required"] = list(dict.fromkeys(common.get("required", []) + branch["required"]))
            expanded.append(variant)
        return {operator: expanded}
    return result


class ProviderGateway:
    def __init__(self, settings: dict, credentials=None, *, budget=None, transport=None, on_request=None):
        self.settings = settings
        self.credentials = credentials
        self.budget = budget or Budget(settings.get("max_tool_calls", 100), effective_token_limit(settings),
                                   settings=settings)
        self.transport = transport
        self.on_request = on_request

    def role_profile(self, role: str):
        from .modes import require_agents
        require_agents(self.settings)
        identity = self.settings.get("roles", {}).get(role)
        for profile in self.settings.get("profiles", []):
            if profile["id"] == identity:
                result = copy.deepcopy(profile)
                if self.credentials:
                    result["api_key"] = self.credentials.get(identity)
                return result
        raise ProviderUnavailable(f"Configure a model for the {role} role in Settings.")

    def _http(self, method, url, profile, body=None, *, ai=True):
        from .modes import require_agents
        require_agents(self.settings)
        check_endpoint(url, self.settings, ai=ai)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        secret = profile.get("api_key", "")
        if secret:
            if profile["protocol"] == "json_http":
                adapter = validate_adapter(profile.get("adapter"))
                headers[adapter.get("api_key_header", "Authorization")] = adapter.get("api_key_prefix", "Bearer ") + secret
            elif profile["protocol"] == "anthropic":
                headers["x-api-key"] = secret
            elif profile["protocol"] == "gemini":
                headers["x-goog-api-key"] = secret
            else:
                headers["Authorization"] = "Bearer " + secret
        if profile["protocol"] == "anthropic":
            headers["anthropic-version"] = "2023-06-01"
        try:
            with httpx.Client(timeout=float(profile.get("timeout_seconds", 120)),
                              follow_redirects=False, trust_env=False, transport=self.transport) as client:
                with client.stream(method, url, json=body, headers=headers) as response:
                    if response.status_code >= 300:
                        code = response.status_code
                        # Explicit service unavailability is a pause point. The
                        # user can change providers before another paid call.
                        if code in {408, 502, 504} and "retry-after" not in response.headers:
                            raise TransportInterrupted("server", f"The AI service was interrupted (HTTP {code}). Try again later or choose another model.")
                        advice = ("Check the saved key and its model permissions in Connect AI." if code in {401, 403}
                                  else "Wait for the service to become available and check your account limits before you resume."
                                  if code in {429, 500, 503} or "retry-after" in response.headers
                                  else "Check the model and supported settings in Connect AI.")
                        raise ProviderUnavailable(f"Model endpoint returned HTTP {code}. {advice}")
                    if response.headers.get("content-type", "").partition(";")[0].strip().lower() == "text/event-stream":
                        raise ProviderUnavailable("The model endpoint returned events instead of one complete JSON response.")
                    parts, total = [], 0
                    for part in response.iter_bytes():
                        total += len(part)
                        if total > 32 * 1024 * 1024:
                            raise ProviderUnavailable("Model response exceeded the configured safety limit.")
                        parts.append(part)
                    if not total:
                        raise TransportInterrupted("empty", "The AI service sent an empty reply. Check its availability before resuming.")
                    try:
                        return json.loads(b"".join(parts), object_pairs_hook=_unique_pairs, parse_float=_finite_float,
                                          parse_constant=_finite_float)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        raise TransportInterrupted("unreadable", "The AI service sent an unreadable reply. Test the connection and response format before resuming.") from None
        except ProviderError:
            raise
        except (httpx.ConnectTimeout, httpx.PoolTimeout):
            # A connection was never established. Splitting the workbook or
            # replaying the same request cannot fix a connection deadline.
            raise TransportInterrupted("connection", "The connection to the AI service timed out. "
                                       "Check the connection and address in Connect AI before resuming.") from None
        except (httpx.WriteTimeout, httpx.WriteError):
            # We cannot know how much of the upload reached the service.
            raise TransportInterrupted("upload", "The request upload to the AI service was interrupted. "
                                       "Check the connection before resuming. The request may be billed.") from None
        except httpx.TimeoutException:
            raise TransportInterrupted("timeout", f"The AI did not reply in time (limit {float(profile.get('timeout_seconds', 120)):g} seconds). "
                                       "Increase the request timeout in Connect AI or choose a faster model.") from None
        except (httpx.ReadError, httpx.RemoteProtocolError):
            raise TransportInterrupted("disconnected", "The AI connection closed before the reply arrived. Check your connection before resuming.") from None
        except (httpx.HTTPError, OSError):
            raise ProviderUnavailable("Could not reach the AI service. Check the connection and address in Connect AI.") from None
        except (ValueError, RecursionError):
            # Never include the response, URL, credentials or low-level exception.
            raise ProviderUnavailable("The AI reply failed the data checks. No result was accepted. Test the selected model in Connect AI.") from None

    def _reasoning(self, profile, body):
        effort = profile.get("reasoning_effort")
        budget = profile.get("thinking_budget")
        supported = profile.get("capabilities", {}).get("reasoning_efforts", [])
        if effort and effort not in supported:
            raise ProviderError("The chosen reasoning level is not declared as supported by this model profile.")
        protocol = profile["protocol"]
        if protocol == "openai_chat":
            if effort:
                body["reasoning_effort"] = effort
        elif protocol == "openai_responses":
            if effort:
                body["reasoning"] = {"effort": effort}
        elif protocol == "anthropic":
            if budget is not None:
                if not 1024 <= int(budget) < int(profile.get("max_output_tokens", 8192)):
                    raise ProviderError("Thinking budget must be at least 1024 and below the output limit.")
                body["thinking"] = {"type": "enabled", "budget_tokens": int(budget)}
            if effort:
                body["output_config"] = {"effort": effort}
        elif protocol == "gemini":
            if effort and budget is not None:
                raise ProviderError("Choose a thinking level or a thinking budget, not both.")
            if effort or budget is not None:
                body["generationConfig"]["thinkingConfig"] = ({"thinkingLevel": effort} if effort else {"thinkingBudget": int(budget)})
        elif protocol == "ollama":
            if effort:
                body["think"] = {"true": True, "false": False}.get(effort, effort)

    def prepare_json_request(self, role, system, user, schema, *, name="audit_contract", profile=None):
        from .modes import require_agents
        require_agents(self.settings)
        """One request representation for generation and endpoint token counting.

        This method does no I/O and spends no budget. The returned profile may
        contain a credential; callers must never persist the prepared request.
        """
        profile = copy.deepcopy(profile or self.role_profile(role))
        base, protocol = profile["base_url"].rstrip("/"), profile["protocol"]
        if self.credentials and "api_key" not in profile:
            profile["api_key"] = self.credentials.get(profile.get("id", ""))
        wire_schema = _portable_schema(schema)
        strict = profile.get("capabilities", {}).get("structured_output", False)
        direct = native_openai(protocol, base)
        constrained = strict is True and direct and closed_contract(wire_schema)
        if constrained:
            # The decoder already receives every field, enum and description.
            # Keep all instructions and evidence while sending that schema once.
            system += "\nReturn only JSON matching the provided response schema."
        else:
            system += "\nReturn only a JSON value conforming to this schema:\n" + prompt_json(prompt_schema(wire_schema))
        if not isinstance(user, str):
            user = prompt_json(user)
        limit = int(profile.get("max_output_tokens", 8192))
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if protocol == "json_http":
            adapter = validate_adapter(profile.get("adapter"))
            url = base + adapter["path"]
            body = render_request(adapter, {"system": system, "user": user, "model": profile["model"],
                "max_output_tokens": limit, "schema": wire_schema, "reasoning_effort": profile.get("reasoning_effort"),
                "thinking_budget": profile.get("thinking_budget"), "temperature": profile.get("temperature")})
        elif protocol == "openai_chat":
            url = base + "/chat/completions"
            limit_field = profile.get("token_limit_parameter", "max_completion_tokens")
            if limit_field not in {"max_completion_tokens", "max_tokens"}:
                raise ProviderError("Choose a supported Chat Completions output limit field.")
            body = {"model": profile["model"], "messages": messages, limit_field: limit, "stream": False}
            if strict:
                body["response_format"] = {"type": "json_schema", "json_schema": {"name": name, "strict": constrained, "schema": wire_schema}}
        elif protocol == "openai_responses":
            url = base + "/responses"
            body = {"model": profile["model"], "instructions": system, "input": user, "max_output_tokens": limit, "store": False}
            if strict:
                body["text"] = {"format": {"type": "json_schema", "name": name, "strict": constrained, "schema": wire_schema}}
        elif protocol == "anthropic":
            url = base + "/messages"
            body = {"model": profile["model"], "system": system, "messages": messages[1:], "max_tokens": limit}
        elif protocol == "gemini":
            url = base + "/models/" + quote(profile["model"].removeprefix("models/"), safe="") + ":generateContent"
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"maxOutputTokens": limit, "responseMimeType": "application/json"}}
            if strict:
                body["generationConfig"]["responseJsonSchema"] = wire_schema
        elif protocol == "ollama":
            url = base + "/api/chat"
            body = {"model": profile["model"], "messages": messages, "format": wire_schema, "stream": False,
                    "options": {"num_predict": limit}}
        else:
            raise ProviderError("This provider protocol needs a new application adapter.")
        temperature = profile.get("temperature")
        if temperature is not None and protocol != "json_http":
            if protocol == "gemini":
                body["generationConfig"]["temperature"] = temperature
            elif protocol == "ollama":
                body["options"]["temperature"] = temperature
            else:
                body["temperature"] = temperature
        self._reasoning(profile, body)
        protected = {"messages", "input", "instructions", "system", "systemInstruction", "contents", "model", "tools", "tool_choice", "stream", "store", "max_tokens", "max_completion_tokens", "max_output_tokens", "response_format", "format", "text"}
        if direct:
            body["store"] = False
        if protocol == "json_http":
            protected.update(body)
        for key, value in profile.get("extra_body", {}).items():
            if direct and key == "n" and (type(value) is not int or value != 1):
                raise ProviderError("One audit request requires exactly one model answer.")
            if key in protected:
                raise ProviderError(f"Advanced settings cannot override {key}.")
            if key in {"generationConfig", "options"} and isinstance(value, dict) and any(k in value for k in ("maxOutputTokens", "num_predict", "responseJsonSchema", "responseMimeType")):
                raise ProviderError("Advanced settings cannot override output budgets or response contracts.")
            if key in body and isinstance(body[key], dict) and isinstance(value, dict):
                body[key].update(value)
            else:
                body[key] = value
        return {"url": url, "body": body, "profile": profile, "protocol": protocol,
                "system": system, "user": user, "output_tokens": limit,
                "response_path": adapter["response_path"] if protocol == "json_http" else None}

    def request_json(self, role, system, user, schema, *, name="audit_contract", profile=None):
        request = self.prepare_json_request(role, system, user, schema, name=name, profile=profile)
        profile, protocol = request["profile"], request["protocol"]
        url, body = request["url"], request["body"]
        system, user, limit = request["system"], request["user"], request["output_tokens"]
        check_endpoint(url, self.settings)
        # Account for the schema, framing and advanced body options even
        # when the response schema is transmitted only to the decoder.
        prompt = prompt_json(body) if native_openai(protocol, profile["base_url"]) else system + user
        framing = 0
        if self.settings.get("max_run_cost_usd"):
            # This cap is meaningful for text-token billing only. Never bill
            # multiple completions or hidden remote histories against one.
            extra = profile.get("extra_body", {})
            if set(extra) - {"temperature", "top_p", "seed", "frequency_penalty", "presence_penalty",
                              "stop", "verbosity", "min_p", "top_k", "repeat_penalty"}:
                raise ProviderError("Use single-response text settings for a token-priced run budget.")
            if protocol == "json_http":
                raise ProviderError("A custom HTTP template cannot certify a single token-priced response.")
            prompt = prompt_json(body)
            framing = 512  # Charge protocol overhead separately from the reported generation limit.
        self.budget.reserve(prompt, limit + framing)
        if self.on_request:
            self.on_request(self.budget.snapshot())
        response = self._http("POST", url, profile, body)
        metadata = _response_metadata(protocol, response, role, limit)
        record_response = getattr(self.budget, "record_response", None)
        try:
            # Stop metadata takes priority over a syntactically valid prefix.
            if metadata["capacity_limited"]:
                raise ModelOutputCapacityExceeded(metadata)
            if metadata["completion_state"] == "incomplete":
                raise ModelResponseIncomplete(metadata)
            if protocol == "json_http":
                try:
                    text = extract_response(response, request["response_path"])
                except (KeyError, IndexError, TypeError) as exc:
                    raise ProviderError("The model response did not contain a complete answer.") from exc
            else:
                text = _native_answer(protocol, response, metadata)
            if isinstance(text, str):
                result = parse_json(text)
            elif protocol == "json_http" and isinstance(text, (dict, list)):
                result = text
            else:
                raise ProviderError("The model answer is not JSON text or a JSON value.")
            _validate_shape(result, schema)
            # Forward counts and a review decision only. No private analysis,
            # prompt, tool arguments, proposed cell values or provider prose.
            if isinstance(result, dict):
                metadata["summary"] = {key: len(result[key]) for key in ("requirements", "tasks", "cells", "issues")
                                       if isinstance(result.get(key), list)}
                if type(result.get("accepted")) is bool:
                    metadata["summary"]["accepted"] = result["accepted"]
                if isinstance(result.get("deterministic"), dict):
                    metadata["summary"]["requested_check"] = True
            return result
        except ProviderError:
            if not metadata["capacity_limited"] and metadata["completion_state"] != "incomplete":
                metadata["unusable"] = True
            raise
        finally:
            # Keep one redacted receipt, including any conflicting block status.
            if callable(record_response):
                record_response(metadata)

    def list_models(self, profile):
        profile = copy.deepcopy(profile)
        if self.credentials and "api_key" not in profile:
            profile["api_key"] = self.credentials.get(profile.get("id", ""))
        if profile["protocol"] == "json_http":
            adapter = validate_adapter(profile.get("adapter"))
            if "models_path" not in adapter:
                raise ProviderError("This custom API has no configured model inventory; enter its model identifier manually.")
            data = self._http("GET", profile["base_url"].rstrip("/") + adapter["models_path"], profile, ai=False)
            try:
                rows = extract_response(data, adapter.get("models_response_path", []))
                if not isinstance(rows, list):
                    raise TypeError()
                ids = [extract_response(row, adapter.get("models_id_path", ["id"])) for row in rows]
                if any(not isinstance(identity, str) for identity in ids):
                    raise TypeError()
                return {"models": [{"id": identity, "name": identity} for identity in ids]}
            except (KeyError, IndexError, TypeError) as exc:
                raise ProviderError("The custom model inventory does not match the configured JSON paths.") from exc
        suffix = "/api/tags" if profile["protocol"] == "ollama" else "/models"
        data = self._http("GET", profile["base_url"].rstrip("/") + suffix, profile, ai=False)
        records = data.get("data", data.get("models", []))
        return {"models": [{"id": row.get("id", row.get("name", "")), "name": row.get("display_name", row.get("displayName", row.get("name", row.get("id", ""))))} for row in records]}

    def test(self, profile):
        result = self.request_json("planner", "Connectivity and JSON capability test. Do not use any tools.",
                                   "Return {\"ok\": true}.",
                                   {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}, profile=profile)
        if result.get("ok") is not True:
            raise ProviderError("The model did not pass the JSON response test.")
        return {"ok": True, "message": "Connection and JSON response verified. Audit reasoning quality still requires validation.",
                "model": profile["model"], "protocol": profile["protocol"]}
