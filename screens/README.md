# screens/ — what you see, one file per page

| File | The page |
|---|---|
| `projects.py` | **Projects**: a card per site with hours cut, cost per year and NPV, and the spread over 51 weather years |
| `project.py` | **A project**, in four tabs: Answer · Weather and risk · Data and setup · Output |
| `new_project.py` | **New project**: name, city, size, zone, then check the data |
| `ask.py` | **Ask**: the chatbot on a full page (on every other page it opens as a panel on the right) |
| `behind_the_scenes.py` | **Behind the scenes**: the checks, the logs, feedback and lessons |
| `data_panel.py` | The **data cards** on Data and setup: one per column, with Fetch / Upload / Research, and beside them the proposed changes and the history with Undo |
| `widgets.py` | Pieces every page shares: numbers with "?", charts, the chat, the analyst panel on the right, proposal cards (Apply / Edit / Discard), history with Undo, Delete, the "working on it" tab |

The app starts from [`app.py`](../app.py) in the main folder, which lists these pages.
