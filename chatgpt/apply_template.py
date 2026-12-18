"""Apply Get It Taxed Chat to a newly registered, unused Sites Vinext starter."""
from pathlib import Path
import argparse
import json
import shutil

HERE = Path(__file__).resolve().parent
FILES = ("app/globals.css", "app/layout.tsx", "app/page.tsx", "app/panel.tsx",
         "app/desktop/page.tsx", "app/desktop/desktop.tsx", "app/desktop/transport.ts",
         "db/schema.ts", "worker/relay.ts", "worker/catalog.json")
ANCHOR = "let binding = ctx.props?.CONNECTORS;"
HANDLER = 'if (path === "/mcp" || path === "/mcp/" || path === "/api/link") return routeChat(request, env);'


def apply(starter):
    root = starter.resolve(strict=True)
    manifest = root / ".openai/hosting.json"
    worker = root / "worker/index.ts"
    types = root / "cloudflare-env.d.ts"
    paths = [root / p for p in FILES] + [worker, types, manifest, root / "public/favicon.svg"]
    if any(p.resolve() != p for p in paths):
        raise ValueError("Use a fresh starter without redirected destinations.")
    hosting = json.loads(manifest.read_text())
    source, typescript = worker.read_text(), types.read_text()
    if (not hosting.get("project_id") or hosting.get("static")
            or hosting.get("capabilities") or (root / "worker/relay.ts").exists()
            or "Starter Project" not in (root / "app/layout.tsx").read_text()
            or not (root / "app/chatgpt-auth.ts").is_file()
            or any((root / "drizzle").glob("*.sql"))
            or source.count(ANCHOR) != 1 or typescript.count("interface Env {") != 1):
        raise ValueError("Expected a fresh registered starter. Inspect existing work first.")
    hosting.update(d1="DB", r2=None, capabilities=["mcp"])
    typescript = typescript.replace("interface Env {", "interface Env {\n    ENVELOPE_KEY?: string;")
    source = 'import { routeChat } from "./relay";\n' + source.replace(ANCHOR, "const path = new URL(request.url).pathname;\n    "+HANDLER+"\n    "+ANCHOR)
    for name in FILES:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HERE / name, root / name)
    shutil.copyfile(HERE.parent / "branding/GetItTaxed.svg", root / "public/favicon.svg")
    types.write_text(typescript)
    worker.write_text(source)
    manifest.write_text(json.dumps(hosting, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_site_starter", type=Path)
    apply(parser.parse_args().new_site_starter)
