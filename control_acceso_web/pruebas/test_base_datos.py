"""Pruebas de las reglas de acceso dentro de PostgreSQL.

Necesitan una base de datos de PRUEBA (se borra y se reinstala en cada prueba):
    set TEST_DATABASE_URL=postgresql://usuario:clave@servidor/base_de_pruebas
    python -m pytest pruebas -v
"""
from __future__ import annotations

import datetime as dt
import os
import sys
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import pytest
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from herramientas.instalar_bd import instalar  # noqa: E402

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Defina TEST_DATABASE_URL para probar la base de datos")
ZONA = ZoneInfo("America/Mexico_City")


@pytest.fixture
def db():
    instalar(URL, silencioso=True)
    with psycopg.connect(URL, autocommit=True, row_factory=dict_row) as conn:
        conn.execute("SET search_path TO campus, public")
        conn.execute("UPDATE configuracion SET valor = '0' WHERE clave = 'segundos_repeticion'")
        yield conn


# ------------------------------------------------------------------ utilidades
def registrar(conn, metodo, dato, punto, nip=None, usuario=2):
    return conn.execute(
        "SELECT * FROM fn_registrar_acceso(%s, %s, %s, %s, %s)", (metodo, str(dato), punto, nip, usuario)
    ).fetchone()


def token(conn, id_credencial):
    return conn.execute("SELECT token FROM credenciales WHERE id_credencial = %s", (id_credencial,)).fetchone()["token"]


def cred_de(conn, id_persona):
    return conn.execute(
        "SELECT * FROM credenciales WHERE id_persona = %s ORDER BY id_credencial DESC LIMIT 1", (id_persona,)
    ).fetchone()


def vigente_ahora(conn, id_credencial):
    """El pase de la visita de demostración vale de 07:00 a 20:00 del día de instalación: lo centra en este momento."""
    conn.execute("UPDATE credenciales SET vigencia_inicio = now() - interval '1 hour', "
                 "vigencia_fin = now() + interval '1 hour' WHERE id_credencial = %s", (id_credencial,))


def sin_horario(conn, id_credencial):
    """Asigna un horario de 24 h todos los días para que la prueba no dependa de la hora."""
    conn.execute(
        """INSERT INTO horarios (nombre) VALUES ('Prueba 24 h') ON CONFLICT (nombre) DO NOTHING;
           INSERT INTO horario_franjas (id_horario, dia_semana, hora_inicio, hora_fin)
           SELECT h.id_horario, d, '00:00', '23:59:59.999'
             FROM horarios h, generate_series(1, 7) d
            WHERE h.nombre = 'Prueba 24 h'
           ON CONFLICT DO NOTHING"""
    )
    conn.execute(
        "UPDATE credenciales SET id_horario = (SELECT id_horario FROM horarios WHERE nombre = 'Prueba 24 h') "
        "WHERE id_credencial = %s",
        (id_credencial,),
    )


# ------------------------------------------------------------------ pruebas
def test_entrada_salida_y_asistencia(db):
    c = cred_de(db, 7)                                    # docente Patricia Morales
    sin_horario(db, c["id_credencial"])
    r = registrar(db, "qr", token(db, c["id_credencial"]), 1)
    assert (r["resultado"], r["evento"]) == ("permitido", "entrada")
    assert r["persona"] == "Patricia Elena Morales Vázquez"
    assert db.execute("SELECT count(*) AS n FROM vw_presentes WHERE id_persona = 7").fetchone()["n"] == 1

    r = registrar(db, "qr", token(db, c["id_credencial"]), 2)
    assert (r["resultado"], r["evento"]) == ("permitido", "salida")
    a = db.execute("SELECT * FROM vw_asistencia WHERE id_persona = 7 AND fecha = fecha_local(now())").fetchone()
    assert a["hora_llegada"] is not None and a["hora_salida"] is not None and a["estado"] == "fuera"
    assert db.execute("SELECT count(*) AS n FROM vw_presentes WHERE id_persona = 7").fetchone()["n"] == 0


def test_lectura_repetida_no_se_registra(db):
    db.execute("UPDATE configuracion SET valor = '10' WHERE clave = 'segundos_repeticion'")
    c = cred_de(db, 7)
    sin_horario(db, c["id_credencial"])
    registrar(db, "qr", c["token"], 1)
    r = registrar(db, "qr", c["token"], 1)
    assert r["resultado"] == "repetido"
    assert db.execute("SELECT count(*) AS n FROM registro_accesos WHERE id_persona = 7 "
                      "AND fecha_local(fecha_hora) = fecha_local(now())").fetchone()["n"] == 1


