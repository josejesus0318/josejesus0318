"""Guía práctica: Python + PostgreSQL con psycopg 3.

Ejemplo autocontenido que muestra, paso a paso, cómo la aplicación se comunica con
la base de datos del Control de Acceso Campus ITVH:

    1. Conexión
    2. Consultas (SELECT) con parámetros
    3. Operaciones CRUD con comandos DML (INSERT, SELECT, UPDATE, DELETE)
    4. Llamada a una función de PostgreSQL (SELECT … FROM función)
    5. Llamada a un procedimiento almacenado (CALL) con parámetro INOUT
    6. Transacciones: confirmar (commit) o deshacer (rollback)
    7. Manejo de errores de PostgreSQL (SQLSTATE)

Uso:
    python herramientas/guia_psycopg.py                    # usa DATABASE_URL del archivo .env
    python herramientas/guia_psycopg.py "postgresql://…"

No deja cambios en la base: los datos de prueba se borran y el procedimiento se
ejecuta dentro de una transacción que se deshace al final.
"""
from __future__ import annotations

import sys

import psycopg
from psycopg.rows import dict_row

from instalar_bd import leer_env


def main(url: str) -> None:
    # 1. CONEXIÓN ---------------------------------------------------------------
    # row_factory=dict_row: cada fila llega como diccionario {columna: valor}.
    # autocommit=True: cada sentencia se confirma sola, salvo dentro de conn.transaction().
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as conn:
        conn.execute("SET search_path TO campus, public")
        version = conn.execute("SELECT version() AS v").fetchone()["v"]
        print("1. Conectado a:", version.split(",")[0])

        # 2. CONSULTA CON PARÁMETROS ------------------------------------------------
        # Los valores se envían aparte con %s: nunca se concatenan en el texto SQL,
        # así que no hay inyección SQL aunque el dato venga de un formulario.
        tipo = "ALU"
        alumnos = conn.execute(
            "SELECT numero, nombre_completo FROM vw_personas WHERE tipo_clave = %s AND activo "
            "ORDER BY numero LIMIT 3", (tipo,)).fetchall()
        print("2. Primeros alumnos activos:")
        for a in alumnos:
            print(f"   {a['numero']}  {a['nombre_completo']}")

        # 3. CRUD CON COMANDOS DML --------------------------------------------------
        # CREATE: INSERT … RETURNING devuelve la llave generada sin otra consulta.
        nueva = conn.execute(
            "INSERT INTO empresas (nombre, giro) VALUES (%s, %s) RETURNING id_empresa",
            ("Empresa de prueba de la guía", "Ejemplo")).fetchone()["id_empresa"]
        print("3. INSERT  → empresa creada con id", nueva)
        # READ
        fila = conn.execute("SELECT nombre, giro FROM empresas WHERE id_empresa = %s", (nueva,)).fetchone()
        print("   SELECT  →", fila)
        # UPDATE: rowcount indica cuántas filas cambiaron
        cur = conn.execute("UPDATE empresas SET giro = %s WHERE id_empresa = %s", ("Ejemplo actualizado", nueva))
        print("   UPDATE  → filas modificadas:", cur.rowcount)
        # DELETE
        cur = conn.execute("DELETE FROM empresas WHERE id_empresa = %s", (nueva,))
        print("   DELETE  → filas borradas:", cur.rowcount)

        # 4. FUNCIÓN DE POSTGRESQL --------------------------------------------------
        # Una función que devuelve una tabla se consulta como si fuera una tabla.
        r = conn.execute("SELECT horario_permite(h.id_horario, now()) AS permite, h.nombre "
                         "FROM horarios h WHERE h.nombre = %s", ("Alumnos",)).fetchone()
        print(f"4. horario_permite('{r['nombre']}', ahora) →", r["permite"])

        # 5 y 6. PROCEDIMIENTO ALMACENADO DENTRO DE UNA TRANSACCIÓN ------------------
        # CALL devuelve una fila con los parámetros INOUT (aquí p_generados).
        # La excepción Rollback deshace todo lo hecho dentro del bloque.
        with conn.transaction() as tx:
            antes = conn.execute("SELECT count(*) AS n FROM credenciales").fetchone()["n"]
            generados = conn.execute(
                "CALL sp_generar_pases_evento(%s, %s, %s, %s, %s, NULL)",
                (1, 3, "individuales", "Guía", 1)).fetchone()["p_generados"]
            durante = conn.execute("SELECT count(*) AS n FROM credenciales").fetchone()["n"]
            print(f"5. CALL sp_generar_pases_evento → {generados} pases (credenciales: {antes} → {durante})")
            raise psycopg.Rollback(tx)
        despues = conn.execute("SELECT count(*) AS n FROM credenciales").fetchone()["n"]
        print(f"6. ROLLBACK → credenciales de nuevo en {despues}")

        # 7. MANEJO DE ERRORES ------------------------------------------------------
        # Los procedimientos lanzan errores propios con ERRCODE 'GSxxx'; psycopg los
        # entrega como excepción con .sqlstate y el mensaje en e.diag.message_primary.
        try:
            conn.execute("CALL sp_generar_pases_evento(%s, %s, %s, %s, %s, NULL)", (1, 9999, "grupal", "x", 1))
        except psycopg.DatabaseError as e:
            print(f"7. Error capturado: SQLSTATE {e.sqlstate} – {e.diag.message_primary}")


if __name__ == "__main__":
    cadena = sys.argv[1] if len(sys.argv) > 1 else leer_env("DATABASE_URL")
    if not cadena:
        sys.exit("Falta DATABASE_URL (archivo .env o argumento).")
    main(cadena)
