"""CLI: odoo2isardvdi {credentials,search,export,sync,run} (+ discover, de mantenimiento).
Sin parámetros: modo interactivo (buscar, elegir, revisar y aplicar)."""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from . import credentials
from .config import load_config
from .exporter import CSV_NAME, export_edition, fetch_edition, read_csv, save_edition, validate
from .normalize import suggest_group_name
from .syncer import EmailPolicy, Syncer, append_passwords, write_report

PROJECT_ROOT = Path.cwd()


def _odoo(cfg):
    from .odoo_client import OdooClient
    o = cfg.odoo
    return OdooClient(o["url"], o.get("db", ""), o["username"], credentials.get_secret("odoo_password"))


def _isard(cfg):
    from .isard_client import IsardClient
    i = cfg.isard
    return IsardClient(i["url"], credentials.get_secret("isard_api_key"), i.get("verify_tls", True))


def find_editions(odoo, cfg, text: str) -> list[tuple[dict, str]]:
    """Ediciones cuyo nombre contiene `text`, con sus solicitudes por estado ('done:12  draft:3')."""
    o = cfg.odoo
    editions = odoo.search_read(o["edition_model"], [("name", "ilike", text)], ["id", "name"],
                                order="id desc")
    counts: dict[int, dict[str, int]] = {e["id"]: {} for e in editions}
    if counts:
        for r in odoo.search_read(o["admission_model"], [(o["edition_field"], "in", list(counts))],
                                  [o["edition_field"], o["state_field"]]):
            c = counts[r[o["edition_field"]][0]]
            c[r[o["state_field"]]] = c.get(r[o["state_field"]], 0) + 1
    return [(e, "  ".join(f"{k}:{v}" for k, v in sorted(counts[e["id"]].items())) or "—")
            for e in editions]


def print_editions(rows: list[tuple[dict, str]], numbered: bool = False) -> None:
    num = lambda i: f"{i:>3}) " if numbered else ""
    print(f"{' ' * 5 if numbered else ''}{'ID':>6}  {'Edición':50} Solicitudes por estado")
    for i, (e, states) in enumerate(rows, 1):
        print(f"{num(i)}{e['id']:>6}  {e['name'][:50]:50} {states}")


def cmd_search(args, cfg):
    """Busca ediciones por nombre y muestra cuántas solicitudes tiene cada una por estado."""
    rows = find_editions(_odoo(cfg), cfg, args.text)
    if not rows:
        print(f"Ninguna edición contiene '{args.text}'")
        return 1
    print_editions(rows)
    return 0


def cmd_discover(args, cfg):
    """Configuración/depuración: lista los campos de las solicitudes."""
    odoo = _odoo(cfg)
    print(f"✔ Conectado a Odoo (base de datos: {odoo.db})\n")
    print(f"== Campos de {cfg.odoo['admission_model']} (nombre técnico, tipo, etiqueta):")
    fields = odoo.fields_get(cfg.odoo["admission_model"], cfg.odoo.get("lang"))
    for name, meta in sorted(fields.items()):
        rel = f" -> {meta['relation']}" if meta.get("relation") else ""
        print(f"   {name:35} {meta['type']:10} {meta['string']}{rel}")


def _choose_group(edition_name: str, cfg, given: str | None) -> str:
    max_len = cfg.isard.get("group_name_max_length", 15)
    name = given or suggest_group_name(edition_name, max_len)
    if not given:
        typed = input(f"Nombre del grupo en Isard [{name}]: ").strip()
        name = typed or name
    if len(name) > max_len:
        sys.exit(f"El nombre '{name}' supera {max_len} caracteres")
    return name


def cmd_export(args, cfg):
    states = args.state.split(",") if args.state else None
    if states:
        print(f"⚠ Usando estado(s) {states} en lugar de '{cfg.odoo['state_done']}' (solo esta ejecución)")
    csv_path, edition_name, problems = export_edition(_odoo(cfg), cfg, args.edition, PROJECT_ROOT, states)
    print(f"✔ {csv_path}")
    for p in problems:
        print(f"  ⚠ {p}")
    return csv_path, edition_name


RANDOM_PASSWORDS_WARNING = (
    "⚠ A cada usuario NUEVO se le generará una contraseña aleatoria, que se guardará en\n"
    "  contrasenas.csv (en la carpeta del curso) y que tendrás que enviarle tú. Los\n"
    "  usuarios que ya existen no se ven afectados.")