def test_qr_inexistente(db):
    r = registrar(db, "qr", "ITVH-NOEXISTE", 1)
    assert r["resultado"] == "denegado" and r["mensaje"] == "Código QR no registrado"
    fila = db.execute("SELECT dato_leido FROM registro_accesos ORDER BY id_registro DESC LIMIT 1").fetchone()
    assert fila["dato_leido"] == "ITVH-NOEXISTE"


def test_activar_y_desactivar(db):
    c = cred_de(db, 4)                                    # Carlos: credencial desactivada por extravío
    sin_horario(db, c["id_credencial"])
    assert registrar(db, "qr", c["token"], 1)["mensaje"] == "Credencial desactivada"
    db.execute("UPDATE credenciales SET activa = TRUE WHERE id_credencial = %s", (c["id_credencial"],))
    assert registrar(db, "qr", c["token"], 1)["resultado"] == "permitido"


def test_baja_de_persona(db):
    with db.transaction():
        db.execute("SET LOCAL app.id_usuario = '1'")
        db.execute("UPDATE personas SET activo = FALSE WHERE id_persona = 1")
    c = cred_de(db, 1)
    assert c["activa"] is False                           # el trigger desactivó su credencial
    acciones = db.execute("SELECT tabla, accion, id_usuario FROM auditoria ORDER BY id_auditoria").fetchall()
    assert {"tabla": "personas", "accion": "desactivar", "id_usuario": 1} in acciones
    assert {"tabla": "credenciales", "accion": "desactivar", "id_usuario": 1} in acciones
    # Aunque se reactive la credencial, la persona sigue de baja
    db.execute("UPDATE credenciales SET activa = TRUE WHERE id_credencial = %s", (c["id_credencial"],))
    sin_horario(db, c["id_credencial"])
    assert registrar(db, "qr", c["token"], 1)["mensaje"] == "Persona dada de baja"


def test_pase_de_un_solo_uso(db):
    c = cred_de(db, 15)                                   # visitante Ana Karen, pase de 1 uso
    sin_horario(db, c["id_credencial"])
    vigente_ahora(db, c["id_credencial"])
    r = registrar(db, "qr", c["token"], 1)
    assert (r["resultado"], r["evento"], r["usos_restantes"]) == ("permitido", "entrada", 0)
    assert db.execute("SELECT estado FROM visitas WHERE id_visita = 1").fetchone()["estado"] == "realizada"
    assert registrar(db, "qr", c["token"], 1)["evento"] == "salida"      # la salida siempre se permite
    r = registrar(db, "qr", c["token"], 1)
    assert r["resultado"] == "denegado" and r["mensaje"] == "Pase de un solo uso ya utilizado"


def test_pase_vencido_y_pendiente(db):
    c = cred_de(db, 14)                                   # proveedora con pase vencido
    sin_horario(db, c["id_credencial"])
    assert registrar(db, "qr", c["token"], 1)["mensaje"].startswith("Pase vencido el")
    db.execute(
        "UPDATE credenciales SET vigencia_inicio = now() + interval '1 day', vigencia_fin = now() + interval '3 days' "
        "WHERE id_credencial = %s", (c["id_credencial"],))
    assert registrar(db, "qr", c["token"], 1)["mensaje"].startswith("El pase es válido a partir del")


def test_horario_programado(db):
    def permite(h, local):
        return db.execute("SELECT horario_permite(%s, %s) AS ok", (h, local.replace(tzinfo=ZONA))).fetchone()["ok"]

    lunes = dt.datetime(2026, 11, 23)                     # lunes
    assert permite(1, lunes.replace(hour=10)) is True     # alumnos, lunes 10:00
    assert permite(1, lunes.replace(hour=22)) is False    # lunes 22:00
    assert permite(1, lunes.replace(hour=14) - dt.timedelta(days=2)) is True    # sábado 14:00
    assert permite(1, lunes.replace(hour=16) - dt.timedelta(days=2)) is False   # sábado 16:00
    assert permite(1, lunes.replace(hour=10) - dt.timedelta(days=1)) is False   # domingo
    assert permite(None, lunes) is True                   # sin horario = sin restricción

    # Un horario sin franjas nunca permite la entrada
    db.execute("INSERT INTO horarios (nombre) VALUES ('Cerrado')")
    c = cred_de(db, 8)
    db.execute("UPDATE credenciales SET id_horario = (SELECT id_horario FROM horarios WHERE nombre = 'Cerrado') "
               "WHERE id_credencial = %s", (c["id_credencial"],))
    assert registrar(db, "qr", c["token"], 1)["mensaje"] == "Fuera del horario permitido"


