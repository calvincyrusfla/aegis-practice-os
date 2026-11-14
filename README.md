# aegis-practice-os

Aegis Practice OS is a desktop billing, trust and time system for law firms, built to replace Sage Timeslips. It records time in whole minutes, bills it with exact decimal money rules, and keeps client trust accounting to the rules the profession requires. It currently ships as the **demo edition** (`AEGIS_EDITION=demo`): a fully working version filled with fictional data for one fictional firm, Hale & Whitcombe LLP, in which no real email, payment, e-signature, calendar or court-rules service is ever contacted.

## Getting started

Follow [docs/dev-setup.md](docs/dev-setup.md) to install Python 3.13 and PostgreSQL 16, create the database, run the tests and start the server.

## Documentation

- [docs/conventions.md](docs/conventions.md): coding, money, time and data conventions
- [docs/trust-rules.md](docs/trust-rules.md): trust accounting rules
- [docs/demo-edition.md](docs/demo-edition.md): what the demo edition contains and simulates
- [docs/phase1-plan.md](docs/phase1-plan.md): the phase 1 plan

## No real client data

This repository must never contain real client data. All names, firms, matters, amounts and documents in code, tests, fixtures and demo data must be fictional.
