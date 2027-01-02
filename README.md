# CampusFlow — University Study Space & Resource Booking Platform

Software Engineering course project (6 ECTS), Università degli Studi di
Messina, Bachelor's Degree in Computer Science (L31).
Supervisor: Prof. Salvatore Distefano.
Student: Talha Mansoor Qureshi (536138).

Students and staff search and book study rooms, lab seats and equipment.
The booking engine performs conflict detection, manages wait lists with a
configurable priority policy, drives each booking through an explicit
life-cycle state machine, sends notifications, exports calendar files,
recommends suitable resources and produces usage analytics for admins.

**No dependencies**: Python 3.11+ standard library only.

![CampusFlow](docs/campusflow.png)

Design diagrams (use case, class, sequence, state, activity, component, deployment) are in [`docs/diagrams/`](docs/diagrams/).

## Run it

```bash
python3 -m campusflow demo                 # scripted end-to-end scenario
python3 -m campusflow serve --seed         # REST API + web UI on :8000
python3 -m campusflow resources            # list demo catalogue
python3 -m campusflow analytics            # demo usage analytics
python3 -m unittest discover -s tests -v   # 49 tests
```

Then open <http://127.0.0.1:8000/> or call the API, e.g.
`GET /api/resources`, `POST /api/bookings`, `GET /api/analytics`
(full interface specification in `campusflow/api.py` and the report).

With Docker (tests run inside the image build):

```bash
docker compose up --build
```

## Architecture

Layered, component-based, with SOA-style service boundaries:

| Layer | Modules | Responsibility |
|---|---|---|
| Domain | `domain.py` | Entities, value objects, booking state machine, rules |
| Patterns | `patterns.py` | Singleton config, Observer event bus, Strategy policies, Factories |
| Infrastructure | `repositories.py`, `adapters.py` | Repository components (in-memory/JSON/SQLite), calendar & notification adapters |
| Application | `services.py` | User/Resource/Booking/Analytics/Recommendation services + Facade |
| Presentation | `api.py`, `cli.py` | REST API, web UI, command line |
| Composition | `app.py` | Wiring (dependency injection), demo seed, reminder thread |

Design patterns are named in the docstrings where they occur:
Repository, Factory, Observer, Strategy, Adapter, Singleton, Facade,
State. UML sources and rendered diagrams live in `docs/diagrams/`.

## Tests

49 tests (unit, integration, acceptance) — all passing.
Line coverage of the `campusflow` package measured with the standard
library `trace` module: **91.6 %** (1,177/1,285 lines; `cli.py` excluded
as it is exercised manually via the demo command).

```bash
make test        # unittest suite
make coverage    # trace-based coverage
make demo        # smoke scenario
```

## DevOps

`Dockerfile`, `docker-compose.yml`, `Makefile`, `.gitignore` and a
GitHub Actions workflow (`.github/workflows/ci.yml`) that compiles,
tests on Python 3.11/3.12, smoke-tests the demo and builds the image.
