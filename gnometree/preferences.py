"""User preferences shared by all documents, stored outside the archive."""

import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .i18n import DEFAULT_LANGUAGE, LANGUAGES, gettext as tr
from .tree import INITIAL_HOURGLASS_DEPTH, INITIAL_ROSETTE_DEPTH, INITIAL_VERTICAL_DEPTH, MAX_ROSETTE_DEPTH


# Each entry defines its default value and, for generation counts, its upper bound.
TREE_OPTIONS = {
    "color_by_sex": (True, None),
    "shade_deceased": (True, None),
    "vertical_depth": (INITIAL_VERTICAL_DEPTH, 20),
    "hourglass_ancestors": (INITIAL_HOURGLASS_DEPTH, 20),
    "hourglass_descendants": (INITIAL_HOURGLASS_DEPTH, 20),
    "ancestor_rings": (INITIAL_ROSETTE_DEPTH, MAX_ROSETTE_DEPTH),
    "descendant_rings": (INITIAL_ROSETTE_DEPTH, 20),
}


def validated(values):
    result = {}
    for key, (default, maximum) in TREE_OPTIONS.items():
        value = values.get(key)
        if type(value) is not type(default) or (maximum is not None and not 0 <= value <= maximum):
            value = default
        result[key] = value
    language = values.get("language")
    result["language"] = language if isinstance(language, str) and language in LANGUAGES else DEFAULT_LANGUAGE
    return result


class Preferences:
    def __init__(self, path=None):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        self.path = Path(path) if path is not None else config / "gnometree" / "preferences.json"
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            values = {}
        except (OSError, ValueError):
            logging.getLogger(__name__).exception(tr("Nie można odczytać ustawień GnomeTree"))
            values = {}
        self.values = validated(values if isinstance(values, dict) else {})

    def save(self, values):
        values = validated(values)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(values, stream, indent=2)
                stream.write("\n")
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.values = values
