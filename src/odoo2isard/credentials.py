"""Gestión de credenciales. Orden de búsqueda:
1. Variable de entorno ODOO2ISARD_<NOMBRE> (útil para ejecuciones puntuales).
2. Llavero del sistema (GNOME Keyring / KWallet / macOS Keychain) vía `keyring`.
Nunca se guardan en ficheros del proyecto."""
from __future__ import annotations

import getpass
import os

import keyring

SERVICE = "odoo2isard"
SECRETS = {
    "odoo_password": "Contraseña de tu usuario de Odoo",
    "isard_api_key": "API key de IsardVDI (Perfil → API key)",
}


def _env_name(key: str) -> str:
    return f"ODOO2ISARD_{key.upper()}"


def get_secret(key: str) -> str:
    value = os.environ.get(_env_name(key)) or keyring.get_password(SERVICE, key)
    if not value:
        raise RuntimeError(
            f"Falta el secreto '{key}'. Guárdalo con `odoo2isard credentials` "
            f"o define la variable {_env_name(key)}."
        )
    return value


def prompt_and_store(only: str | None = None) -> None:
    for key, label in SECRETS.items():
        if only and not key.startswith(only):
            continue
        value = getpass.getpass(f"{label} (vacío = no cambiar): ").strip()
        if value:
            keyring.set_password(SERVICE, key, value)
            print(f"  ✔ {key} guardado en el llavero del sistema")
