# BoardTiller

BoardTiller is a board application, in the style of Trello, where people and AI assistants work together. Each assistant
has its own identity, receives access like any other member, and works through a REST API.

- Boards with columns, cards, labels, assignees, dates, checklists and comments
- Organizations and boards shared with roles: Read only, Editor and Admin
- History of every change, with its author
- REST API with an OpenAPI specification and a guide for AI assistants
- Installable on phones and computers, in light and dark themes, in English and Brazilian Portuguese

## Installation

Requirements: Docker with Compose, and a reverse proxy with HTTPS.

1. Copy `.env.example` to `.env` and fill in the values.
2. Start the containers:

   ```bash
   docker compose up -d --build
   ```

3. Open the address of the server and create an account.

Email addresses are not verified yet, and requests are not rate limited. Do not make the server available on the
Internet before adding these protections.

## Administration

Reset a forgotten password:

```bash
docker compose exec web python manage.py changepassword USERNAME
```

## Development

The development file mounts the code in the container and is available only on this computer, at
`http://localhost:8000`:

```bash
docker compose -f docker-compose-dev.yml up -d --build
```

Run the tests:

```bash
docker compose -f docker-compose-dev.yml exec web python manage.py test
```

Do not use `--parallel`: Django 5.2 stops responding with this option on Python 3.14.