def test_punto_sin_permiso(db):
    c = cred_de(db, 13)                                   # proveedor: solo accesos principal y vehicular
    sin_horario(db, c["id_credencial"])
    assert registrar(db, "qr", c["token"], 4)["mensaje"] == "Sin permiso en este punto de acceso"


def test_ingreso_con_nip_y_bloqueo(db):
    c = cred_de(db, 1)                                    # alumna Andrea, número de control 22301001
    sin_horario(db, c["id_credencial"])
    r = registrar(db, "nip", "22301001", 1, nip="1234")
    assert (r["resultado"], r["evento"]) == ("permitido", "entrada")
    for _ in range(5):
        assert registrar(db, "nip", "22301001", 2, nip="0000")["mensaje"] == "NIP incorrecto"
    r = registrar(db, "nip", "22301001", 2, nip="1234")
    assert r["resultado"] == "denegado" and r["mensaje"].startswith("NIP bloqueado")
    assert registrar(db, "nip", "99999999", 1, nip="1234")["mensaje"].startswith("Número de control")


def test_registro_manual(db):
    c = cred_de(db, 13)
    sin_horario(db, c["id_credencial"])
    r = registrar(db, "manual", 13, 2)
    assert (r["resultado"], r["evento"]) == ("permitido", "entrada")
    assert db.execute("SELECT metodo FROM registro_accesos WHERE id_registro = %s",
                      (r["id_registro"],)).fetchone()["metodo"] == "manual"
    nueva = db.execute("INSERT INTO personas (id_tipo, nombre, apellido_paterno) VALUES (5, 'Sin', 'Pase') "
                       "RETURNING id_persona").fetchone()["id_persona"]
    assert registrar(db, "manual", nueva, 1)["mensaje"].startswith("La persona no tiene credencial")


def test_pases_genericos_de_evento(db):
    pases = db.execute("SELECT * FROM credenciales WHERE id_evento = 1 ORDER BY id_credencial").fetchall()
    individual, otro, grupal = pases[0], pases[1], pases[3]
    for p in (individual, otro, grupal):           # el evento de demostración empieza a las 7:00: no depender de la hora
        vigente_ahora(db, p["id_credencial"])
    # Pase de un solo uso: entra por el acceso principal y luego al auditorio sin gastar otro uso
    assert registrar(db, "qr", individual["token"], 1)["evento"] == "entrada"
    r = registrar(db, "qr", individual["token"], 5)
    assert r["resultado"] == "permitido" and r["mensaje"] == "Acceso permitido a Auditorio"
    assert db.execute("SELECT usos_realizados AS u FROM credenciales WHERE id_credencial = %s",
                      (individual["id_credencial"],)).fetchone()["u"] == 1
    # Otro pase que no ha cruzado la entrada principal no puede ir directo al auditorio
    assert registrar(db, "qr", otro["token"], 5)["mensaje"] == "Registre primero su entrada al campus"
    # Pase grupal: cada lectura es una entrada y descuenta un uso
    for esperado in (39, 38, 37):
        r = registrar(db, "qr", grupal["token"], 1)
        assert (r["evento"], r["usos_restantes"]) == ("entrada", esperado)


def test_un_solo_uso_con_dos_lectores_al_mismo_tiempo(db):
    """FOR UPDATE: si dos casetas leen el mismo pase a la vez, solo una lo acepta."""
    c = cred_de(db, 15)
    sin_horario(db, c["id_credencial"])
    vigente_ahora(db, c["id_credencial"])
    db.execute("UPDATE puntos_acceso SET sentido = 'entrada' WHERE id_punto = 2")   # B solo registra entradas
    resultados = {}
    with psycopg.connect(URL, row_factory=dict_row) as a, psycopg.connect(URL, row_factory=dict_row) as b:
        a.execute("SET search_path TO campus, public")
        b.execute("SET search_path TO campus, public")
        resultados["a"] = registrar(a, "qr", c["token"], 1)           # A no confirma todavía

        def lector_b():
            resultados["b"] = registrar(b, "qr", c["token"], 2)
            b.commit()

        hilo = threading.Thread(target=lector_b)
        hilo.start()
        time.sleep(0.5)
        assert hilo.is_alive(), "B debería estar esperando el bloqueo de A"
        a.commit()
        hilo.join(5)
    assert resultados["a"]["resultado"] == "permitido"
    assert resultados["b"]["resultado"] == "denegado"
    assert resultados["b"]["mensaje"] == "Pase de un solo uso ya utilizado"


