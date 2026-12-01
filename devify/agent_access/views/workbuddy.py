"""Package the WorkBuddy connector for this Devify origin."""

import json
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from django.http import Http404, HttpResponse
from django.views.decorators.http import require_GET

from agent_access.views.oauth import SKILL_FILE, public_origin, resource_url

PACKAGE = Path(__file__).resolve().parents[1] / "workbuddy"
TOKEN_KEY = "AIMYCHATS_ACCESS_TOKEN"


def connector_package(origin):
    config = {
        "mcpServers": {
            "aimychats-cloud": {
                "type": "streamableHttp",
                "url": resource_url(origin),
                "headers": {"Authorization": "Bearer ${" + TOKEN_KEY + "}"},
            }
        }
    }
    schema = {
        "title": "连接 AIMyChats 云端",
        "title_en": "Connect AIMyChats Cloud",
        "description": "在 Devify 的智能体集成页面生成 WorkBuddy 凭据。",
        "description_en": "Create a WorkBuddy credential in Devify settings.",
        "docUrl": origin + "/settings",
        "docLabel": "打开 Devify 设置",
        "fields": [
            {
                "key": TOKEN_KEY,
                "label": "连接凭据",
                "label_en": "Connection credential",
                "type": "password",
                "required": True,
            }
        ],
    }
    payload = BytesIO()
    with ZipFile(payload, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(PACKAGE / "connector-meta.json", "connector-meta.json")
        archive.write(PACKAGE / "icon.png", "icon.png")
        archive.writestr("mcp.json", json.dumps(config))
        archive.writestr("token-schema.json", json.dumps(schema))
        archive.write(SKILL_FILE, "skills/aimychats-cloud/SKILL.md")
    return payload.getvalue()


@require_GET
def download(request):
    origin = public_origin(request)
    if not origin.startswith("https://"):
        raise Http404
    return HttpResponse(
        connector_package(origin),
        content_type="application/zip",
        headers={
            "Content-Disposition": (
                'attachment; filename="aimychats-cloud-workbuddy.zip"'
            ),
        },
    )
