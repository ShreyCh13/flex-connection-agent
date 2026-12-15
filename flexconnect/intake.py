"""
intake.py - "give me everything you have". The developer pastes or uploads whatever they hold on a site, in any shape:
the utility's offer, emails, a term sheet, a spreadsheet, their own notes. Nothing has to fit a form.

  read(name, content)     the words out of one file (PDF, Word, Excel, CSV, text, email)
  add(site, name, text)   keep that material with the site
  context(site)           the material and the kept facts as one block of text; it rides with every question to the
                          analyst, so later questions ("what did the offer say about notice?") can be answered too
  INSTRUCTION             what the analyst is asked to do with it: propose the inputs it finds, with the developer's own
                          words as the source; keep the facts that fit no input; put them in perspective

Reading a file never changes an input. The analyst proposes; the developer accepts.
"""
import io
import re
import zipfile
from datetime import datetime

PER_FILE, IN_ALL = 20_000, 40_000            # characters kept per file, and sent with a question in all
KINDS = ["pdf", "docx", "xlsx", "xls", "csv", "txt", "md", "eml", "json"]

INSTRUCTION = ("I've handed over what I have on this site (the block marked \"From the developer\"). Read it all. Propose the "
               "inputs you can find in it, each with my own words as its source. Keep the facts that matter but fit no input, "
               "and tell me what the analysis shows against them. Then tell me what you are still assuming.")


def read(name, content):
    """(text, problem) for one uploaded file. problem is a plain sentence when nothing readable came out."""
    kind = name.lower().rsplit(".", 1)[-1] if "." in name else "txt"
    try:
        if kind == "pdf":
            import logging
            from pypdf import PdfReader
            logging.getLogger("pypdf").setLevel(logging.ERROR)          # a damaged file is reported below, not in the log
            text = "\n\n".join((page.extract_text() or "") for page in PdfReader(io.BytesIO(content)).pages)
            if not text.strip():
                return "", f"{name} has no readable text (it may be a scan). Paste the key parts instead."
        elif kind == "docx":
            xml = zipfile.ZipFile(io.BytesIO(content)).read("word/document.xml").decode("utf-8", "replace")
            text = re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", re.sub(r"<w:tab/>", "\t", xml)))
        elif kind in ("xlsx", "xls"):
            import pandas as pd
            sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, header=None)
            text = "\n\n".join(f"[sheet: {sheet}]\n{df.dropna(how='all').head(200).to_csv(index=False, header=False)}" for sheet, df in sheets.items())
        else:
            text = content.decode("utf-8", "replace")
            if kind == "csv":
                text = "\n".join(text.splitlines()[:300])
    except Exception as e:
        return "", f"{name} could not be read ({type(e).__name__}). Paste the key parts instead."
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return "", f"{name} is empty."
    if len(text) > PER_FILE:
        text = text[:PER_FILE] + f"\n[... {name} is longer; only its first {PER_FILE:,} characters were read]"
    return text, None


def add(site, name, text):
    """Keep one piece of material with the site. The same name replaces what was there."""
    site["materials"] = [m for m in site.get("materials", []) if m["name"] != name]
    site["materials"].append({"name": name, "text": text, "at": datetime.now().isoformat(timespec="seconds")})
    return site


def keep_facts(site, facts):
    """Add facts the analyst kept, without repeating one already there."""
    have = {n["fact"].strip().lower() for n in site.setdefault("notes", [])}
    for f in facts:
        if f["fact"].strip().lower() not in have:
            site["notes"].append({**f, "at": datetime.now().isoformat(timespec="seconds")})
            have.add(f["fact"].strip().lower())
    return site


def context(site):
    """What the developer has handed over for this site, as text for the analyst. None when there is nothing."""
    materials, notes = site.get("materials") or [], site.get("notes") or []
    if not materials and not notes:
        return None
    out, room = ["From the developer, about this site:"], IN_ALL
    for m in materials:
        text = m["text"][:room]
        room -= len(text)
        out.append(f"--- {m['name']} ---\n{text}" + ("" if len(text) == len(m["text"]) else "\n[... cut short here]"))
        if room <= 0:
            out.append("[More material is on file than fits here.]")
            break
    if notes:
        out.append("Facts already kept for this site:\n" + "\n".join(
            f"- {n['fact']}" + (f" (their words: \"{n['quote']}\")" if n.get("quote") else "") for n in notes))
    return "\n\n".join(out)