def test_bitacora_inmutable(db):
    for sql in ("UPDATE registro_accesos SET resultado = 'permitido'", "DELETE FROM registro_accesos"):
        with pytest.raises(psycopg.DatabaseError, match="no se puede modificar") as error:
            db.execute(sql)
        assert error.value.sqlstate == "GS001"


def test_login(db):
    ok = db.execute("SELECT * FROM fn_login('Admin ', 'Campus#2026')").fetchone()
    assert ok["rol"] == "admin"
    assert db.execute("SELECT * FROM fn_login('admin', 'otra')").fetchone() is None
    db.execute("UPDATE usuarios SET activo = FALSE WHERE usuario = 'consulta'")
    assert db.execute("SELECT * FROM fn_login('consulta', 'Campus#2026')").fetchone() is None


def test_rol_de_minimo_privilegio(db):
    db.execute("ALTER ROLE app_campus LOGIN PASSWORD 'clave_de_prueba_larga'")
    info = psycopg.conninfo.conninfo_to_dict(URL)
    info.update(user="app_campus", password="clave_de_prueba_larga")
    with psycopg.connect(**info, autocommit=True, row_factory=dict_row) as app:
        app.execute("SET search_path TO campus, public")
        assert app.execute("SELECT count(*) AS n FROM vw_credenciales").fetchone()["n"] > 0
        assert app.execute("SELECT * FROM fn_login('admin', 'Campus#2026')").fetchone()["rol"] == "admin"
        c = app.execute("SELECT token FROM credenciales WHERE id_persona = 13").fetchone()
        assert registrar(app, "qr", c["token"], 1)["resultado"] in ("permitido", "denegado")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("INSERT INTO registro_accesos (id_punto, metodo, resultado, motivo) "
                        "VALUES (1, 'qr', 'denegado', 'falso')")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("SELECT password_hash FROM usuarios")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("DELETE FROM personas WHERE id_persona = 16")
        fila = app.execute("CALL sp_crear_pase_visita('VIS', 16, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, "
                           "NULL, 'Reunión', now(), now() + interval '2 hours', TRUE, NULL, 1, NULL)").fetchone()
        assert fila["p_id_credencial"] is not None


def test_asistencia_historica(db):
    filas = db.execute("SELECT * FROM vw_asistencia WHERE fecha < fecha_local(now()) ORDER BY fecha").fetchall()
    assert filas, "Los datos de demostración deben traer llegadas y salidas de días anteriores"
    assert all(f["hora_llegada"] < f["hora_salida"] for f in filas)
    assert all(f["estado"] == "fuera" for f in filas)


# ------------------------------------------------------------------ procedimientos almacenados
def test_sp_crear_pase_visita(db):
    fila = db.execute(
        """CALL sp_crear_pase_visita('PRV', NULL, 'Mario', 'López', NULL, NULL, NULL, 'INE X',
                                     NULL, 'Fumigaciones Usumacinta', 7, 'Fumigación',
                                     now() - interval '1 hour', now() + interval '5 hours', TRUE, NULL, 3, NULL)"""
    ).fetchone()
    c = db.execute("SELECT * FROM vw_credenciales WHERE id_credencial = %s", (fila["p_id_credencial"],)).fetchone()
    assert (c["titular"], c["perfil"], c["usos_maximos"], c["estado"]) == ("Mario López", "Proveedor", 1, "vigente")
    assert db.execute("SELECT adscripcion FROM vw_personas WHERE id_persona = %s",
                      (c["id_persona"],)).fetchone()["adscripcion"] == "Fumigaciones Usumacinta"
    # La auditoría registra al usuario que llamó al procedimiento
    assert db.execute("SELECT count(*) AS n FROM auditoria WHERE id_usuario = 3 AND accion = 'alta'").fetchone()["n"] >= 2
    with pytest.raises(psycopg.DatabaseError, match="caducidad") as e:
        db.execute("""CALL sp_crear_pase_visita('VIS', 15, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, 'x',
                                                now(), now() - interval '1 hour', FALSE, NULL, 3, NULL)""")
    assert e.value.sqlstate == "GS011"


