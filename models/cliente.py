from dataclasses import dataclass
from typing import Optional


@dataclass
class Cliente:
    id: Optional[int]
    nombre: str
    documento: Optional[str]
    telefono: Optional[str]
    direccion: Optional[str]
    email: Optional[str] = None
    fecha_nacimiento: Optional[str] = None   # YYYY-MM-DD (solo se usa el día y el mes)
    notas: Optional[str] = None

    @classmethod
    def from_row(cls, row) -> "Cliente":
        return cls(
            id=row["id"],
            nombre=row["nombre"],
            documento=row["documento"],
            telefono=row["telefono"],
            direccion=row["direccion"],
            email=row["email"] if "email" in row.keys() else None,
            fecha_nacimiento=row["fecha_nacimiento"] if "fecha_nacimiento" in row.keys() else None,
            notas=row["notas"] if "notas" in row.keys() else None,
        )
