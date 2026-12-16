"""
data/ - everything about the numbers: the semantic layer, the database, the fetchers, projects and the engine.

  dictionary.py   every input, column, home device and headline number, with its "?" text
  database.py     the memory: projects, files, chats, feedback, logs, lessons
  fetchers.py     fixed public sources (zone load, weather) and the upload reader
  projects.py     making and changing projects
  engine.py       inputs -> the hourly table for 51 weather years -> the numbers people read
  reference/      supporting datasets (and the scripts that built them);  samples/  files to try uploading
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent          # data/
ROOT = HERE.parent                              # the repo
REFERENCE = HERE / "reference"