def test_sp_generar_pases_evento_respeta_cupo(db):
    assert db.execute("CALL sp_generar_pases_evento(1, 5, 'individuales', 'Conferencia', 1, NULL)"
                      ).fetchone()["p_generados"] == 5
    assert db.execute("SELECT max(descripcion) AS d FROM credenciales WHERE descripcion LIKE 'Conferencia%%'"
                      ).fetchone()["d"] == "Conferencia #9"
    with pytest.raises(psycopg.DatabaseError, match="cupo") as e:
        db.execute("CALL sp_generar_pases_evento(1, 200, 'grupal', 'Excursión', 1, NULL)")
    assert e.value.sqlstate == "GS023"


def test_sp_cambiar_estado_y_baja_logica(db):
    c = cred_de(db, 13)
    db.execute("CALL sp_cambiar_estado_credencial(%s, FALSE, 2)", (c["id_credencial"],))
    assert cred_de(db, 13)["activa"] is False
    db.execute("CALL sp_baja_persona(5, 1)")
    assert db.execute("SELECT activo FROM personas WHERE id_persona = 5").fetchone()["activo"] is False
    assert cred_de(db, 5)["activa"] is False                  # el trigger desactivó su credencial
    acciones = db.execute("SELECT tabla, accion, id_usuario FROM auditoria ORDER BY id_auditoria").fetchall()
    assert acciones[0] == {"tabla": "credenciales", "accion": "desactivar", "id_usuario": 2}
    assert {"tabla": "personas", "accion": "desactivar", "id_usuario": 1} in acciones


# ------------------------------------------------------------------ kiosco de alumnos
def kiosco(conn, dato, punto=1, usuario=5):
    return conn.execute("SELECT * FROM fn_kiosco_registrar(%s, %s, %s)", (str(dato), punto, usuario)).fetchone()


def horario_24h(conn):
    """Todos los perfiles con un horario de 24 h para que la prueba no dependa de la hora."""
    conn.execute(
        """INSERT INTO horarios (nombre) VALUES ('Prueba 24 h') ON CONFLICT (nombre) DO NOTHING;
           INSERT INTO horario_franjas (id_horario, dia_semana, hora_inicio, hora_fin)
           SELECT h.id_horario, d, '00:00', '23:59:59.999'
             FROM horarios h, generate_series(1, 7) d WHERE h.nombre = 'Prueba 24 h'
           ON CONFLICT DO NOTHING;
           UPDATE perfiles_acceso SET id_horario = (SELECT id_horario FROM horarios WHERE nombre = 'Prueba 24 h')
            WHERE id_horario IS NOT NULL""")


def test_kiosco_registra_solo_entradas_con_numero_de_control(db):
    horario_24h(db)
    db.execute("UPDATE configuracion SET valor = '0' WHERE clave = 'kiosco_segundos_repeticion'")
    r = kiosco(db, "22301001")
    assert (r["resultado"], r["persona"], r["numero_control"]) == ("permitido", "Andrea Guadalupe Hernández Cruz",
                                                                    "22301001")
    assert r["carrera"] == "Ingeniería en Sistemas Computacionales" and r["semestre"] == 7
    assert kiosco(db, "22301001")["resultado"] == "permitido"      # vuelve a entrar: nunca es salida
    filas = db.execute("SELECT metodo, evento, id_usuario FROM registro_accesos WHERE id_persona = 1 "
                       "AND fecha_local(fecha_hora) = fecha_local(now())").fetchall()
    assert filas == [{"metodo": "kiosco", "evento": "entrada", "id_usuario": 5}] * 2
    assert db.execute("SELECT por_kiosco FROM vw_resumen_hoy").fetchone()["por_kiosco"] == 2


def test_kiosco_ignora_el_doble_registro(db):
    horario_24h(db)
    kiosco(db, "22301002")
    r = kiosco(db, "22301002")
    assert r["resultado"] == "repetido" and r["persona"] == "Luis Fernando Pérez Ramos"
    assert db.execute("SELECT count(*) AS n FROM registro_accesos WHERE id_persona = 2 "
                      "AND fecha_local(fecha_hora) = fecha_local(now())").fetchone()["n"] == 1


def test_kiosco_solo_para_alumnos(db):
    horario_24h(db)
    assert kiosco(db, "D1045")["mensaje"].startswith("El kiosco es solo para alumnos")
    visita = cred_de(db, 15)
    r = kiosco(db, visita["token"])
    assert r["resultado"] == "denegado" and r["mensaje"].startswith("El kiosco es solo para alumnos")
    r = kiosco(db, "99999999")
    assert (r["resultado"], r["mensaje"], r["persona"]) == ("denegado", "Número de control no registrado", None)
    fila = db.execute("SELECT metodo, dato_leido FROM registro_accesos ORDER BY id_registro DESC LIMIT 1").fetchone()
    assert fila == {"metodo": "kiosco", "dato_leido": "99999999"}


