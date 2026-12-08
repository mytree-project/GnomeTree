import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path


EVENT_MEDIA_CANDIDATES = (
    "SELECT DISTINCT pm.media_id, ep.event_id FROM person_media pm "
    "JOIN event_participant ep USING (person_id)"
)


def managed_path(root, digest):
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Nieprawidłowy identyfikator pliku w archiwum.")
    return root / "media" / digest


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
    raise ValueError("Wybierz obraz PNG, JPEG, GIF, TIFF, BMP, WebP lub dokument PDF.")


class Library:
    def __init__(self, store):
        self.s = store

    def import_file(self, source):
        source = Path(source)
        folder = self.s.root / "media"
        stage = None
        try:
            with source.open("rb") as src, tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                stage = Path(tmp.name)
                kind = file_type(src.read(16))
                src.seek(0)
                shutil.copyfileobj(src, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
            # NTFS may reject rename or unlink while any handle is open.
            with stage.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            path = managed_path(self.s.root, digest)
            with self.s.atomic():
                if not path.exists():
                    stage.replace(path)
                    self.s.on_rollback(lambda: path.unlink(missing_ok=True))
                self.s.db.execute(
                    "INSERT OR IGNORE INTO media(name,digest,type) VALUES(?,?,?)",
                    (source.name, digest, kind),
                )
                return self.s.one("SELECT id FROM media WHERE digest=?", (digest,))[0]
        finally:
            if stage is not None:
                stage.unlink(missing_ok=True)

    def item(self, mid):
        return self.s.one("SELECT * FROM media WHERE id=?", (mid,))

    def path(self, mid):
        return managed_path(self.s.root, self.item(mid)["digest"])

    def rename(self, mid, name):
        name = name.strip()
        if not name:
            raise ValueError("Podaj nazwę medium.")
        updated = self.s.db.execute("UPDATE media SET name=? WHERE id=?", (name, mid))
        if not updated.rowcount:
            raise ValueError("Wybrane medium już nie istnieje.")
        return name

    def items(self, query="", kind=None, unassigned=False, *, event_id=None):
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
            raise ValueError("Nieznany rodzaj powiązania.")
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
                raise ValueError("Najpierw powiąż medium z uczestnikiem tego wydarzenia.")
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
                    raise ValueError("Zdjęcie profilowe musi być obrazem.")
                self.assign(mid, "person", pid)
            if crop is None and self.s.person(pid)["portrait"] == mid:
                return
            x, y, zoom = crop or (0.5, 0.5, 1)
            self.s.db.execute(
                "UPDATE person SET portrait=?,crop_x=?,crop_y=?,crop_zoom=? WHERE id=?",
                (mid, x, y, zoom, pid),
            )

    def annotate(self, mid, pid, rect, aid=None):
        if self.item(mid)["type"] != "image":
            raise ValueError("Oznaczenia są dostępne na obrazach.")
        with self.s.atomic():
            self.assign(mid, "person", pid)
            if aid is None:
                return self.s.db.execute(
                    "INSERT INTO annotation(media_id,person_id,x,y,w,h) VALUES(?,?,?,?,?,?)",
                    (mid, pid, *rect),
                ).lastrowid
            self.s.db.execute(
                "UPDATE annotation SET person_id=?,x=?,y=?,w=?,h=? WHERE media_id=? AND id=?",
                (pid, *rect, mid, aid),
            )
            return aid

    def remove(self, mid):
        path = self.path(mid)

        def remove_unreferenced_file():
            if not self.s.one("SELECT 1 FROM media WHERE digest=?", (path.name,)):
                path.unlink(missing_ok=True)

        with self.s.atomic():
            self.s.db.execute("DELETE FROM media WHERE id=?", (mid,))
            self.s.after_commit(remove_unreferenced_file)
