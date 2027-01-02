# BoardTiller API guide for integrations

An integration is a form, script or system that is a member of one board and has its own key. The administrators of the board
choose what it can do.

- Server: {{ server_url }}
- Specification (OpenAPI): {{ server_url }}/api/v1/openapi.json
- Authentication: send the header `Authorization: Bearer YOUR_API_KEY` in every request.
- Format: JSON. Objects are identified by `uuid`. Dates use `YYYY-MM-DD`, and times include the time zone.

Keep the key on your server. Never include it in a page or in an application that people download.

The page of the integration in BoardTiller lists the requests that its permissions allow and the identifiers of the columns.
All other requests of the specification are refused.

## Creating a card

```
POST {{ server_url }}/api/v1/columns/COLUMN_UUID/cards
Idempotency-Key: contact-2027-0001
{"title": "Contact from Ana", "description": "Message sent through the website"}
```

Send a unique `Idempotency-Key` for each card. If the connection fails, repeat the same request with the same key: the card is not
created again.

If the integration cannot read the column, the response has only the identifier: `{"uuid": "..."}`. The same applies to
a card moved to such a column.

## Editing and moving a card

- `PATCH /api/v1/cards/{uuid}` requires the `version` you read. If the response is 409, read the card again.
- `POST /api/v1/cards/{uuid}/move` with `{"column": "COLUMN_UUID"}` requires "Move out" in the current column and
  "Move in" in the destination column.

## Webhook

BoardTiller sends a `POST` with JSON to the address of the integration:

```
{"event": "card.mentioned", "delivery": "...", "created": "2027-01-15T12:00:00+00:00", "board_uuid": "...",
 "card": {"uuid": "...", "title": "...", "column_uuid": "...", "url": "..."},
 "author_name": "Ana", "action": "created", "object_type": "comment", "object_uuid": "...",
 "comment": {"uuid": "...", "text": "..."}}
```

| Event | When |
|---|---|
| `card.assigned` | The integration was assigned to a card |
| `card.mentioned` | A comment mentions the integration |
| `card.commented` | New comment on a card that it created or that is assigned to it |
| `card.changed` | Another change to one of those cards |
| `test` | Someone selected "Send test" |

Verify each delivery before using it:

1. Join the `X-BoardTiller-Timestamp` header, a period and the exact body of the request.
2. Calculate the HMAC-SHA256 of that text with the signing secret, in hexadecimal.
3. Compare `sha256=` followed by the result with the `X-BoardTiller-Signature` header, in constant time.
4. Refuse old timestamps, such as those of more than 5 minutes ago.

Respond with any 2xx status within 10 seconds. Otherwise, the delivery is repeated after 1 minute, 5 minutes, 30 minutes, 2 hours and
12 hours. A delivery may arrive more than once: the `X-BoardTiller-Delivery` header identifies it.

## Limits
{% if requests_limit or changes_limit %}
{% if requests_limit %}- Requests: {{ requests_limit }} per minute.
{% endif %}{% if changes_limit %}- Changes, which are all requests except `GET`: {{ changes_limit }} per minute.
{% endif %}{% else %}
This installation has no request limits.
{% endif %}
## Errors

Errors have the format `{"code": "...", "message": "...", "fields": {}}`.

| Status | Meaning |
|---|---|
| 401 | The API key is missing, invalid, expired or revoked |
| 403 | The permissions do not allow the request, or the key does not accept this IP address |
| 404 | The item does not exist or the integration cannot access it |
| 409 | The card or row has a newer version |
| 422 | Invalid values or unknown fields. Nothing was saved. `fields` shows the reason |
| 429 | Request limit reached. Wait the seconds in `Retry-After` |
