"""Consultas SQL de ejemplo: muestra el SQL y ejecuta la consulta sobre la base real.

Las consultas se leen de database/consultas_ejemplo.sql (una sola fuente: el mismo
archivo que se puede ejecutar en el SQL Editor de Neon). Cada consulta empieza con
un comentario "-- N.N Título" y termina en ";".

Todas se ejecutan dentro de una transacción que SIEMPRE se deshace (ROLLBACK), en
modo de solo lectura salvo la sección 6, que prueba las funciones del sistema: así
se ve el resultado, pero la base no cambia.
"""
from __future__ import annotations

import datetime as dt
import decimal
import os
import re
import time
from dataclasses import dataclass, field

import psycopg
from psycopg.rows import tuple_row
from flask import Blueprint, abort, render_template

from .. import db
from ..seguridad import requiere

bp = Blueprint("consultas", __name__, url_prefix="/consultas")

ARCHIVO = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                       "database", "consultas_ejemplo.sql")
MAX_FILAS = 200
SECCION_FUNCIONES = "6"                      # usa funciones que escriben: no puede ser de solo lectura


@dataclass
class Consulta:
    id: str                                  # "2.1"
    titulo: str
    descripcion: str
    sql: str


@dataclass
class Seccion:
    numero: str
    titulo: str
    consultas: list[Consulta] = field(default_factory=list)


def leer_consultas(ruta: str = ARCHIVO) -> list[Seccion]:
    """Divide el archivo .sql en secciones y consultas."""
    secciones: list[Seccion] = []
    actual: Consulta | None = None
    lineas_sql: list[str] = []
    with open(ruta, encoding="utf-8") as f:
        for linea in f:
            linea = linea.rstrip("\n")
            sec = re.match(r"^-- (\d+)\. (.+)$", linea)
            con = re.match(r"^-- (\d+\.\d+) (.+)$", linea)
            if sec and not con:
                secciones.append(Seccion(sec.group(1), sec.group(2).strip()))
            elif con and secciones:
                actual = Consulta(con.group(1), con.group(2).strip(), "", "")
                lineas_sql = []
            elif actual is not None:
                if not lineas_sql and linea.startswith("--"):
                    actual.descripcion = (actual.descripcion + " " + linea.lstrip("- ").strip()).strip()
                elif linea.strip() and not linea.startswith("--"):
                    lineas_sql.append(linea)
                    if linea.rstrip().endswith(";"):
                        actual.sql = "\n".join(lineas_sql).rstrip().rstrip(";")
                        secciones[-1].consultas.append(actual)
                        actual = None
    return [s for s in secciones if s.consultas]


SECCIONES = leer_consultas()
INDICE = {c.id: (s, c) for s in SECCIONES for c in s.consultas}


def texto(valor) -> str:
    """Valor de PostgreSQL → texto para la tabla."""
    if valor is None:
        return "—"
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, dt.datetime):
        return valor.strftime("%d/%m/%Y %H:%M:%S")      # ya viene en la zona horaria de la sesión
    if isinstance(valor, dt.date):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, dt.time):
        return valor.strftime("%H:%M:%S")
    if isinstance(valor, dt.timedelta):
        minutos = int(valor.total_seconds() // 60)
        return f"{minutos // 60} h {minutos % 60:02d} min"
    if isinstance(valor, decimal.Decimal):
        return format(valor.normalize(), "f") if valor == valor.to_integral() else str(valor)
    return str(valor)


def ejecutar(seccion: Seccion, consulta: Consulta) -> dict:
    """Ejecuta la consulta en una transacción que se deshace siempre."""
    conn = db.conexion()
    inicio = time.perf_counter()
    try:
        with conn.transaction():
            if seccion.numero != SECCION_FUNCIONES:
                conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '8s'")
            cur = conn.cursor(row_factory=tuple_row)       # tuplas: admite columnas con el mismo nombre
            cur.execute(consulta.sql)
            columnas = [d.name for d in cur.description] if cur.description else []
            filas = cur.fetchmany(MAX_FILAS + 1) if columnas else []
            raise psycopg.Rollback()
    except psycopg.Error as e:
        return {"error": str(db.traducir(e)), "detalle": db.detalle_tecnico(e)}
    ms = (time.perf_counter() - inicio) * 1000
    return {"columnas": columnas, "filas": [[texto(v) for v in f] for f in filas[:MAX_FILAS]],
            "recortado": len(filas) > MAX_FILAS, "ms": ms}


@bp.route("/")
@bp.route("/<id_consulta>")
@requiere("consultas")
def inicio(id_consulta: str | None = None):
    if id_consulta is None:
        id_consulta = SECCIONES[0].consultas[0].id
    if id_consulta not in INDICE:
        abort(404)
    seccion, consulta = INDICE[id_consulta]
    resultado = ejecutar(seccion, consulta)
    return render_template("consultas.html", secciones=SECCIONES, seccion=seccion, consulta=consulta,
                           r=resultado, deshace=seccion.numero == SECCION_FUNCIONES)