def _confirm(question: str, assume_yes: bool = False) -> bool:
    if assume_yes:
        return True
    return input(f"{question} [s/N]: ").strip().lower() in ("s", "si", "sí")


def _ask_password_mode(args) -> tuple[bool, str | None]:
    """Devuelve (continuar, contraseña común). Se llama antes de descargar o tocar nada."""
    if args.password_prompt:
        if not args.apply:
            print("(--password-prompt: la contraseña común se pedirá al usar --apply)\n")
            return True, None
        return True, getpass.getpass("Contraseña común para los usuarios NUEVOS: ")
    print("No se ha usado --password-prompt.\n" + RANDOM_PASSWORDS_WARNING)
    if args.apply and not _confirm("¿Continuar?", args.yes):
        print("Cancelado. No se ha descargado ni modificado nada.")
        return False, None
    print()
    return True, None


def _sync_students(cfg, students, edition_name: str, folder: Path, group: str, *, apply: bool,
                   assume_yes: bool, email_policy: EmailPolicy, password: str | None) -> int:
    """Calcula el plan (solo lee Isard), lo enseña y, si se aplica y se confirma, lo ejecuta."""
    syncer = Syncer(_isard(cfg), cfg.isard, group, email_policy=email_policy, fixed_password=password)
    print(f"Plan para {len(students)} alumnos de '{edition_name}' -> grupo '{group}' "
          "(de momento solo se lee Isard):")
    plan = syncer.plan(students, edition_name)
    print("\n" + plan.summary(group))
    if not apply:
        print("\nNo se ha modificado nada en Isard. Para aplicar los cambios, repite con --apply.")
        return 0
    if plan.has_changes and not _confirm("\n¿Aplicar estos cambios en Isard?", assume_yes):
        print("Cancelado: no se ha modificado nada en Isard.")
        return 1
    print("\nAplicando cambios en Isard..." if plan.has_changes
          else "\nNo se modifica nada; solo se comprueban los miembros del grupo.")
    syncer.apply(plan)
    print(f"\nInforme: {write_report(plan, folder)}")
    if pw_file := append_passwords(plan, folder):
        print(f"Contraseñas de los usuarios nuevos: {pw_file}")
    ok = plan.group_members == plan.expected_members
    print(f"{'✔' if ok else '✘'} Miembros del grupo en Isard: {plan.group_members} | "
          f"esperados: {plan.expected_members} | filas del CSV: {len(students)}")
    return 0 if ok else 2


def cmd_sync(args, cfg, csv_path: Path | None = None, edition_name: str | None = None,
             password_mode: tuple[bool, str | None] | None = None):
    proceed, password = password_mode or _ask_password_mode(args)
    if not proceed:
        return 1
    csv_path = csv_path or Path(args.csv)
    if csv_path.is_dir():
        csv_path = csv_path / CSV_NAME
    students = read_csv(csv_path)
    edition_name = edition_name or (students[0].edition if students else csv_path.parent.name)
    group = _choose_group(edition_name, cfg, args.group)
    return _sync_students(cfg, students, edition_name, csv_path.parent, group, apply=args.apply,
                          assume_yes=args.yes, email_policy=EmailPolicy(args.on_email_mismatch),
                          password=password)


def cmd_run(args, cfg):
    password_mode = _ask_password_mode(args)  # antes de descargar nada de Odoo
    if not password_mode[0]:
        return 1
    csv_path, edition_name = cmd_export(args, cfg)
    return cmd_sync(args, cfg, csv_path, edition_name, password_mode)


def _preview(edition_name: str, students) -> None:
    print(f"\nEdición: {edition_name}\nAlumnos admitidos: {len(students)}")
    for s in sorted(students, key=lambda s: s.last_name):
        print(f"   {s.full_name}")
    if problems := validate(students):
        print("Avisos:")
        for p in problems:
            print(f"  ⚠ {p}")


def _ask_number(n: int) -> int | None:
    while True:
        a = input(f"Número de la edición (1-{n}, vacío = cancelar): ").strip()
        if not a:
            return None
        if a.isdigit() and 1 <= int(a) <= n:
            return int(a) - 1


def _ask_password_interactive() -> str | None:
    a = input("Contraseña de los usuarios NUEVOS: [a]leatoria para cada uno / "
              "[c]omún para todos [a]: ").strip().lower()
    if a == "c":
        while not (pw := getpass.getpass("Contraseña común para los usuarios NUEVOS: ")):
            pass
        return pw
    print(RANDOM_PASSWORDS_WARNING)
    return None


