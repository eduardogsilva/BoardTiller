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

Requirements:

- A server with Docker and Docker Compose, AMD64 or ARM64.
- A domain name for the server, such as `boards.example.com`.
- A [reverse proxy](#reverse-proxy) with HTTPS.
- A mail server (SMTP), because every account needs a verified email address.

1. Create a directory and download the Compose file and the settings:

   ```bash
   mkdir boardtiller && cd boardtiller
   wget https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/docker-compose.yml
   wget -O .env https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/.env.example
   chmod 600 .env
   ```

2. Edit `.env` and fill in the first two sections:

   - `SITE_HOST`: exactly the address typed in the browser, without `https://`.
   - `POSTGRES_PASSWORD`: the containers do not start with the example value. To generate a password:

     ```bash
     openssl rand -hex 32
     ```

   - `EMAIL_*` and `DEFAULT_FROM_EMAIL`: the [mail server](#email).

3. Start the containers:

   ```bash
   docker compose up -d
   ```

4. Open `https://boards.example.com`, create the first account and open the link sent to your email address.

> [!WARNING]
> Until the first account exists, anyone who opens the address can create it. Do this step right after starting the
> containers.

After the first account, others are created only from an invitation. To let anyone create an account, set
`SIGN_UP_MODE=open` in `.env`.

### Reverse proxy

- The proxy connects to `127.0.0.1:8000`, which accepts connections only from the server itself. Do not open this port to
  others: they could forge their IP address and avoid the limits.
- The proxy must send the `Host`, `X-Forwarded-For` and `X-Forwarded-Proto` headers, and redirect HTTP to HTTPS. Example
  for Caddy, which does this by default and obtains the certificate:

  ```
  boards.example.com {
      reverse_proxy 127.0.0.1:8000
  }
  ```

- With Cloudflare Tunnel, set the service of the route to `http://127.0.0.1:8000`.
- With more than one proxy in sequence, add `TRUSTED_PROXY_COUNT` to `.env` with the number of proxies.

## Email

BoardTiller verifies the address of every new account. Without a mail server, nobody can create an account, and there are
no invitations, password recovery or notifications by email. Fill in the `EMAIL_*` variables and `DEFAULT_FROM_EMAIL` in
`.env`, and recreate the containers to apply them:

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

1. [Back up](#backup) your data.
2. Download the Compose file again, because new versions may change it:

   ```bash
   mv docker-compose.yml docker-compose.yml.old
   wget https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/docker-compose.yml
   ```

   If you had changed the old file, make the same changes in the new one.

3. Download the new image and start it:

   ```bash
   docker compose pull
   docker compose up -d
   ```

4. Check the log until the application starts. The database is updated at this moment:

   ```bash
   docker compose logs -f web
   ```

> [!WARNING]
> Going back to an earlier version is not supported.

## Backup

Run these commands in the installation directory. The application can stay in use:

```bash
mkdir -p -m 700 backup
docker compose exec -T db pg_dump -Fc -U boardtiller boardtiller > backup/database-$(date +%F).dump
docker compose exec -T web tar czf - -C /attachments . > backup/attachments-$(date +%F).tar.gz
cp .env docker-compose.yml backup/
```

> [!IMPORTANT]
> The backup contains passwords and the data of every account. Store it somewhere safe, and keep a copy off the server.

> [!CAUTION]
> Never run `docker compose down -v`. The `-v` option deletes the volumes, and all your data with them.

### Restore

On a new server, install BoardTiller with the `.env` of the backup and start it once. Then, with the dates of your
files:

1. Stop the application. The database continues to run:

   ```bash
   docker compose stop web worker
   ```

2. Replace the database:

   ```bash
   docker compose exec -T db dropdb -U boardtiller boardtiller
   docker compose exec -T db createdb -U boardtiller boardtiller
   docker compose exec -T db pg_restore -U boardtiller -d boardtiller < backup/database-2027-01-31.dump
   ```

3. Replace the attachments:

   ```bash
   docker compose run --rm -T --no-deps --entrypoint sh web -c \
     'find /attachments -mindepth 1 -delete && tar xzf - -C /attachments' < backup/attachments-2027-01-31.tar.gz
   ```

4. Start the application:

   ```bash
   docker compose up -d
   ```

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
