# BoardTiller

BoardTiller is a board application, in the style of Trello, where people and AI assistants work together. Each assistant
has its own identity, receives access like any other member, and works through a REST API.

- Boards with columns, cards, labels, assignees, dates, checklists, comments, attachments and tables
- Board, list, calendar and timeline views, and an optional Scrum mode with sprints, backlog and charts
- Automations with rules, schedules and buttons
- Notifications in the browser and by email
- Organizations and boards shared with roles: Read only, Editor and Admin
- History of every change, with its author
- REST API with an OpenAPI specification and a guide for AI assistants, and an MCP server
- Installable on phones and computers, in light and dark themes, in English and Brazilian Portuguese

## Installation

Requirements: Docker with Compose, and a reverse proxy with HTTPS.

1. Copy `.env.example` to `.env` and fill in the values.
2. Start the containers:

   ```bash
   docker compose up -d --build
   ```

3. Open the address of the server and create an account.

### Reverse proxy

Production requires a reverse proxy with HTTPS. Set the public address in `.env`, without `https://`:

```
SITE_HOST=boards.example.com
```

- The proxy connects to `WEB_PORT`, by default `127.0.0.1:8000`, which accepts connections only from the server itself.
  If the port is open to others, they can forge their IP address and avoid the limits. If the proxy is on another
  server, allow only its address in the firewall.
- The proxy must send the `Host`, `X-Forwarded-For` and `X-Forwarded-Proto` headers, and redirect HTTP to HTTPS. Example
  for Caddy, which does this by default and obtains the certificate:

  ```
  boards.example.com {
      reverse_proxy 127.0.0.1:8000
  }
  ```

- With Cloudflare Tunnel, set the service of the route to `http://127.0.0.1:8000`.
- With more than one proxy in sequence, add `TRUSTED_PROXY_COUNT` to `.env` with the number of proxies.

Create your account before sharing the address. The first account can be created by anyone who opens it.

To close the sign-up after the first account, set `SIGN_UP_MODE=invite_only` in `.env`.

## Email

With an SMTP server, BoardTiller verifies the address of new accounts and recovers forgotten passwords. Fill in the
`EMAIL_*` variables and `DEFAULT_FROM_EMAIL` in `.env`, and recreate the container to apply them:

```bash
docker compose up -d
```

Send a test message:

```bash
docker compose exec web python manage.py sendtestemail you@example.com
```

### Mail server with a self-signed certificate

A self-signed certificate is refused by default. Prefer a valid certificate on the mail server, such as one from Let's
Encrypt. If this is not possible, authorize the certificate by its fingerprint:

1. Read the fingerprint. The command does not sign in or send the password:

   ```bash
   docker compose exec web python manage.py show_mail_certificate
   ```

2. On the mail server, read the fingerprint of the installed certificate and confirm that both are equal:

   ```bash
   openssl x509 -in /path/to/certificate.pem -noout -fingerprint -sha256
   ```

3. Copy the `EMAIL_CERTIFICATE_SHA256` line to `.env` and run `docker compose up -d`.

Repeat these steps when the certificate of the mail server is replaced. Until then, messages are not sent.

## Sign-in protection

- **Browser verification:** before the sign-in and sign-up forms are sent, the browser solves a small calculation. The
  status below the button displays each step, for support.
- **Limit of attempts:** 5 per minute and 20 failed ones per hour for each IP address. Change them in `.env` with
  `SIGN_IN_ATTEMPTS_PER_MINUTE` and `SIGN_IN_ATTEMPTS_PER_HOUR`.
- **Sign-in code by email:** set `EMAIL_2FA_ENABLED=true` in `.env` to ask everyone for a code after the password.

The limits depend on the address that the reverse proxy sends. To confirm it, open "Account"
and check that "Active sessions" displays your own address, not that of the proxy.

If the browser verification prevents you from signing in, disable it until the container restarts:

```bash
docker compose exec web python manage.py disable_browser_verification
```

## API limits

Each AI assistant can send 120 requests per minute, of which 30 can be changes. Change the limits in `.env` with
`API_REQUESTS_PER_MINUTE` and `API_CHANGES_PER_MINUTE`. `API_INVALID_KEYS_PER_MINUTE` limits the requests with an invalid
key from each IP address, 20 by default. The page of the assistant displays when it last reached a limit.

## Updating

BoardTiller checks for new versions every hour and displays a notice in the menu. The check sends only the name of the
application and the installed version. Updates are never installed automatically.

1. Back up the database:

   ```bash
   docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > boardtiller.dump
   ```

2. Download the new version and restart the containers:

   ```bash
   git pull
   docker compose up -d --build
   ```

The database is updated when the containers start.

## Administration

Reset a forgotten password without email:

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

Update the Python packages. `requirements.in` lists the packages that the code uses, and the script generates
`requirements.txt` with exact versions. It changes the file only if the tests, a migration of a copy of the development
database and the startup of the production containers pass:

```bash
./update_requirements.sh
```

Build the image for AMD64 and ARM64 and publish it on Docker Hub, after `docker login`:

```bash
./build_and_push.sh
```

## License

BoardTiller is licensed under the GNU Affero General Public License, version 3 or later. See [LICENSE](LICENSE).

## Contributing

Contributions require signing the [Contributor License Agreement](CLA.md). See [CONTRIBUTING.md](CONTRIBUTING.md).
