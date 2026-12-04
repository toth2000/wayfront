# Security Policy

## Supported versions

Only the latest commit on `main` is supported. It is what the hosted app runs, and fixes land there.

## Reporting a vulnerability

Please report security issues privately. Do not open a public issue.

- Use GitHub's private vulnerability reporting: the "Report a vulnerability" button under the repository's Security tab.
- Or email tothagata.bhattacharjee@gmail.com.

Include:

- What the issue is and where it lives (endpoint, file, or component).
- Steps to reproduce, or a proof of concept.
- The impact you expect, and anything you know about how to fix it.

You should get an acknowledgement within a few days. I'll keep you updated while I work on a fix and credit you in the fix unless you'd rather not be named.

## Scope

Wayfront relies on public third-party services: OSRM, Open-Meteo, Nominatim and Photon. Vulnerabilities in those services should be reported to their maintainers. How Wayfront calls them, validates their responses or exposes them through its own API is in scope here.
