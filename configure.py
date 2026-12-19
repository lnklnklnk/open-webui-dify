"""Render a site-pinned, single-file Open WebUI tool without credentials."""

import argparse
import json
from pathlib import Path
import ssl
import re
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parent


def render(url, workspace, ca="", api_endpoints=(), mock_soc_origin=""):
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.path
        or parts.username is not None
        or parts.query
        or parts.fragment
        or "\\" in url
        or any(c.isspace() for c in url)
    ):
        raise ValueError("Expected an HTTPS origin without a path, user, query or fragment.")
    if ca:
        if "PRIVATE KEY" in ca or not ca.lstrip().startswith("-----BEGIN CERTIFICATE-----"):
            raise ValueError("Only a public PEM CA certificate bundle is allowed.")
        ssl.create_default_context().load_verify_locations(cadata=ca)
    site = {"url": url, "workspace": str(UUID(workspace)), "ca": ca}
    if api_endpoints:
        for endpoint in api_endpoints:
            parts = urlsplit(endpoint)
            if (not re.fullmatch(r"https?://[a-zA-Z0-9._:-]+(?:/(?:[A-Za-z0-9_-][.A-Za-z0-9_-]*|\{[A-Za-z0-9_]+\}))+", endpoint)
                    or not parts.hostname or parts.username is not None):
                raise ValueError("Invalid allowed GET endpoint template.")
        site["api_endpoints"] = sorted(set(api_endpoints))
    if mock_soc_origin:
        origin = mock_soc_origin.rstrip("/")
        if not re.fullmatch(r"https?://[a-zA-Z0-9._:-]+", origin) or not any(
            endpoint.startswith(origin + "/") for endpoint in site.get("api_endpoints", ())
        ):
            raise ValueError("The Mock SOC origin must match a configured API origin.")
        site["mock_soc_origin"] = origin
    source = (ROOT / "dify_workflows.py").read_text(encoding="utf-8")
    marker = "\n_SITE = {}\n"
    if source.count(marker) != 1:
        raise ValueError("Unexpected tool template.")
    return source.replace(marker, "\n_SITE = " + json.dumps(site, ensure_ascii=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="HTTPS Dify origin reachable from the Open WebUI server")
    parser.add_argument("--workspace", required=True, help="Dify workspace UUID")
    parser.add_argument("--ca", type=Path, help="Optional public CA certificate bundle in PEM format")
    parser.add_argument("--allow-get", action="append", default=[], help="Allowed OpenAPI GET endpoint template (repeatable)")
    parser.add_argument("--mock-soc-origin", default="", help="Optional trusted Mock SOC simulator origin")
    args = parser.parse_args()
    try:
        source = render(
            args.url, args.workspace, args.ca.read_text(encoding="utf-8") if args.ca else "",
            args.allow_get, args.mock_soc_origin,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    target = ROOT / "build" / "dify_workflows.py"
    target.parent.mkdir(exist_ok=True)
    target.write_text(source, encoding="utf-8")
    print(target)


if __name__ == "__main__":
    main()
