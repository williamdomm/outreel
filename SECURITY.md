# Security Policy

## Supported versions

Outreel has no tagged releases yet. Security fixes go to the latest `main` branch only.

| Version | Supported |
|---|---|
| latest `main` | yes |
| anything older | no |

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's [private vulnerability reporting](https://github.com/williamdomm/outreel/security/advisories/new) (the **Security** tab of the repository, then **Report a vulnerability**). Do not open a public issue, discussion or pull request for it.

Include what is affected, how to reproduce it and the impact you expect. The maintainer aims to acknowledge a report within 7 days and to agree a disclosure date with you once a fix is ready.

## Dependency audit

Every package pinned in `uv.lock` is checked for known vulnerabilities with [pip-audit](https://github.com/pypa/pip-audit) on every push and pull request and once a week (`.github/workflows/audit.yml`); run `make audit` to do the same locally. A reported vulnerability is fixed by upgrading the package in the lock; Dependabot also proposes dependency updates weekly. An advisory that is already public for a dependency does not need a private report; the audit picks it up.

## Secrets

- Never put API keys, tokens, `.env` contents or customer data in issues, pull requests, logs or screenshots. If you leaked a key, revoke it at the provider first, then tell us.
- Outreel reads keys only from the environment or a local, git-ignored `.env` file. Tests and CI use no secrets.
