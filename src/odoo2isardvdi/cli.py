"""CLI: odoo2isardvdi {credentials,search,export,sync,run} (+ discover, de mantenimiento)"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from . import credentials
from .config import load_config
from .exporter import CSV_NAME, export_edition, read_csv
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


def cmd_search(args, cfg):
    """Busca ediciones por nombre y muestra cuántas solicitudes tiene cada una por estado."""
    o = cfg.odoo
    odoo = _odoo(cfg)
    editions = odoo.search_read(o["edition_model"], [("name", "ilike", args.text)], ["id", "name"],
                                order="id desc")
    if not editions:
        print(f"Ninguna edición contiene '{args.text}'")
        return 1
    counts: dict[int, dict[str, int]] = {e["id"]: {} for e in editions}
    for r in odoo.search_read(o["admission_model"], [(o["edition_field"], "in", list(counts))],
                              [o["edition_field"], o["state_field"]]):
        c = counts[r[o["edition_field"]][0]]
        c[r[o["state_field"]]] = c.get(r[o["state_field"]], 0) + 1
    print(f"{'ID':>6}  {'Edición':50} Solicitudes por estado")
    for e in editions:
        states = "  ".join(f"{k}:{v}" for k, v in sorted(counts[e["id"]].items())) or "—"
        print(f"{e['id']:>6}  {e['name'][:50]:50} {states}")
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


def _ask_password_mode(args) -> tuple[bool, str | None]:
    """Devuelve (continuar, contraseña común). Se llama antes de tocar nada."""
    if args.password_prompt:
        return True, getpass.getpass("Contraseña común para los usuarios NUEVOS: ")
    print("⚠ No se ha usado --password-prompt: a cada usuario NUEVO se le generará una contraseña\n"
          "  aleatoria, que se guardará en contrasenas.csv (en la carpeta del curso) y que\n"
          "  tendrás que enviarle tú. Los usuarios que ya existen no se ven afectados.")
    if not args.dry_run and input("¿Continuar? [s/N]: ").strip().lower() not in ("s", "si", "sí"):
        print("Cancelado. No se ha descargado ni modificado nada.")
        return False, None
    print()
    return True, None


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
    syncer = Syncer(_isard(cfg), cfg.isard, group, dry_run=args.dry_run,
                    email_policy=EmailPolicy(args.on_email_mismatch), fixed_password=password)
    print(f"Sincronizando {len(students)} alumnos de '{edition_name}' -> grupo '{group}'"
          + (" [DRY-RUN: no se modifica nada]" if args.dry_run else ""))
    result = syncer.sync(students, edition_name)
    if args.dry_run:
        return 0
    print(f"\nInforme: {write_report(result, csv_path.parent)}")
    if pw_file := append_passwords(result, csv_path.parent):
        print(f"Contraseñas de los usuarios nuevos: {pw_file}")
    ok = result.group_members == result.expected_members
    print(f"{'✔' if ok else '✘'} Miembros del grupo en Isard: {result.group_members} | "
          f"esperados: {result.expected_members} | filas del CSV: {len(students)}")
    return 0 if ok else 2


def cmd_run(args, cfg):
    password_mode = _ask_password_mode(args)  # antes de descargar nada de Odoo
    if not password_mode[0]:
        return 1
    csv_path, edition_name = cmd_export(args, cfg)
    return cmd_sync(args, cfg, csv_path, edition_name, password_mode)


def main(argv=None):
    p = argparse.ArgumentParser(prog="odoo2isardvdi")
    p.add_argument("-c", "--config", default="config.toml")
    # `discover` existe pero no se anuncia: es una herramienta de mantenimiento (ver README)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="{credentials,search,export,sync,run}")

    c = sub.add_parser("credentials", help="Guardar secretos en el llavero del sistema")
    c.add_argument("which", nargs="?", choices=["odoo", "isard"], help="solo uno de los dos")
    se = sub.add_parser("search", help="Odoo: buscar ediciones por nombre (ID y solicitudes por estado)")
    se.add_argument("text", help="Parte del nombre de la edición")
    sub.add_parser("discover")  # mantenimiento: lista los campos de las solicitudes de Odoo

    sync_opts = argparse.ArgumentParser(add_help=False)
    sync_opts.add_argument("--group", help="Nombre del grupo en Isard (si no, se propone)")
    sync_opts.add_argument("--dry-run", action="store_true", help="Enseña lo que haría sin modificar Isard")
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
               "sync": cmd_sync, "run": cmd_run}[args.cmd]
    try:
        rc = handler(args, cfg)
    except (LookupError, ValueError, PermissionError) as e:
        print(f"\n✘ {e}", file=sys.stderr)
        return 1
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    sys.exit(main())