def cmd_interactive(cfg) -> int:
    """Buscar -> elegir -> vista previa -> alumnos.csv -> plan contra Isard -> aplicar.
    Hasta la última pregunta no se modifica nada en Isard."""
    print("Modo interactivo. Puedes cancelar en cualquier momento con Ctrl+C: hasta la última\n"
          "pregunta no se modifica nada en Isard.\n")
    odoo = _odoo(cfg)
    while not (text := input("Curso a buscar (parte del nombre): ").strip()):
        pass
    rows = find_editions(odoo, cfg, text)
    if not rows:
        print(f"Ninguna edición contiene '{text}'")
        return 1
    print_editions(rows, numbered=True)
    if (i := _ask_number(len(rows))) is None:
        print("Cancelado. No se ha modificado nada.")
        return 1
    # Si no hay admitidos, fetch_edition enseña el diagnóstico y lanza LookupError
    edition_name, students = fetch_edition(odoo, cfg, str(rows[i][0]["id"]))
    _preview(edition_name, students)
    if not _confirm("\n¿Guardar estos datos en alumnos.csv?"):
        print("Cancelado. No se ha escrito ni modificado nada.")
        return 1
    csv_path = save_edition(students, edition_name, PROJECT_ROOT)
    print(f"✔ {csv_path}\n")
    group = _choose_group(edition_name, cfg, None)
    password = _ask_password_interactive()
    print()
    return _sync_students(cfg, students, edition_name, csv_path.parent, group, apply=True,
                          assume_yes=False, email_policy=EmailPolicy.ASK, password=password)


def main(argv=None):
    p = argparse.ArgumentParser(prog="odoo2isardvdi")
    p.add_argument("-c", "--config", default="config.toml")
    # `discover` existe pero no se anuncia: es una herramienta de mantenimiento (ver README)
    # Sin subcomando: modo interactivo
    sub = p.add_subparsers(dest="cmd", metavar="{credentials,search,export,sync,run}")

    c = sub.add_parser("credentials", help="Guardar secretos en el llavero del sistema")
    c.add_argument("which", nargs="?", choices=["odoo", "isard"], help="solo uno de los dos")
    se = sub.add_parser("search", help="Odoo: buscar ediciones por nombre (ID y solicitudes por estado)")
    se.add_argument("text", help="Parte del nombre de la edición")
    sub.add_parser("discover")  # mantenimiento: lista los campos de las solicitudes de Odoo

    sync_opts = argparse.ArgumentParser(add_help=False)
    sync_opts.add_argument("--group", help="Nombre del grupo en Isard (si no, se propone)")
    sync_opts.add_argument("--apply", action="store_true",
                           help="Aplicar los cambios en Isard (antes se enseña el resumen y se pide "
                                "confirmación). Sin esto solo se enseña lo que se haría")
    sync_opts.add_argument("--yes", action="store_true",
                           help="Con --apply, no pedir confirmaciones (para automatizar)")
    sync_opts.add_argument("--on-email-mismatch", choices=[e.value for e in EmailPolicy], default="ask")
    sync_opts.add_argument("--password-prompt", action="store_true",
                           help="Pedir una contraseña común para los nuevos (si no, una aleatoria por usuario)")

    export_opts = argparse.ArgumentParser(add_help=False)
    export_opts.add_argument("--state", help="Estado(s) de la solicitud a exportar, separados por comas "
                                             "(por defecto el de config.toml, 'done'). Ej.: --state draft")

    e = sub.add_parser("export", parents=[export_opts], help="Odoo -> carpeta/alumnos.csv")
    e.add_argument("edition", help="ID (el número id= de la URL de Odoo) o nombre exacto de la edición")
    s = sub.add_parser("sync", parents=[sync_opts], help="alumnos.csv -> IsardVDI")
    s.add_argument("csv", help="Ruta al CSV o a la carpeta del curso")
    r = sub.add_parser("run", parents=[sync_opts, export_opts], help="export + sync")
    r.add_argument("edition")

    args = p.parse_args(argv)
    if args.cmd == "credentials":
        return credentials.prompt_and_store(args.which)
    cfg = load_config(args.config)
    handler = {"search": cmd_search, "discover": cmd_discover, "export": cmd_export,
               "sync": cmd_sync, "run": cmd_run}.get(args.cmd)
    try:
        rc = handler(args, cfg) if handler else cmd_interactive(cfg)
    except (LookupError, ValueError, PermissionError) as e:
        print(f"\n✘ {e}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nInterrumpido.", file=sys.stderr)
        return 130
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    sys.exit(main())
