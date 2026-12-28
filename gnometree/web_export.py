"""Portable, read-only family album. The window holds the session open during export."""

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from . import container_v2
from .dates import GeneDate
from .family import SEX, TYPES, name
from .i18n import get_language, gettext as tr
from .media import file_type, managed_path
from .mentions import MENTION, mention_label


def plain(text):
    return MENTION.sub(mention_label, text)


def album(db):
    people = {}
    for p in db.execute("SELECT * FROM person ORDER BY surname, given, id"):
        people[p["id"]] = dict(
            id=p["id"], name=name(p), married=p["married_surname"], notes=plain(p["notes"]),
            crop=[p["crop_x"], p["crop_y"], p["crop_zoom"]],
            sex=tr(SEX[p["sex"]]), portrait=p["portrait"], events=[], dates=[],
            relatives=defaultdict(list), media=[],
        )
    for kind, a, b, role in db.execute("SELECT kind,a,b,role FROM relationship"):
        parent = {"father": tr("Ojciec"), "mother": tr("Matka")}.get(role, tr("Rodzice"))
        forward, back = (tr("Dzieci"), parent) if kind == "parent" else (tr("Rodzeństwo"),) * 2
        people[a]["relatives"][forward].append(b)
        people[b]["relatives"][back].append(a)
    for a, b in db.execute("SELECT DISTINCT a,b FROM spouses"):
        people[a]["relatives"][tr("Małżonkowie")].append(b)

    events = {}
    rows = db.execute("SELECT * FROM event_details ORDER BY id")
    for e in sorted(rows, key=lambda row: GeneDate.from_row(row).sort_key()):
        events[e["id"]] = dict(
            id=e["id"], title=e["title"] or tr(TYPES[e["type"]]), type=e["type"],
            date=str(GeneDate.from_row(e)), place=e["place"], description=plain(e["description"]),
            people=[], media=[],
        )
    for eid, pid, role in db.execute("SELECT event_id,person_id,role FROM event_participant"):
        event = events[eid]
        event["people"].append(pid)
        if role == "subject" and event["type"] in ("birth", "death") and event["date"]:
            people[pid]["dates"].append(event["title"] + " · " + event["date"])
    for event in events.values():
        for pid in event["people"]:
            people[pid]["events"].append(event["id"])

    media = {}
    for m in db.execute("SELECT * FROM media ORDER BY name,id"):
        media[m["id"]] = dict(id=m["id"], name=m["name"], text=plain(m["document_text"]),
                              pages=[], tags=defaultdict(list), people=[], events=[])
    for pid, mid in db.execute("SELECT person_id,media_id FROM person_media"):
        people[pid]["media"].append(mid)
        media[mid]["people"].append(pid)
    for eid, mid in db.execute("SELECT event_id,media_id FROM event_media"):
        events[eid]["media"].append(mid)
        media[mid]["events"].append(eid)
    for mid, page, pid, *rect in db.execute("SELECT media_id,page,person_id,x,y,w,h FROM annotation"):
        media[mid]["tags"][page].append([pid, *rect])
    return dict(home=db.execute("SELECT home FROM settings").fetchone()[0],
                people=people, order=list(people), events=events, media=media)


@contextmanager
def source(root, saved, digest):
    path = managed_path(root, digest)
    if path.is_file() or saved is None:
        yield path
    else:
        # Read deferred v2 objects without touching the GTK preview cache.
        with NamedTemporaryFile() as tmp:
            container_v2.extract_media(saved, digest, tmp)
            tmp.flush()
            yield Path(tmp.name)


def extension(header):
    if file_type(header) == "pdf":
        return "pdf"
    for prefix, suffix in ((b'\x89PNG', 'png'), (b'\xff\xd8', 'jpg'), (b'GIF', 'gif'),
                           (b'BM', 'bmp'), (b'RIFF', 'webp')):
        if header.startswith(prefix):
            return suffix
    return "tif"


def write_media(db, data, archive, prefix, root, saved, progress):
    files = {}
    previews = {}
    total = len(data["media"])
    progress(0, total)
    for index, row in enumerate(db.execute("SELECT * FROM media"), 1):
        item = data["media"][row["id"]]
        for digest in filter(None, (row["digest"], row["edited_digest"])):
            with source(root, saved, digest) as path:
                if digest not in files:
                    with path.open("rb") as stream:
                        suffix = extension(stream.read(16))
                        stream.seek(0)
                        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                            raise ValueError(tr("Uszkodzony plik multimedialny."))
                    files[digest] = f"media/{digest}.{suffix}"
                    archive.write(path, prefix + files[digest])
                filename = files[digest]
                item.setdefault("original", filename)
                if digest != (row["edited_digest"] or row["digest"]):
                    continue
                item["file"] = filename
                if digest in previews:
                    item["pages"].append([0, previews[digest]])
                elif filename.endswith(".pdf"):
                    if item["tags"]:
                        from .ui.library import render_pdf_page
                        from .ui.gtk import Poppler

                        pdf = Poppler.Document.new_from_file(path.as_uri(), None)
                        for page in sorted(item["tags"]):
                            preview = f"media/{digest}-{page}.png"
                            png = render_pdf_page(pdf.get_page(page), (1800, 1800))
                            if not png:
                                raise ValueError(tr("Nie można odczytać strony PDF."))
                            archive.writestr(prefix + preview, png)
                            item["pages"].append([page, preview])
                else:
                    if filename.endswith((".tif", ".jpg")):
                        # Match the raw pixel orientation used by the annotation editor.
                        from .ui.gtk import GdkPixbuf

                        pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 2400, 2400, True)
                        if filename.endswith(".tif") or pix.get_option("orientation") not in (None, "1"):
                            filename = f"media/{digest}-preview.png"
                            archive.writestr(prefix + filename, pix.save_to_bufferv("png", [], [])[1])
                    previews[digest] = filename
                    item["pages"].append([0, filename])
        progress(index, total)


def export_zip(root, destination, saved=None, progress=lambda current, total: None):
    destination = Path(destination)
    stem = destination.stem
    if (destination.suffix.lower() != ".zip" or stem in (".", "..") or
            re.search(r'[<>:"/\\|?*\x00-\x1f]|[. ]$', stem) or
            re.match(r"(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", stem)):
        raise ValueError(tr("Wybierz bezpieczną nazwę z rozszerzeniem .zip."))
    prefix = stem + "/"
    uri = (root / "archive.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        data = album(db)
        data["labels"] = list(map(tr, (
            "Osoby", "Media", "Osoba wyróżniona", "Imię, nazwisko lub rok",
            "Nazwisko po ślubie", "Rodzina", "Linia życia", "Otwórz plik",
            "Oryginał", "Strona", "Brak wyników", "Wydarzenia", "Oznaczenia",
        )))
        with NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
            stage = Path(tmp.name)
        try:
            with ZipFile(stage, "w") as archive:
                archive.mkdir(prefix + "media/")
                write_media(db, data, archive, prefix, root, saved, progress)
                template = Path(__file__).with_name("album.html").read_text(encoding="utf-8")
                payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
                html = template.replace("LANGUAGE", get_language()).replace("ALBUM_DATA", payload)
                archive.writestr(prefix + "index.html", html, compress_type=ZIP_DEFLATED)
            stage.replace(destination)
        finally:
            stage.unlink(missing_ok=True)
