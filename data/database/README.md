# database/ — where everything the app remembers is kept

Six tables: **projects** (inputs, sources, notes), **files** (each project's hourly series: zone load, weather,
uploads), **messages** (chats), **feedback** (thumbs and comments), **logs** (fetches, research, analyst runs, checks,
evals) and **lessons** (proposed and approved).

**Where it actually lives**
- **On your computer:** a single file here, `local.db`. It's private, so it isn't on GitHub.
- **Online, today:** no lasting database is connected. The public app keeps its own `local.db`, which is wiped when
  the app restarts.
- **Online, to make it last:** set the `DATABASE_URL` secret to a Postgres database, e.g. a free Neon one. No code
  change needed.

The code that reads and writes it is [`engine/database.py`](../../engine/database.py).
`evals_last.json` here is the latest test run, which the Behind the scenes page shows.
