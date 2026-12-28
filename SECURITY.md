# Security policy

PyCryptoVault is an educational project. It has only been audited by an LLM, so reports are very welcome.

## Supported versions

Only the latest [release](https://github.com/msoto5/PyCryptoVault/releases) and the `main` branch receive fixes.

## Reporting a vulnerability

**Do not open a public issue.** Use the [private form](https://github.com/msoto5/PyCryptoVault/security/advisories/new) of GitHub, which only the maintainers can read. Please include:

- What an attacker could do, and what they need to do it.
- The steps to reproduce it, with a test user.
- The version or commit, your Linux distribution and, if it is about the window, your desktop.

Never send real passwords, your [data](docs/user-manual.md#where-your-data-is), `credentials.json` or `client_secrets.json`.

The project is maintained in spare time, so there is no fixed response time. When it is fixed, the vulnerability will be published with credit to you, unless you prefer otherwise.

## Known limits

The README lists [what PyCryptoVault does not protect against](README.md#what-it-does-not-protect-against), and the [development notes](docs/development.md#design-decisions) explain the reasons. You do not need to report those, unless you find a way to improve them.