def test_kiosco_aplica_las_reglas_de_acceso(db):
    horario_24h(db)
    assert kiosco(db, "20301077")["mensaje"] == "Alumno dado de baja"            # Diego
    r = kiosco(db, "21301120")                                                   # Carlos: credencial desactivada
    assert r["resultado"] == "denegado" and r["mensaje"].startswith("Credencial desactivada")
    assert r["persona"] == "Carlos Eduardo Jiménez Torres"                       # la foto se muestra igual
    # Horario que nunca coincide con este momento
    db.execute("""INSERT INTO horarios (nombre) VALUES ('Nunca');
                  UPDATE perfiles_acceso SET id_horario = currval('horarios_id_horario_seq') WHERE nombre = 'Alumno'""")
    assert kiosco(db, "23301015")["mensaje"] == "Fuera del horario permitido"


def test_kiosco_acepta_el_qr_de_la_credencial(db):
    horario_24h(db)
    r = kiosco(db, cred_de(db, 3)["token"].lower())
    assert (r["resultado"], r["persona"]) == ("permitido", "Valeria Montserrat López Díaz")


def test_kiosco_solo_en_accesos_de_entrada(db):
    with pytest.raises(psycopg.DatabaseError, match="acceso de entrada") as e:
        kiosco(db, "22301001", punto=3)                                          # Centro de Información
    assert e.value.sqlstate == "GS040"


# ------------------------------------------------------------------ datos de prueba (08_datos_prueba.sql)
def test_datos_de_prueba_cubren_cada_caso(db):
    sql_08 = (Path(__file__).resolve().parent.parent / "database" / "08_datos_prueba.sql").read_text(encoding="utf-8")
    db.execute(sql_08)
    db.execute(sql_08)                                       # se puede repetir sin errores
    db.execute("SET search_path TO campus, public")
    esperado = {
        "20000001": ("permitido", "Entrada registrada"),
        "20000002": ("denegado", "Credencial desactivada: acuda a Servicios Escolares"),
        "20000003": ("denegado", "Alumno dado de baja"),
        "20000004": ("denegado", "Fuera del horario permitido"),
        "20000005": ("denegado", "Credencial vencida el"),
    }
    for control, (resultado, mensaje) in esperado.items():
        r = kiosco(db, control)
        assert r["resultado"] == resultado and r["mensaje"].startswith(mensaje), (control, r)
    # En la caseta, con QR fácil de teclear y con NIP 1234
    assert registrar(db, "qr", "ITVH-20000003", 1)["mensaje"] == "Persona dada de baja"
    assert registrar(db, "numero", "20000004", 1)["mensaje"] == "Fuera del horario permitido"
    assert db.execute("SELECT count(*) AS n FROM credenciales WHERE token LIKE 'ITVH-2000000_' "
                      "AND nip_hash IS NOT NULL").fetchone()["n"] == 0          # sin NIP
    # Contraseñas de demostración cambiadas a 12345678
    assert db.execute("SELECT count(*) AS n FROM usuarios WHERE password_hash = crypt('12345678', password_hash)"
                      ).fetchone()["n"] == 5


# ------------------------------------------------------------------ alumnos solo con número de control
def test_alumno_entra_y_sale_solo_con_numero_de_control(db):
    horario_24h(db)
    r = registrar(db, "numero", "22301001", 1)                    # sin NIP
    assert (r["resultado"], r["evento"], r["persona"]) == ("permitido", "entrada", "Andrea Guadalupe Hernández Cruz")
    assert registrar(db, "numero", "22301001", 1)["evento"] == "salida"
    assert db.execute("SELECT metodo FROM registro_accesos ORDER BY id_registro DESC LIMIT 1"
                      ).fetchone()["metodo"] == "numero"
    assert registrar(db, "numero", "21301120", 1)["mensaje"] == "Credencial desactivada"   # mismas reglas
    assert registrar(db, "numero", "99999999", 1)["mensaje"] == "Número de control no registrado"


def test_docentes_siguen_con_numero_de_empleado_y_nip(db):
    horario_24h(db)
    assert registrar(db, "numero", "D1045", 1)["mensaje"].startswith("Docentes y personal")
    assert registrar(db, "nip", "D1045", 1, nip="1234")["resultado"] == "permitido"


