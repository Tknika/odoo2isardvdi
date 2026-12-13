"""Paso 1: Odoo -> carpeta del curso + alumnos.csv"""
from __future__ import annotations

import csv
from pathlib import Path

from .config import Config
from .models import CSV_COLUMNS, Student
from .normalize import dni_is_valid, normalize_dni, normalize_name, safe_folder_name
from .odoo_client import OdooClient, m2o_text

CSV_NAME = "alumnos.csv"


def resolve_edition(odoo: OdooClient, cfg: Config, edition: str) -> tuple[int, str]:
    """Acepta el ID numérico (el de la URL) o el nombre exacto de la edición."""
    model = cfg.odoo["edition_model"]
    domain = [("id", "=", int(edition))] if edition.isdigit() else [("name", "=", edition)]
    found = odoo.search_read(model, domain, ["id", "name"])
    if len(found) != 1:
        hint = ", ".join(f"{r['id']}={r['name']}" for r in found) or "ninguna"
        raise LookupError(f"Edición '{edition}' no encontrada de forma única ({hint})")
    return found[0]["id"], found[0]["name"]


def fetch_students(odoo: OdooClient, cfg: Config, edition_id: int,
                   states: list[str] | None = None) -> list[Student]:
    fm = {k: v for k, v in cfg.field_map.items() if v}
    domain = [
        (cfg.odoo["edition_field"], "=", edition_id),
        (cfg.odoo["state_field"], "in", states or [cfg.odoo["state_done"]]),
    ]
    records = odoo.search_read(cfg.odoo["admission_model"], domain, sorted(set(fm.values())))
    students = []
    for r in records:
        get = lambda key: m2o_text(r.get(fm[key])) if key in fm else ""
        surnames = " ".join(p for p in (get("middle_name"), get("last_name")) if p)
        students.append(Student(
            dni=normalize_dni(get("dni")),
            first_name=normalize_name(get("first_name")),
            last_name=normalize_name(surnames, capitalize_first=False),
            email=get("email").strip().lower(),
            mobile=get("mobile").strip(),
            center=get("center").strip(),
            application_date=get("application_date"),
            edition=get("edition"),
        ))
    return students


def validate(students: list[Student]) -> list[str]:
    problems, seen = [], set()
    for s in students:
        if not s.dni:
            problems.append(f"{s.full_name}: sin DNI")
        elif not dni_is_valid(s.dni):
            problems.append(f"{s.full_name}: DNI/NIE con formato o letra incorrecta ({s.dni})")
        if s.dni in seen:
            problems.append(f"{s.full_name}: DNI duplicado ({s.dni})")
        seen.add(s.dni)
        if not s.email:
            problems.append(f"{s.full_name}: sin email")
    return problems


def write_csv(students: list[Student], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / CSV_NAME
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(s.to_row() for s in sorted(students, key=lambda s: s.last_name))
    path.chmod(0o600)  # datos personales
    return path


def read_csv(path: Path) -> list[Student]:
    with path.open(newline="", encoding="utf-8") as f:
        return [Student.from_row(r) for r in csv.DictReader(f)]


def diagnose_empty(odoo: OdooClient, cfg: Config, edition_id: int) -> None:
    """Explica por qué no se ha encontrado ninguna solicitud. Solo muestra
    recuentos y nombres de campos: ningún dato personal."""
    o = cfg.odoo
    adm, state_f = o["admission_model"], o["state_field"]
    fields = odoo.fields_get(adm, o.get("lang"))
    print(f"\n🔎 Diagnóstico: 0 solicitudes con {o['edition_field']} = {edition_id} "
          f"y {state_f} = '{o['state_done']}'")

    print(f"\n  Valores posibles de '{state_f}' (técnico -> en pantalla):")
    for key, label in fields.get(state_f, {}).get("selection") or []:
        print(f"     {key:15} {label}")

    def by_state(domain):
        counts: dict[str, int] = {}
        for r in odoo.search_read(adm, domain, [state_f]):
            counts[r[state_f]] = counts.get(r[state_f], 0) + 1
        return counts

    print(f"\n  Solicitudes por estado con {o['edition_field']} = {edition_id}: "
          f"{by_state([(o['edition_field'], '=', edition_id)]) or 'ninguna'}")

    # ¿Hay otros caminos de op.admission a la edición?
    print("\n  Otros caminos posibles hacia la edición:")
    for name, meta in sorted(fields.items()):
        if meta["type"] != "many2one" or name == o["edition_field"]:
            continue
        if meta.get("relation") == o["edition_model"]:
            print(f"     {name}: {by_state([(name, '=', edition_id)]) or 'ninguna'}")
            continue
        try:  # un salto intermedio, p. ej. register_id.batch_id
            sub = odoo.fields_get(meta["relation"])
        except Exception:
            continue
        for sub_name, sub_meta in sub.items():
            if sub_meta["type"] == "many2one" and sub_meta.get("relation") == o["edition_model"]:
                path = f"{name}.{sub_name}"
                print(f"     {path}: {by_state([(path, '=', edition_id)]) or 'ninguna'}")


def fetch_edition(odoo: OdooClient, cfg: Config, edition: str,
                  states: list[str] | None = None) -> tuple[str, list[Student]]:
    """Descarga los alumnos de la edición sin escribir nada. Si no hay ninguna
    solicitud, enseña el diagnóstico y lanza LookupError."""
    edition_id, edition_name = resolve_edition(odoo, cfg, edition)
    students = fetch_students(odoo, cfg, edition_id, states)
    if not students:
        diagnose_empty(odoo, cfg, edition_id)
        raise LookupError(f"Ninguna solicitud encontrada para '{edition_name}': no se escribe el CSV")
    return edition_name, students


def save_edition(students: list[Student], edition_name: str, base_dir: Path) -> Path:
    return write_csv(students, base_dir / safe_folder_name(edition_name))


def export_edition(odoo: OdooClient, cfg: Config, edition: str, base_dir: Path,
                   states: list[str] | None = None) -> tuple[Path, str, list[str]]:
    edition_name, students = fetch_edition(odoo, cfg, edition, states)
    return save_edition(students, edition_name, base_dir), edition_name, validate(students)
