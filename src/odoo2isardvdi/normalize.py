"""Reglas de normalización: nombres, DNI y nombre corto del grupo."""
from __future__ import annotations

import re
import unicodedata

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_NIE_PREFIX = {"x": "0", "y": "1", "z": "2"}


def normalize_dni(raw: str) -> str:
    """'12.345.678-Z ' -> '12345678z'. También admite NIE (X1234567L)."""
    return re.sub(r"[^0-9a-zA-Z]", "", raw or "").lower()


def dni_is_valid(dni: str) -> bool:
    """Comprueba la letra de control de DNI/NIE (ya normalizado)."""
    m = re.fullmatch(r"([xyz]?)(\d{7,8})([a-z])", dni)
    if not m:
        return False
    prefix, digits, letter = m.groups()
    number = int(_NIE_PREFIX.get(prefix, "") + digits)
    return _DNI_LETTERS[number % 23].lower() == letter


def _cap_word(word: str) -> str:
    # Capitaliza también tras guion o apóstrofo: "jose-mari" -> "Jose-Mari"
    return re.sub(r"(^|[-'’])(\w)", lambda m: m.group(1) + m.group(2).upper(), word.lower())


# Partículas que van en minúscula dentro de un nombre: "María del Carmen",
# "Ana de la Fuente", "Ortega y Gasset", "Puig i Cadafalch".
PARTICLES = {"de", "del", "la", "las", "los", "y", "i", "e", "da", "das", "do", "dos",
             "van", "von", "der", "di"}


def normalize_name(raw: str, capitalize_first: bool = True) -> str:
    """'aINHOA  ETXEBERRIA alkorta' -> 'Ainhoa Etxeberria Alkorta'.
    Las partículas van en minúscula salvo la primera palabra si capitalize_first
    (nombre de pila). Para apellidos se usa capitalize_first=False, porque en el
    nombre completo nunca van en primera posición: 'Ana de la Fuente Ruiz'."""
    words = (raw or "").split()
    out = []
    for i, w in enumerate(words):
        is_last = i == len(words) - 1
        if w.lower() in PARTICLES and not is_last and (i > 0 or not capitalize_first):
            out.append(w.lower())
        else:
            out.append(_cap_word(w))
    return " ".join(out)


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def suggest_group_name(edition_name: str, max_length: int = 15) -> str:
    """Propone un nombre corto: 'Docker oinarriak 2027-03' -> '27-03-docker'
    (truncado por palabras completas a max_length). Siempre se confirma con el usuario."""
    m = re.search(r"(\d{4})[-/](\d{1,2})\s*$", edition_name)
    prefix, base = "", edition_name
    if m:
        prefix = f"{m.group(1)[2:]}-{int(m.group(2)):02d}"
        base = edition_name[: m.start()]
    parts = [p for p in [prefix, *_slug(base).split("-")] if p]
    name = ""
    for p in parts:
        candidate = f"{name}-{p}" if name else p
        if len(candidate) > max_length:
            break
        name = candidate
    return name


def safe_folder_name(edition_name: str) -> str:
    """Nombre de carpeta seguro conservando el nombre legible de la edición."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", edition_name).strip(" .")
