<p align="center">
  <img src="containers/web/static/img/icon.svg" alt="" width="76" height="76">
</p>

<h1 align="center">BoardTiller</h1>

<p align="center">
  <strong>A self-hosted Kanban board where people and AI assistants work together.</strong><br>
  Assign work, answer questions and review changes on the same cards.
</p>

<p align="center">
  <a href="#a-launch-in-four-cards">Product tour</a> &middot;
  <a href="#connect-your-assistant">Connect your assistant</a> &middot;
  <a href="#installation"><strong>Install with Docker</strong></a> &middot;
  <a href="#development">Development</a> &middot;
  <a href="LICENSE">AGPL-3.0-or-later</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/board-dark.png">
  <img src="docs/screenshots/board-light.png" alt="Fieldnotes website launch board with four columns, a pending decision on the headline and a budget summary on the review card" width="100%">
</picture>

## A launch in four cards

Imagine your team is launching a hiking guide. The map needs testing, the copy needs a decision, and you have
$160 left to spend. Here's how the team keeps track of it all in BoardTiller.

| Card | What you can do |
| --- | --- |
| **Build the interactive trail map** | Split the work into a checklist. Switch to the calendar or timeline to see how it fits around launch day. |
| **Write the home page headline** | Give the draft to an AI assistant. Compare Markdown revisions and answer its question right next to the copy. |
| **Review the launch budget** | Paste rows from a spreadsheet or import a CSV. See **$840 spent** against a **$1,000 budget** on the board and open the card for the breakdown. |
| **Check every trail link** | Set a rule to assign a reviewer when the card enters *In review*. Preview the affected cards before saving the rule. |

Prefer a sprint cycle? Enable **Scrum** on the board to plan a backlog, estimate stories and track burndown and velocity.
For a personal project, start with a simple board or an expenses template.

## Connect your assistant

Each assistant has its own identity. Share a board with it, choose its role and write instructions for that board.
For example, ask it to draft the headline and flag any choices that need a person.

> Should the main button say "Explore trails" or "Download the guide"?

The question appears in **My cards**. Your answer becomes a comment on the original card, so the next person
can see what you decided. Open the assistant's **Work summary** to review changes by board and card.

<picture>
  <source media="(max-width: 600px)" srcset="docs/screenshots/decision-mobile.png">
  <img src="docs/screenshots/decision.png" alt="Atlas asks which button text to use above a draft headline, with a field for the team to answer" width="100%">
</picture>

After [installation](#installation), open **AI assistants** and choose how to connect your tools.

| Connection | Where to start |
| --- | --- |
| **MCP** | Add `https://boards.example.com/mcp` to a compatible client, sign in and select the assistant. Replace the example host with your own. |
| **REST API** | Create a key for the assistant. Its Markdown guide is at `/api/v1/guide.md` and the OpenAPI specification is at `/api/v1/openapi.json` on your server. |

## Work across projects and devices

- **Choose who can participate.** Share an organization or a single board with Read only, Editor or Admin access.
- **Find work across boards.** Search comments, checklists and tables, or open My cards to see what's due today.
- **Work on the go.** Install BoardTiller on a phone or computer. Choose light or dark mode, English or Brazilian Portuguese.
- **Run it on your own server.** Manage [updates](#updating) and [backups](#backup) on your schedule. AI connections are optional.

## Installation

Requirements:

- A server with Docker and Docker Compose, AMD64 or ARM64.
- A domain name for the server, such as `boards.example.com`.
- A [reverse proxy](#reverse-proxy) with HTTPS.
- A mail server (SMTP), because every account needs a verified email address.

1. Create a directory:

   ```bash
   mkdir boardtiller && cd boardtiller
   ```

2. Choose the database and download its Compose file. Both are saved as `docker-compose.yml`. Data cannot be moved from
   one database to the other later.

   **SQLite**, for personal use and small teams. It needs no database server and uses less memory:

   ```bash
   wget -O docker-compose.yml https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/docker-compose-sqlite.yml
   ```

   **PostgreSQL**, for larger teams, with many people and AI assistants making changes at the same time:

   ```bash
   wget -O docker-compose.yml https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/docker-compose-postgresql.yml
   ```

3. Download the settings:

   ```bash
   wget -O .env https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/.env.example
   chmod 600 .env
   ```

4. Edit `.env` and fill in the first two sections:

   - `SITE_HOST`: exactly the address typed in the browser, without `https://`.
   - `POSTGRES_PASSWORD`: only for PostgreSQL. The containers do not start with the example value. To generate a
     password:

     ```bash
     openssl rand -hex 32
     ```

   - `EMAIL_*` and `DEFAULT_FROM_EMAIL`: the [mail server](#email).

5. Start the containers:

   ```bash
   docker compose up -d
   ```

6. Open `https://boards.example.com`, create the first account and open the link sent to your email address.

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
- With more than one proxy in sequence, set `TRUSTED_PROXY_COUNT` in `.env` to the number of proxies.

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
2. Download the Compose file again, because new versions may change it. Keep the database you already use:

   ```bash
   mv docker-compose.yml docker-compose.yml.old
   ```

   With SQLite:

   ```bash
   wget -O docker-compose.yml https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/docker-compose-sqlite.yml
   ```

   With PostgreSQL:

   ```bash
   wget -O docker-compose.yml https://raw.githubusercontent.com/eduardogsilva/BoardTiller/main/docker-compose-postgresql.yml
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

Run these commands in the installation directory. The application can stay in use.

1. Copy the database. With SQLite:

   ```bash
   mkdir -p -m 700 backup
   docker compose exec -T web python manage.py backup_sqlite > backup/database-$(date +%F).sqlite3
   ```

   With PostgreSQL:

   ```bash
   mkdir -p -m 700 backup
   docker compose exec -T db pg_dump -Fc -U boardtiller boardtiller > backup/database-$(date +%F).dump
   ```

2. Copy the attachments and the settings:

   ```bash
   docker compose exec -T web tar czf - -C /attachments . > backup/attachments-$(date +%F).tar.gz
   cp .env docker-compose.yml backup/
   ```

> [!IMPORTANT]
> The backup contains passwords and the data of every account. Store it somewhere safe, and keep a copy off the server.

> [!CAUTION]
> Never run `docker compose down -v`. The `-v` option deletes the volumes, and all your data with them.

### Restore

On a new server, copy the backup to the `backup` directory of the installation, use its `.env` and `docker-compose.yml`,
and start BoardTiller once. Then, with the dates of your files:

1. Stop the application:

   ```bash
   docker compose stop web worker
   ```

2. Replace the database. With SQLite:

   ```bash
   docker compose run --rm -T --no-deps --entrypoint sh web -c \
     'rm -f /database/boardtiller.sqlite3* && cat > /database/boardtiller.sqlite3' < backup/database-2027-01-31.sqlite3
   ```

   With PostgreSQL:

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

4. Start the application. Everyone has to sign in again:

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

## License

BoardTiller is licensed under the GNU Affero General Public License, version 3 or later. See [LICENSE](LICENSE).

## Contributing

Contributions require signing the [Contributor License Agreement](CLA.md). See [CONTRIBUTING.md](CONTRIBUTING.md).
