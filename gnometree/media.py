from collections import Counter
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from .database import sync_directory
from .i18n import gettext as tr


MEDIA_DIGESTS = (
    "SELECT digest FROM media UNION SELECT edited_digest FROM media WHERE edited_digest IS NOT NULL"
)


EVENT_MEDIA_CANDIDATES = (
    "SELECT DISTINCT pm.media_id, ep.event_id FROM person_media pm "
    "JOIN event_participant ep USING (person_id)"
)


def managed_path(root, digest):
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError(tr("Nieprawidłowy identyfikator pliku w archiwum."))
    return root / "media" / digest


# Worker jobs acquire and release these on the GTK thread.
media_in_use = Counter()


def submit_media_job(executor, fn, path, *args):
    media_in_use[path] += 1
    try:
        return executor.submit(fn, path, *args)
    except BaseException:
        release_media_job(path)
        raise


def release_media_job(path):
    media_in_use[path] -= 1
    if not media_in_use[path]:
        del media_in_use[path]


def resolve_media(store, digest):
    path = managed_path(store.root, digest)
    if not path.is_file() and store.materialize_media is not None:
        return store.materialize_media(digest)
    return path


def file_type(header):
    if header.startswith(b"%PDF-"):
        return "pdf"
    if (
        header.startswith(
            (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"II*\0", b"MM\0*", b"BM")
        )
        or header[:4] == b"RIFF"
        and header[8:12] == b"WEBP"
    ):
        return "image"
    raise ValueError(tr("Wybierz obraz PNG, JPEG, GIF, TIFF, BMP, WebP lub dokument PDF."))


