# Security Policy

## Reporting a vulnerability

Please report a security problem privately by email to harthikanand90@gmail.com, or through GitHub's private vulnerability reporting if it is enabled for this repository. Do not open a public issue for it.

Include what you found, the steps to reproduce it and the version or commit. You will get a reply as soon as the maintainer can read it.

## Supported versions

Only the latest commit on `main` is supported.

## Notes for deployers

- Set `SECRET_KEY` to a long random value. In production the app refuses to start without one.
- Use `DATABASE_URL` for a database that survives restarts, and keep it out of version control.
- Do not set `DEMO_LOGIN=1` on a server other people can reach.
