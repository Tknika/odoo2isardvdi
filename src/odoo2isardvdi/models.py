from __future__ import annotations

from dataclasses import asdict, dataclass, fields

CSV_COLUMNS = [
    "dni", "first_name", "last_name", "email", "mobile",
    "center", "application_date", "edition",
]


@dataclass
class Student:
    dni: str              # normalizado: minúsculas, sin espacios ni guiones
    first_name: str       # normalizado: "Ainhoa"
    last_name: str        # normalizado: "Etxeberria Alkorta"
    email: str
    mobile: str
    center: str
    application_date: str
    edition: str

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def to_row(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, str]) -> "Student":
        names = {f.name for f in fields(cls)}
        return cls(**{k: (row.get(k) or "").strip() for k in names})
