"""Process-wide UI language with catalogs bundled alongside the application."""

import json
from functools import cache
from importlib.resources import files

DEFAULT_LANGUAGE = "pl"
LANGUAGES = {"pl": "Polski", "en": "English"}
_current_language = DEFAULT_LANGUAGE
PLURAL_INDEX = {"en": lambda count: int(count != 1)}


@cache
def catalog(language):
    if language == DEFAULT_LANGUAGE:
        return {}
    resource = files("gnometree").joinpath("locales", f"{language}.json")
    return json.loads(resource.read_text(encoding="utf-8"))


def set_language(language):
    global _current_language
    _current_language = language if language in LANGUAGES else DEFAULT_LANGUAGE


def get_language():
    return _current_language


def gettext(message):
    return catalog(_current_language).get(message, message)


def ngettext(message, count):
    forms = catalog(_current_language).get(message)
    if forms is None:
        return message
    return forms[PLURAL_INDEX[_current_language](count)]
