"""Kiosco de alumnos: computadora fija con cámara en un acceso del campus.

El alumno se para frente a la cámara y el kiosco lo reconoce por su rostro; si no, teclea su
número de control (o muestra el código de su credencial a la
cámara). La pantalla muestra su foto para que el guardia la compare y la entrada
queda registrada en la bitácora. Las reglas están en fn_kiosco_registrar (PostgreSQL).
"""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, request, session, url_for

from .. import db
from ..seguridad import requiere

bp = Blueprint("kiosco", __name__, url_prefix="/kiosco")

# El kiosco solo se ofrece en accesos de entrada al campus que los alumnos pueden usar
PUNTOS_KIOSCO = """SELECT pt.id_punto, pt.nombre, pt.ubicacion
                     FROM puntos_acceso pt
                    WHERE pt.activo AND pt.perimetral AND pt.sentido IN ('entrada', 'ambos')
                      AND EXISTS (SELECT 1 FROM perfil_puntos pp JOIN perfiles_acceso pa USING (id_perfil)
                                   WHERE pp.id_punto = pt.id_punto AND pa.nombre = 'Alumno')
                    ORDER BY pt.id_punto"""


@bp.route("/")
@requiere("kiosco")
def inicio():
    puntos = db.todos(PUNTOS_KIOSCO)
    elegido = request.args.get("punto", type=int) or session.get("punto_kiosco")
    if request.args.get("cambiar"):
        elegido = None
    if elegido is None and len(puntos) == 1:
        elegido = puntos[0]["id_punto"]
    punto = next((p for p in puntos if p["id_punto"] == elegido), None)
    if not punto:
        return render_template("kiosco.html", puntos=puntos, punto=None)
    session["punto_kiosco"] = punto["id_punto"]
    segundos = db.uno("SELECT config_int('kiosco_segundos_pantalla', 6) AS s")["s"]
    return render_template("kiosco.html", puntos=puntos, punto=punto, segundos=segundos)


@bp.route("/registrar", methods=["POST"])
@requiere("kiosco")
def registrar():
    datos = request.get_json(silent=True) or {}
    dato = str(datos.get("dato") or "").strip()[:60]
    if not dato:
        return {"error": "Escribe tu número de control"}, 400
    try:
        punto = int(datos.get("punto") or session.get("punto_kiosco"))
    except (TypeError, ValueError):
        return {"error": "El kiosco no tiene un acceso asignado"}, 400
    try:
        r = db.uno("SELECT * FROM fn_kiosco_registrar(%s, %s, %s)", (dato, punto, session["id_usuario"]))
    except db.ErrorBD as e:
        return {"error": str(e)}, 400
    r = dict(r)
    if r["id_persona"]:
        tiene_foto = db.uno("SELECT EXISTS (SELECT 1 FROM fotos_personas WHERE id_persona = %s) AS x",
                            (r["id_persona"],))["x"]
        r["foto"] = url_for("fotos.ver", id_persona=r["id_persona"])
        r["foto_ejemplo"] = not tiene_foto
    return r


@bp.route("/verificacion", methods=["POST"])
@requiere("kiosco")
def verificacion():
    """Guarda la verificación facial de una entrada: el navegador manda la distancia entre
    el rostro de la cámara y la fotografía; PostgreSQL decide si coincide (fn_registrar_verificacion)."""
    datos = request.get_json(silent=True) or {}
    try:
        id_registro = int(datos.get("id_registro"))
        distancia = datos.get("distancia")
        distancia = None if distancia is None else round(float(distancia), 3)
    except (TypeError, ValueError):
        return {"error": "Datos de verificación no válidos"}, 400
    if distancia is not None and not 0 <= distancia <= 2:
        return {"error": "Distancia fuera de rango"}, 400
    try:
        r = db.uno("SELECT * FROM fn_registrar_verificacion(%s, %s, %s)",
                   (id_registro, distancia, session["id_usuario"]))
    except db.ErrorBD as e:
        return {"error": str(e)}, 400
    return {"resultado": r["resultado"], "mensaje": r["mensaje"],
            "similitud": float(r["similitud"]) if r["similitud"] is not None else None}


@bp.route("/rostros")
@requiere("kiosco")
def rostros():
    """Alumnos con fotografía que el kiosco puede reconocer, con su descriptor si ya se calculó."""
    filas = db.todos("SELECT * FROM vw_rostros_alumnos ORDER BY numero_control")
    umbral = db.uno("SELECT coalesce((SELECT valor::numeric FROM configuracion WHERE clave = 'facial_umbral'), 0.50) AS u")["u"]
    return {"umbral": float(umbral),
            "rostros": [{"id_persona": f["id_persona"], "numero_control": f["numero_control"], "nombre": f["nombre"],
                         "foto": url_for("fotos.ver", id_persona=f["id_persona"]),
                         "foto_actualizada": f["foto_actualizada"].isoformat(),
                         "descriptor": list(f["descriptor"]) if f["descriptor"] else None} for f in filas]}


@bp.route("/descriptor", methods=["POST"])
@requiere("kiosco")
def descriptor():
    """Guarda el descriptor que el kiosco calculó de una foto (así no se recalcula cada vez)."""
    datos = request.get_json(silent=True) or {}
    try:
        id_persona = int(datos.get("id_persona"))
        valores = [float(x) for x in datos.get("descriptor") or []]
        foto_actualizada = str(datos.get("foto_actualizada"))
    except (TypeError, ValueError):
        return {"error": "Descriptor no válido"}, 400
    if len(valores) != 128 or any(abs(x) > 10 for x in valores):
        return {"error": "Descriptor no válido"}, 400
    db.uno("SELECT fn_guardar_descriptor(%s, %s::real[], %s::timestamptz) AS x", (id_persona, valores, foto_actualizada))
    return "", 204


@bp.route("/rostro", methods=["POST"])
@requiere("kiosco")
def rostro():
    """Registra la entrada de un alumno reconocido solo por su rostro (fn_kiosco_por_rostro)."""
    datos = request.get_json(silent=True) or {}
    try:
        control = str(datos.get("numero_control") or "").strip()[:10]
        distancia = float(datos.get("distancia"))
        punto = int(datos.get("punto") or session.get("punto_kiosco"))
    except (TypeError, ValueError):
        return {"error": "Datos de reconocimiento no válidos"}, 400
    try:
        r = db.uno("SELECT * FROM fn_kiosco_por_rostro(%s, %s, %s, %s)", (control, distancia, punto, session["id_usuario"]))
    except db.ErrorBD as e:
        return {"error": str(e)}, 400
    r = dict(r)
    r["similitud"] = float(r["similitud"]) if r["similitud"] is not None else None
    r["foto"] = url_for("fotos.ver", id_persona=r["id_persona"]) if r["id_persona"] else None
    r["foto_ejemplo"] = False
    r["por_rostro"] = True
    return r


@bp.route("/latido")
@requiere("kiosco")
def latido():
    """La pantalla del kiosco lo llama cada 20 minutos: renueva la sesión aunque nadie la use."""
    return "", 204


@bp.route("/cambiar")
@requiere("kiosco")
def cambiar():
    session.pop("punto_kiosco", None)
    return redirect(url_for("kiosco.inicio", cambiar=1))
