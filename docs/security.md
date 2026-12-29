# Security and privacy

This document describes the controls that exist in the code, how they were verified and what is still open. It is a technical description, not a certification: no independent penetration test has been performed.

## Edition isolation

- Local storage: `%LOCALAPPDATA%\AudytowanieStronPublic` with `settings.ini`, `audit-history.sqlite3` and `logs/app.log`.
- Credential Manager generic target names: `AudytowanieStronPublic/AI/Gemini` and `AudytowanieStronPublic/AI/DeepSeek`. The earlier private edition uses different names and is never read or written (`tests/test_public_isolation.py`).
- The AI key wrapper (`APIKey`) masks display and prevents normal serialisation and copying. There is no plaintext fallback credential store. The test suite replaces the credential store with an in-memory one for every test and redirects `%LOCALAPPDATA%` and `%APPDATA%` to a temporary folder, so tests never touch real keys or real history.
- The program ignores earlier edition-specific PageSpeed environment variables. Public switches start with `AUDYT_STRON_PUBLIC_`.
- The installer script uses a separate AppId and install folder. No installer or executable is part of the source repository.

## Network guard (SSRF, DNS rebinding, local and private resources)

Threat: the user enters a URL, or a hostile page that is being audited redirects to or loads resources from `localhost`, a router, a cloud metadata address or another internal host. A hostile DNS server can answer a public address during validation and an internal address a moment later (DNS rebinding).

| Layer | Control |
| --- | --- |
| URL syntax | Only `http`/`https`; credentials in the URL are rejected; local names (`localhost`, `*.local`, `*.internal`, `*.lan`, ...) are rejected. Redirects are validated again at every hop. |
| IP policy (`is_forbidden_ip`) | Loopback, private, link-local, reserved, multicast and non-global addresses are refused, including IPv4-mapped IPv6, NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`) and 6to4 (`2002::/16`) forms that embed an IPv4 address. The NAT64 and 6to4 ranges are refused entirely. |
| Plain HTTP client | Resolves the name once, validates every address and connects to that exact address (pinning). |
| Chromium for JavaScript rendering | Started with `--proxy-server=socks5://127.0.0.1:<port>` pointing to an in-process SOCKS5 guard (`core/net/guard_proxy.py`), `--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"` (the browser cannot resolve names itself), `--disable-quic` and WebRTC restricted to proxied traffic. The guard receives the host name, resolves it, checks **all** addresses and connects to the address it checked, so a second, different DNS answer is never used. |
| Chromium for Lighthouse | The same guard and flags. The literal-pattern list passed to Lighthouse remains as an additional layer only. |
| PDF generation | Chromium loads local HTML only: scripts disabled, `Network.setBlockedURLs ["*"]`, a restrictive Content-Security-Policy, and as a third layer a dead proxy plus no DNS. |

A one-time DNS check before navigation is deliberately **not** treated as protection: Chromium would resolve the name again. Earlier code comments that suggested otherwise were corrected.

### Chromium sandbox

Playwright adds `--no-sandbox` unless `chromium_sandbox=True` is passed. The application now passes it, and a test inspects the command lines of the browser processes to confirm that no `--no-sandbox` is present. Disabling the sandbox is possible only through the explicit variable `AUDYT_STRON_PUBLIC_UNSAFE_NO_SANDBOX=1` (for environments where the sandbox cannot start). Lighthouse's Chrome runs without that flag as well.

### Verification

`tests/test_guard_proxy.py` (SOCKS5 protocol, blocking of all forbidden address classes, rebinding with a resolver that changes its answer, address pinning, error mapping), `tests/test_browser_ssrf.py`, `tests/test_browser_bypass.py` (WebSocket to internal hosts and WebRTC/STUN datagrams to a local UDP listener, each checked against a control run of plain Chromium that does reach the target) and `tests/test_lighthouse_ssrf.py` (end-to-end with real Chromium and real Lighthouse against local servers, including redirects to internal addresses, sub-resources, `fetch`, rebinding of a public-looking name and process command lines). A negative control was performed: with the address filter disabled in the proxy the rebinding and blocking tests fail. All traffic in these tests stays on loopback.

### Residual risks and open points

