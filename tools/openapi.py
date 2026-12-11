import json
from pathlib import Path

from services.api.main import make_app
from services.api.settings import Settings

if __name__ == "__main__":
    path = Path("apps/web/openapi.json")
    schema = make_app(Settings()).openapi()
    path.write_text(
        json.dumps(schema, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
