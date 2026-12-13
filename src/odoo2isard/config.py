from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Config:
    odoo: dict
    isard: dict
    path: Path

    @property
    def field_map(self) -> dict[str, str]:
        return self.odoo["fields"]


def load_config(path: str | Path = "config.toml") -> Config:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"No existe {path}. Copia config.example.toml a config.toml.")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Config(odoo=data["odoo"], isard=data["isard"], path=path)