class Library:
    def __init__(self, store):
        self.s = store

    def import_file(self, source):
        source = Path(source)
        folder = self.s.root / "media"
        with source.open("rb") as src, tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            stage = Path(tmp.name)
            try:
                kind = file_type(src.read(16))
                src.seek(0)
                shutil.copyfileobj(src, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
                with stage.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                path = managed_path(self.s.root, digest)
                with self.s.atomic():
                    self._install(stage, path)
                    self.s.db.execute(
                        "INSERT OR IGNORE INTO media(name,digest,type) VALUES(?,?,?)",
                        (source.name, digest, kind),
                    )
                    return self.s.one("SELECT id FROM media WHERE digest=?", (digest,))[0]
            finally:
                stage.unlink(missing_ok=True)

    def item(self, mid):
        return self.s.one("SELECT * FROM media WHERE id=?", (mid,))

    def path(self, mid):
        item = self.item(mid)
        return resolve_media(self.s, item["edited_digest"] or item["digest"])

    def _install(self, stage, path):
        if not path.exists():
            stage.replace(path)
            self.s.on_rollback(lambda: path.unlink(missing_ok=True))
            sync_directory(path.parent)

    def _forget(self, digest):
        if digest is None:
            return

        def remove_unreferenced_file():
            if not self.s.one(
                "SELECT 1 FROM media WHERE digest=? OR edited_digest=?", (digest, digest)
            ):
                path = managed_path(self.s.root, digest)
                path.unlink(missing_ok=True)
                shutil.rmtree(path.parent / ".thumbnails" / digest, ignore_errors=True)

        self.s.after_commit(remove_unreferenced_file)

    def save_image_edit(self, mid, png, size, new_size, transform):
        item = self.item(mid)
        if item is None or item["type"] != "image":
            raise ValueError(tr("Edycja obrazu jest dostępna tylko dla zdjęć i grafik."))
        digest = hashlib.sha256(png).hexdigest()
        path = managed_path(self.s.root, digest)
        with self.s.atomic():
            if not path.exists():
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                    stage = Path(tmp.name)
                    try:
                        tmp.write(png)
                        tmp.flush()
                        os.fsync(tmp.fileno())
                        self._install(stage, path)
                    finally:
                        stage.unlink(missing_ok=True)
            self.s.db.execute("UPDATE media SET edited_digest=? WHERE id=?", (digest, mid))
            self._transform_regions(mid, size, new_size, transform)
            self._forget(item["edited_digest"])

    def _transform_regions(self, mid, size, new_size, transform):
        width, height = size
        new_width, new_height = new_size
        for aid, x, y, w, h in self.s.rows(
            "SELECT id,x,y,w,h FROM annotation WHERE media_id=?", (mid,)
        ):
            left, top, right, bottom = transform(
                x * width, y * height, (x + w) * width, (y + h) * height
            )
            left, top = max(0, left), max(0, top)
            right, bottom = min(new_width, right), min(new_height, bottom)
            if right <= left or bottom <= top:
                self.s.db.execute("DELETE FROM annotation WHERE id=?", (aid,))
                continue
            self.s.db.execute(
                "UPDATE annotation SET x=?,y=?,w=?,h=? WHERE id=?",
                (left / new_width, top / new_height,
                 (right - left) / new_width, (bottom - top) / new_height, aid),
            )
        for pid, x, y, zoom in self.s.rows(
            "SELECT id,crop_x,crop_y,crop_zoom FROM person WHERE portrait=?", (mid,)
        ):
            side = min(size) / zoom
            left, top = (width - side) * x, (height - side) * y
            left, top, right, bottom = transform(left, top, left + side, top + side)
            new_side = min(side, *new_size)
            span_x, span_y = new_width - new_side, new_height - new_side
            center_x, center_y = (left + right) / 2, (top + bottom) / 2
            x = max(0, min(1, (center_x - new_side / 2) / span_x)) if span_x else 0.5
            y = max(0, min(1, (center_y - new_side / 2) / span_y)) if span_y else 0.5
            self.s.db.execute(
                "UPDATE person SET crop_x=?,crop_y=?,crop_zoom=? WHERE id=?",
                (x, y, min(new_size) / new_side, pid),
            )

    def rename(self, mid, name):
        name = name.strip()
        if not name:
            raise ValueError(tr("Podaj nazwę medium."))
        updated = self.s.db.execute("UPDATE media SET name=? WHERE id=?", (name, mid))
        if not updated.rowcount:
            raise ValueError(tr("Wybrane medium już nie istnieje."))
        return name

    def save_document(self, mid, is_document, text):
        updated = self.s.db.execute(
            "UPDATE media SET is_document=?, document_text=? WHERE id=?", (is_document, text, mid)
        )
        if not updated.rowcount:
            raise ValueError(tr("Wybrane medium już nie istnieje."))

    def items(self, query="", kind=None, unassigned=False, *, event_id=None, is_document=None):
        rows = self.s.rows(
            "SELECT m.*, NOT EXISTS(SELECT 1 FROM person_media WHERE media_id=m.id) "
            "AND NOT EXISTS(SELECT 1 FROM event_media WHERE media_id=m.id) AS unused "
            "FROM media m WHERE ? IS NULL OR EXISTS ("
            f"{EVENT_MEDIA_CANDIDATES} WHERE pm.media_id=m.id AND ep.event_id=?"
            ") ORDER BY id DESC",
            (event_id, event_id),
        )
        return [
            r
            for r in rows
            if query.casefold() in r["name"].casefold()
            and (not kind or r["type"] == kind)
            and (is_document is None or r["is_document"] == is_document)
            and (not unassigned or r["unused"])
        ]

    def eligible_events(self, mid):
        return [
            eid for _, eid in self.s.rows(
                f"{EVENT_MEDIA_CANDIDATES} WHERE pm.media_id=? ORDER BY ep.event_id DESC", (mid,)
            )
        ]

    def assign(self, mid, entity, target, add=True):
        if entity not in ("person", "event"):
            raise ValueError(tr("Nieznany rodzaj powiązania."))
        if entity == "event" and add:
            keys = (mid, target)
            inserted = self.s.db.execute(
                "INSERT OR IGNORE INTO event_media(media_id,event_id) "
                f"{EVENT_MEDIA_CANDIDATES} WHERE pm.media_id=? AND ep.event_id=?",
                keys,
            )
            if not inserted.rowcount and not self.s.one(
                "SELECT 1 FROM event_media WHERE media_id=? AND event_id=?", keys
            ):
                raise ValueError(tr("Najpierw powiąż medium z uczestnikiem tego wydarzenia."))
            return
        table, col = entity + "_media", entity + "_id"
        sql = (
            f"INSERT OR IGNORE INTO {table}(media_id,{col}) VALUES(?,?)"
            if add
            else f"DELETE FROM {table} WHERE media_id=? AND {col}=?"
        )
        self.s.db.execute(sql, (mid, target))

    def portrait(self, pid, mid, crop=None):
        with self.s.atomic():
            if mid is not None:
                if self.item(mid)["type"] != "image":
                    raise ValueError(tr("Zdjęcie profilowe musi być obrazem."))
                self.assign(mid, "person", pid)
            if crop is None and self.s.person(pid)["portrait"] == mid:
                return
            x, y, zoom = crop or (0.5, 0.5, 1)
            self.s.db.execute(
                "UPDATE person SET portrait=?,crop_x=?,crop_y=?,crop_zoom=? WHERE id=?",
                (mid, x, y, zoom, pid),
            )

    def annotate(self, mid, pid, rect, aid=None, *, page=0):
        if type(page) is not int or page < 0 or (page and self.item(mid)["type"] != "pdf"):
            raise ValueError(tr("Nieprawidłowa strona oznaczenia."))
        with self.s.atomic():
            self.assign(mid, "person", pid)
            if aid is None:
                return self.s.db.execute(
                    "INSERT INTO annotation(media_id,person_id,x,y,w,h,page) VALUES(?,?,?,?,?,?,?)",
                    (mid, pid, *rect, page),
                ).lastrowid
            self.s.db.execute(
                "UPDATE annotation SET person_id=?,x=?,y=?,w=?,h=?,page=? WHERE media_id=? AND id=?",
                (pid, *rect, page, mid, aid),
            )
            return aid

    def remove(self, mid):
        item = self.item(mid)
        with self.s.atomic():
            self.s.db.execute("DELETE FROM media WHERE id=?", (mid,))
            self._forget(item["digest"])
            self._forget(item["edited_digest"])