- The guard covers TCP. UDP traffic (QUIC, WebRTC) is switched off through browser flags, not filtered; a test confirms that no datagram reaches a local UDP listener. WebSocket connections go through the proxy and are blocked for internal targets (tested).
- Chromium started for Lighthouse may contact Google background services (updates, accounts, notifications, search). This traffic passes through the guard and is allowed as ordinary public traffic. The application does not put audit results or keys into it, but it does not control what Chrome itself sends. The interface says so next to the Lighthouse options of a new audit (`LIGHTHOUSE_GOOGLE_NOTE` in `ui/views/new_audit.py`); **Bez Lighthouse** avoids it.
- During a real audit of a public page, the Node and Chromium processes were observed to hold only loopback connections; the outbound connections belonged to the application process that runs the guard. This was a one-off measurement, not an automated test.
- Sitemaps that contain a document-type declaration (DOCTYPE, ENTITY) are rejected and reported as such; ordinary sitemaps do not use them.
- The log replaces the account name and the profile, program and data directories with labels (for example `%USERPROFILE%`) before writing, including stack traces. Other private data that a third-party library may print is not covered by this filter.
- An explicit opt-in (`AUDYT_STRON_PUBLIC_ALLOW_PRIVATE_NETWORK=1`) switches the private-network policy off for the whole process.

## Static-analysis findings and dependency advisories

- **Bandit.** No high and no medium findings remain. Seven B608 (SQL built from strings) warnings in `core/history/repository.py` were examined and are false positives: the query text is composed only of module constants, a fixed set of sort columns and placeholders; every user-supplied value is a bound parameter. They are marked `# nosec B608` with a comment, and `tests/test_history_sql_injection.py` feeds hostile strings through every code path. One B310 (`urlopen`) warning in the PageSpeed client was a real, if minor, weakness: the optional endpoint variable `AUDYT_STRON_PUBLIC_PAGESPEED_ENDPOINT` could name a `file:` address or send the key header over plain http to a foreign host. The client now accepts only `https` (and `http` for local test addresses) and reports the problem otherwise; `# nosec B310` remains on the call with the reason, and tests cover the rejected addresses.
- **Pillow.** Pillow is **not** part of the application and is in no requirements file of this repository. Only the optional maintainer script `scripts/build_icons.py` imports it. The newest release, 13.0.0, has advisory GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940, moderate): `ImageMath` integer division of `INT32_MIN` by -1 on an image of mode `I` made from a crafted TIFF can crash the process; no fixed release existed on 2026-12-22. The script does not use `ImageMath` and opens only the project's own `assets/IKONA.png`. The advisory is stated here and in the script header instead of being hidden from scanners; install Pillow only in a separate temporary environment and run `pip-audit` first.

## Data sent to AI providers

See the README section "Data sent to external services". The same text is shown in the application (Ustawienia → AI i API, the model selector of a new audit and the dialog that repeats an analysis). `tests/test_ai_disclosure.py` builds the real request and compares it with the description, so the text cannot drift silently from the data flow. The context is built only from the saved snapshot (no network, no page content), cleaned by the privacy sanitiser and size-limited. The system prompt treats all page-derived text as untrusted data, the model has no tools and its answer is schema-validated and escaped in reports. The provider (Google for Gemini, DeepSeek for DeepSeek) processes the request under its own terms. DeepSeek is a provider outside the EU; this matters if audited data is personal or confidential.

## Local data

The history database contains content of audited websites and is not encrypted. Reports use privacy filtering and HTML escaping. API keys exist only in Windows Credential Manager.

## Repository hygiene and scanning

`.gitignore` excludes environments, caches, build output, databases, logs, key and certificate files, private audit reports and agent tool directories. Test secrets are synthetic and assembled at run time (`tests/fake_secrets.py`) so that no key-shaped literal exists in the source. The CI workflow runs Gitleaks, Bandit, `pip-audit` and `npm audit`; the same tools were run locally before publication (results are in the local correction report, which is not part of the repository). A pattern scan cannot prove the absence of all secrets.

## Reporting a vulnerability

Report a suspected vulnerability **privately**, not in a public issue or pull request:

1. Open the repository's **Security** tab and choose **Report a vulnerability** (GitHub private vulnerability reporting, direct link: <https://github.com/patwolpraca2310-wol/site-audit-desktop/security/advisories/new>).
2. Describe what you found, the affected file or feature, the steps to reproduce it and the effect you expect. Do not include real API keys, personal data or the content of a real audited website; synthetic examples are enough.
3. Please give the owner reasonable time to fix the problem before you disclose it publicly.

The project is maintained by one owner without a guaranteed response time. Reports are handled in good faith on a best-effort basis. The scope is the application code in this repository; vulnerabilities in third-party components (Qt, Chromium, Lighthouse, axe-core and others) should be reported to their own projects. See also [SECURITY.md](../SECURITY.md).
