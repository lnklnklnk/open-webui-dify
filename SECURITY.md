# Security policy

## Report a vulnerability privately

Use [GitHub private vulnerability reporting](https://github.com/lnklnklnk/open-webui-dify/security/advisories/new) if the form is available. If it is unavailable, [request a private contact](https://github.com/lnklnklnk/open-webui-dify/issues/new?title=Private%20security%20contact&body=How%20can%20I%20contact%20the%20maintainer%20privately%3F) with that question alone. Wait for a private channel before disclosing details. Keep suspected vulnerabilities out of public issues, discussions and pull requests.

In the private report, include the connector version or commit, Open WebUI and Dify versions, affected operation, minimum permissions, expected behavior and observed impact. Describe how to reproduce it with two fictional users or a minimal synthetic draft. Mention whether a secret may have been exposed.

**Keep sensitive data out of the report, even in private.** Omit passwords, email addresses, tokens, cookies, session records, identifiers, private hosts, webhook URLs and certificates. Omit screenshots, chat exports, raw Console responses, request traces, HAR files, logs, full graphs and rendered tools.

If exposure is possible, alert your administrator immediately. Disable access, revoke the affected sessions in Dify and rotate any exposed credentials. Disconnecting in Open WebUI only forgets the local session. See the [operator guide](docs/security.md#respond-to-an-incident).

## Supported versions and response

Security fixes target the current source on `main` (3.0.0 under development). There is no supported stable release yet. The 2.3.0 pre-release can expose sensitive fields in shortened tool results. Retire installed copies and review chat access and logs for possible past exposure. Check [compatibility](docs/compatibility.md) before staging a replacement.

The maintainer reviews the report privately, requests minimal clarification if needed, assesses affected versions and coordinates a fix and disclosure with the reporter. Response times depend on maintainer availability. Keep details private while a fix is being prepared.

For an ordinary bug with no security impact, [submit a synthetic example](https://github.com/lnklnklnk/open-webui-dify/issues/new?template=bug.yml).