def test_script_09_tiene_la_misma_funcion_que_02():
    base = Path(__file__).resolve().parent.parent / "database"
    def funcion(nombre):
        t = (base / nombre).read_text(encoding="utf-8")
        i = t.index("-- REGISTRAR UN ACCESO")
        return t[i:t.index("$$;", t.index("CREATE OR REPLACE FUNCTION fn_registrar_acceso"))]
    assert funcion("02_funciones.sql") == funcion("09_acceso_por_numero.sql")


# ------------------------------------------------------------------ reconocimiento facial (10_reconocimiento_facial.sql)
def verificar(conn, id_registro, distancia, usuario=5):
    return conn.execute("SELECT * FROM fn_registrar_verificacion(%s, %s, %s)", (id_registro, distancia, usuario)).fetchone()


def test_verificacion_facial_resultados(db):
    horario_24h(db)
    db.execute("UPDATE configuracion SET valor = '0' WHERE clave = 'kiosco_segundos_repeticion'")
    r = kiosco(db, "22301001")                                      # Andrea todavía no tiene foto
    assert verificar(db, r["id_registro"], 0.3)["resultado"] == "sin_foto"
    db.execute("INSERT INTO fotos_personas (id_persona, tipo_mime, datos) VALUES (1, 'image/jpeg', '\\xffd8ff00')")
    casos = [(0.30, "coincide"), (0.80, "no_coincide"), (None, "sin_rostro")]
    for distancia, esperado in casos:
        v = verificar(db, kiosco(db, "22301001")["id_registro"], distancia)
        assert v["resultado"] == esperado, (distancia, v)
    sim = db.execute("SELECT distancia, similitud FROM verificaciones_faciales WHERE resultado IN ('coincide','no_coincide') "
                     "ORDER BY distancia").fetchall()
    assert sim[0]["similitud"] > 90 and sim[1]["similitud"] < 20       # 0.30 → ~95 %, 0.80 → ~5 %
    b = db.execute("SELECT rostro FROM vw_bitacora WHERE id_persona = 1 AND rostro IS NOT NULL "
                   "ORDER BY id_registro").fetchall()
    assert [x["rostro"] for x in b] == ["sin_foto", "coincide", "no_coincide", "sin_rostro"]
    assert db.execute("SELECT count(*) AS n FROM vw_alertas_faciales").fetchone()["n"] == 1


def test_verificacion_facial_reglas(db):
    horario_24h(db)
    r = kiosco(db, "22301002")
    verificar(db, r["id_registro"], 0.4)
    with pytest.raises(psycopg.DatabaseError) as e:                  # una sola verificación por entrada
        verificar(db, r["id_registro"], 0.4)
    assert e.value.sqlstate == "GS053"
    r2 = kiosco(db, "23301015")
    with pytest.raises(psycopg.DatabaseError) as e:                  # otro equipo no puede verificarla
        verificar(db, r2["id_registro"], 0.4, usuario=1)
    assert e.value.sqlstate == "GS051"
    caseta = registrar(db, "numero", "24301033", 1)                  # solo entradas del kiosco
    with pytest.raises(psycopg.DatabaseError) as e:
        verificar(db, caseta["id_registro"], 0.4)
    assert e.value.sqlstate == "GS050"
    viejo = db.execute("""INSERT INTO registro_accesos (fecha_hora, id_punto, id_persona, metodo, evento, resultado, id_usuario)
                          VALUES (now() - interval '10 minutes', 1, 5, 'kiosco', 'entrada', 'permitido', 5)
                          RETURNING id_registro""").fetchone()["id_registro"]
    with pytest.raises(psycopg.DatabaseError) as e:                  # pasaron más de 5 minutos
        verificar(db, viejo, 0.4)
    assert e.value.sqlstate == "GS052"
    with pytest.raises(psycopg.DatabaseError) as e:                  # no se puede alterar
        db.execute("UPDATE verificaciones_faciales SET resultado = 'coincide'")
    assert e.value.sqlstate == "GS001"


