"""engine/ - the machinery: gets the data, stores it, calculates the numbers. See engine/README.md."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent      # the repo
DATA = ROOT / "data"                               # data only: the database, public datasets, sample uploads
DATABASE = DATA / "database"                       # local.db lives here when there's no online database
REFERENCE = DATA / "reference"
