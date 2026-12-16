# database/ — where everything the app remembers is kept

Six tables: **projects** (inputs, sources, notes), **files** (each project's hourly series: zone load, weather,
uploads), **messages** (chats), **feedback** (thumbs and comments), **logs** (fetches, research, analyst runs, checks,
evals) and **lessons** (proposed and approved).

**Where it actually lives**
- **On your computer:** a single file here, `local.db`. It's private, so it isn't on GitHub.
- **Online:** a Postgres database whose address is the `DATABASE_URL` secret, e.g. a free Neon database. Without
  that secret, the online app keeps its own `local.db`, which resets when the app restarts.

The code that reads and writes it is [`engine/database.py`](../../engine/database.py).
`evals_last.json` here is the latest test run, which the Behind the scenes page shows.