def test_alumnos_del_equipo_con_foto(db):
    sql_11 = (Path(__file__).resolve().parent.parent / "database" / "11_alumnos_equipo.sql").read_text(encoding="utf-8")
    db.execute(sql_11)
    db.execute(sql_11)                                                # se puede repetir
    db.execute("SET search_path TO campus, public")
    filas = db.execute("""SELECT a.numero_control, p.nombre_completo, f.tipo_mime, substr(f.datos, 1, 3) AS inicio
                            FROM alumnos a JOIN vw_personas p USING (id_persona)
                            JOIN fotos_personas f USING (id_persona)
                           WHERE a.numero_control LIKE '1000000_' ORDER BY 1""").fetchall()
    assert [f["nombre_completo"] for f in filas] == [
        "Emily Alfonso De La Cruz", "Jesús Alejandro Almeida Sánchez", "Estrella Pérez Metelín",
        "José de Jesús García Rubalcabar", "Héctor Manuel Bocanegra García"]
    assert all(f["inicio"] == b"\xff\xd8\xff" for f in filas)            # JPEG válidos
    r = kiosco(db, "10000004")
    assert (r["resultado"], r["persona"]) == ("permitido", "José de Jesús García Rubalcabar")
    assert registrar(db, "qr", "ITVH-10000005", 1)["persona"] == "Héctor Manuel Bocanegra García"


def test_identificacion_solo_con_rostro(db):
    horario_24h(db)
    db.execute("UPDATE configuracion SET valor = '0' WHERE clave = 'kiosco_segundos_repeticion'")
    with pytest.raises(psycopg.DatabaseError) as e:                  # sin foto no se puede reconocer
        db.execute("SELECT * FROM fn_kiosco_por_rostro('22301001', 0.3, 1, 5)")
    assert e.value.sqlstate == "GS055"
    db.execute("INSERT INTO fotos_personas (id_persona, tipo_mime, datos) VALUES (1, 'image/jpeg', '\\xffd8ff00')")
    for distancia in (0.75, None):                                   # lejos del umbral o sin distancia
        with pytest.raises(psycopg.DatabaseError) as e:
            db.execute("SELECT * FROM fn_kiosco_por_rostro('22301001', %s, 1, 5)", (distancia,))
        assert e.value.sqlstate == "GS054"
    r = db.execute("SELECT * FROM fn_kiosco_por_rostro('22301001', 0.30, 1, 5)").fetchone()
    assert r["resultado"] == "permitido" and r["similitud"] > 90
    b = db.execute("SELECT metodo, rostro, rostro_modo FROM vw_bitacora WHERE id_registro = %s",
                   (r["id_registro"],)).fetchone()
    assert (b["metodo"], b["rostro"], b["rostro_modo"]) == ("kiosco", "coincide", "identificacion")
    # Las reglas de siempre: con la credencial vencida, aunque lo reconozca, no pasa
    db.execute("UPDATE credenciales SET vigencia_fin = now() - interval '1 day', vigencia_inicio = now() - interval '2 days' "
               "WHERE id_persona = 1")
    vencida = db.execute("SELECT * FROM fn_kiosco_por_rostro('22301001', 0.30, 1, 5)").fetchone()
    assert vencida["resultado"] == "denegado"
    assert db.execute("SELECT count(*) AS n FROM verificaciones_faciales WHERE id_registro = %s",
                      (vencida["id_registro"],)).fetchone()["n"] == 0


def test_descriptores_faciales(db):
    db.execute("INSERT INTO fotos_personas (id_persona, tipo_mime, datos) VALUES (1, 'image/jpeg', '\\xffd8ff00')")
    fila = db.execute("SELECT * FROM vw_rostros_alumnos WHERE id_persona = 1").fetchone()
    assert fila["numero_control"] == "22301001" and fila["descriptor"] is None
    d = [0.01 * i for i in range(128)]
    db.execute("SELECT fn_guardar_descriptor(1, %s::real[], %s)", (d, fila["foto_actualizada"]))
    guardado = db.execute("SELECT descriptor FROM vw_rostros_alumnos WHERE id_persona = 1").fetchone()["descriptor"]
    assert len(guardado) == 128 and abs(guardado[5] - 0.05) < 1e-6
    db.execute("UPDATE fotos_personas SET actualizada = now() + interval '1 second' WHERE id_persona = 1")
    assert db.execute("SELECT descriptor FROM vw_rostros_alumnos WHERE id_persona = 1").fetchone()["descriptor"] is None
    db.execute("SELECT fn_guardar_descriptor(1, %s::real[], %s)", (d, fila["foto_actualizada"]))   # foto vieja: se ignora
    assert db.execute("SELECT descriptor FROM vw_rostros_alumnos WHERE id_persona = 1").fetchone()["descriptor"] is None
    with pytest.raises(psycopg.DatabaseError):                       # siempre 128 valores
        db.execute("INSERT INTO descriptores_faciales VALUES (1, '{1,2,3}', now())")
