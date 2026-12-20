"""Render a site-pinned, single-file Open WebUI tool without credentials."""

import argparse
from pathlib import Path
import ssl
import re
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parent


def render(url, workspace, ca="", api_endpoints=(), permissions=("read",), strict_tools=False, pins=()):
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
    if not permissions or set(permissions) - {"read", "edit", "run", "register"}:
        raise ValueError("Select one or more of read, edit, run and register.")
    site["permissions"] = sorted(set(permissions))
    if strict_tools or pins:
        site["strict_tools"] = True
        site["pins"] = {}
        for pin in pins:
            key, _, digest = pin.partition("=")
            key = str(UUID(key))
            if key in site["pins"] or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Use one UUID=sha256 pin per API provider.")
            site["pins"][key] = digest
    if api_endpoints:
        for endpoint in api_endpoints:
            parts = urlsplit(endpoint)
            if (not re.fullmatch(r"https?://[a-zA-Z0-9._:-]+(?:/(?:[A-Za-z0-9_-][.A-Za-z0-9_-]*|\{[A-Za-z0-9_]+\}))+", endpoint)
                    or not parts.hostname or parts.username is not None):
                raise ValueError("Invalid allowed GET endpoint template.")
        site["api_endpoints"] = sorted(set(api_endpoints))
    source = (ROOT / "dify_workflows.py").read_text(encoding="utf-8")
    marker = "\n_SITE = {}\n"
    if source.count(marker) != 1:
        raise ValueError("Unexpected tool template.")
    return source.replace(marker, "\n_SITE = " + ascii(site) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="HTTPS Dify origin reachable from the Open WebUI server")
    parser.add_argument("--workspace", required=True, help="Dify workspace UUID")
    parser.add_argument("--ca", type=Path, help="Optional public CA certificate bundle in PEM format")
    parser.add_argument("--allow-get", action="append", default=[], help="GET template for import (repeatable). Also enforced at runtime with --strict-tools.")
    parser.add_argument("--enable", action="append", choices=["read", "edit", "run", "register"],
                        help="Enable only these groups (repeatable, defaults to read alone)")
    parser.add_argument("--strict-tools", action="store_true", help="Reject unverified API tools and execution paths")
    parser.add_argument("--pin-provider", action="append", default=[], metavar="UUID=SHA256",
                        help="Approve a provider schema in strict mode (repeatable, implies --strict-tools)")
    args = parser.parse_args()
    try:
        source = render(
            args.url, args.workspace, args.ca.read_text(encoding="utf-8") if args.ca else "",
            args.allow_get, args.enable or ["read"], args.strict_tools, args.pin_provider,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    target = ROOT / "build" / "dify_workflows.py"
    target.parent.mkdir(exist_ok=True)
    target.write_text(source, encoding="utf-8")
    print(target)


if __name__ == "__main__":
    main()
