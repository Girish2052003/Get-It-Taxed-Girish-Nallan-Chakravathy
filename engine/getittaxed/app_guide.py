"""One explicit, read-only app help request, isolated from audit and workspace context."""
import re

from .providers import ProviderGateway


def ask(settings, credentials, params):
    def field(name, limit):
        value = params.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError("Choose a topic and ask a short question about the app.")
        return value.strip()

    question, topic, instructions = field("question", 400), field("topic", 120), field("instructions", 16000)
    if re.search(r"sk-|AIza|bearer\s|[\w-]{25,}|[\\@]|://|\d{7}", question, re.I):
        raise ValueError("Remove private details before asking.")
    gateway = ProviderGateway(settings, credentials)
    profile = gateway.role_profile("planner")
    if (profile["id"], profile["base_url"], profile["model"]) != (
            params.get("profile"), params.get("endpoint"), params.get("model")):
        raise ValueError("Your connection changed. Review it before asking again.")
    system = ("You are the Get It Taxed Windows help guide. Only explain this app using the instructions below. "
              "Use short plain English steps and exact control names. Ask which task they want when uncertain. "
              "Never ask for secrets, files or client details. Never claim to see records, perform actions or verify "
              "figures. Give no tax advice, external links or commands. Return JSON with an answer string.\n" + instructions)
    schema = {"type": "object", "properties": {"answer": {"type": "string"}},
              "required": ["answer"], "additionalProperties": False}
    reply = gateway.request_json("planner", system, "Help topic: " + topic + "\nQuestion: " + question,
                                 schema, name="application_help", profile=profile)
    return {"answer": reply["answer"].strip()[:2400]}
