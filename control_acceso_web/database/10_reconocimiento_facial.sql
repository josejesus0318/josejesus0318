-- =============================================================================
-- Control de Acceso Campus ITVH  ·  10_reconocimiento_facial.sql
-- Módulo de RECONOCIMIENTO FACIAL en el kiosco de alumnos.
--
-- Cuando un alumno registra su entrada en el kiosco, la cámara toma su rostro y
-- el navegador lo compara con la fotografía registrada (librería face-api,
-- descriptores faciales de 128 valores). El navegador envía la DISTANCIA entre
-- los dos rostros y PostgreSQL decide si coinciden, según el umbral configurado.
--
--   distancia ≤ umbral (0.50)  → 'coincide'
--   distancia > umbral         → 'no_coincide'  (alerta para el guardia)
--   sin rostro en la cámara    → 'sin_rostro'
--   el alumno no tiene foto    → 'sin_foto'
--
-- La entrada ya quedó registrada: la verificación es un dato adicional que avisa
-- al guardia y queda en la bitácora. Las verificaciones no se pueden modificar.
--
-- Se puede ejecutar sobre una base ya instalada y repetir. No borra datos.
-- En Neon: SQL Editor → pegar este archivo → Run.
-- =============================================================================
SET search_path TO campus, public;

-- -----------------------------------------------------------------------------
-- 1. Tabla de verificaciones (una por registro de entrada del kiosco)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS verificaciones_faciales (
    id_verificacion  BIGSERIAL     PRIMARY KEY,
    id_registro      BIGINT        NOT NULL UNIQUE REFERENCES registro_accesos(id_registro),
    id_persona       INT           NOT NULL REFERENCES personas(id_persona),
    distancia        NUMERIC(5, 3),                    -- NULL si no hubo rostro o foto
    similitud        NUMERIC(5, 1),                    -- 0 a 100 %
    resultado        VARCHAR(11)   NOT NULL,
    fecha_hora       TIMESTAMPTZ   NOT NULL DEFAULT now(),
    CONSTRAINT ck_verif_resultado CHECK (resultado IN ('coincide', 'no_coincide', 'sin_rostro', 'sin_foto')),
    CONSTRAINT ck_verif_distancia CHECK (distancia IS NULL OR distancia BETWEEN 0 AND 2)
);
CREATE INDEX IF NOT EXISTS ix_verif_fecha ON verificaciones_faciales (fecha_hora DESC);

-- Igual que la bitácora: no se modifica ni se borra (reutiliza la función de 02)
DROP TRIGGER IF EXISTS trg_verificacion_inmutable ON verificaciones_faciales;
CREATE TRIGGER trg_verificacion_inmutable
    BEFORE UPDATE OR DELETE ON verificaciones_faciales
    FOR EACH ROW EXECUTE FUNCTION tg_bitacora_inmutable();

-- -----------------------------------------------------------------------------
-- 2. Parámetro: umbral de distancia para considerar que es la misma persona
-- -----------------------------------------------------------------------------
INSERT INTO configuracion (clave, valor, descripcion) VALUES
('facial_umbral', '0.50', 'Reconocimiento facial: distancia máxima para considerar que el rostro coincide (0.4 estricto – 0.6 tolerante)')
ON CONFLICT (clave) DO NOTHING;

-- -----------------------------------------------------------------------------
-- 3. Registrar la verificación facial de una entrada del kiosco
--   p_id_registro  registro que devolvió fn_kiosco_registrar
--   p_distancia    distancia entre el rostro de la cámara y la foto (NULL = sin rostro)
--   p_usuario      usuario del kiosco (debe ser el mismo que registró la entrada)
-- Devuelve el resultado y la similitud en porcentaje.
-- -----------------------------------------------------------------------------
DROP FUNCTION IF EXISTS fn_registrar_verificacion(BIGINT, NUMERIC, INT);   -- versión de prueba anterior
CREATE OR REPLACE FUNCTION fn_registrar_verificacion(
    p_id_registro BIGINT,
    p_distancia   DOUBLE PRECISION,
    p_usuario     INT)
RETURNS TABLE (resultado TEXT, similitud NUMERIC, mensaje TEXT)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = campus, public AS $$
#variable_conflict use_column
DECLARE
    v_reg     campus.registro_accesos;
    v_umbral  NUMERIC := coalesce((SELECT valor::numeric FROM configuracion WHERE clave = 'facial_umbral'), 0.50);
    v_res     TEXT;
    v_sim     NUMERIC;
BEGIN
    SELECT * INTO v_reg FROM registro_accesos r WHERE r.id_registro = p_id_registro;
    IF NOT FOUND OR v_reg.metodo <> 'kiosco' OR v_reg.resultado <> 'permitido' THEN
        RAISE EXCEPTION 'Solo se verifican entradas permitidas del kiosco' USING ERRCODE = 'GS050';
    END IF;
    IF v_reg.id_usuario IS DISTINCT FROM p_usuario THEN
        RAISE EXCEPTION 'La entrada la registró otro equipo' USING ERRCODE = 'GS051';
    END IF;
    IF v_reg.fecha_hora < now() - interval '5 minutes' THEN
        RAISE EXCEPTION 'La entrada ya no se puede verificar (más de 5 minutos)' USING ERRCODE = 'GS052';
    END IF;
    IF EXISTS (SELECT 1 FROM verificaciones_faciales v WHERE v.id_registro = p_id_registro) THEN
        RAISE EXCEPTION 'Esa entrada ya tiene verificación facial' USING ERRCODE = 'GS053';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM fotos_personas f WHERE f.id_persona = v_reg.id_persona) THEN
        v_res := 'sin_foto';                       -- solo hay imagen de ejemplo
    ELSIF p_distancia IS NULL THEN
        v_res := 'sin_rostro';
    ELSE
        -- Similitud: curva que vale 50 % justo en el umbral y se acerca a 100 % al bajar la distancia
        v_sim := round((100 / (1 + exp(12 * (p_distancia::numeric - v_umbral))))::numeric, 1);
        v_res := CASE WHEN p_distancia::numeric <= v_umbral THEN 'coincide' ELSE 'no_coincide' END;
    END IF;

    INSERT INTO verificaciones_faciales (id_registro, id_persona, distancia, similitud, resultado)
    VALUES (p_id_registro, v_reg.id_persona,
            CASE WHEN v_res IN ('coincide', 'no_coincide') THEN round(p_distancia::numeric, 3) END, v_sim, v_res);

    RETURN QUERY SELECT v_res, v_sim, CASE v_res
        WHEN 'coincide'    THEN 'El rostro coincide con la fotografía'
        WHEN 'no_coincide' THEN 'El rostro NO coincide con la fotografía: verifique la identidad'
        WHEN 'sin_rostro'  THEN 'No se detectó un rostro en la cámara'
        ELSE 'El alumno no tiene fotografía registrada' END;
END;
$$;

-- -----------------------------------------------------------------------------
-- 4. La bitácora muestra el resultado del rostro (columnas nuevas al final)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_bitacora AS
SELECT r.id_registro,
       r.fecha_hora,
       fecha_local(r.fecha_hora)                                       AS fecha,
       (r.fecha_hora AT TIME ZONE zona_horaria())::time(0)             AS hora,
       pt.nombre                                                       AS punto,
       r.id_punto,
       r.id_persona,
       r.id_credencial,
       coalesce(vp.nombre_completo, c.descripcion, '(desconocido)')    AS persona,
       coalesce(vp.tipo, CASE WHEN c.tipo = 'generica' THEN 'Pase genérico' END) AS tipo,
       r.metodo, r.evento, r.resultado, r.motivo, r.dato_leido,
       u.usuario                                                       AS operador,
       vf.resultado                                                    AS rostro,
       vf.similitud                                                    AS rostro_similitud
  FROM registro_accesos r
  JOIN puntos_acceso pt              ON pt.id_punto = r.id_punto
  LEFT JOIN vw_personas vp           ON vp.id_persona = r.id_persona
  LEFT JOIN credenciales c           ON c.id_credencial = r.id_credencial
  LEFT JOIN usuarios u               ON u.id_usuario = r.id_usuario
  LEFT JOIN verificaciones_faciales vf ON vf.id_registro = r.id_registro;

-- Alertas del día para el panel: rostros que no coincidieron
CREATE OR REPLACE VIEW vw_alertas_faciales AS
SELECT b.id_registro, b.fecha_hora, b.hora, b.persona, b.punto, b.rostro_similitud, b.id_persona
  FROM vw_bitacora b
 WHERE b.rostro = 'no_coincide' AND b.fecha = fecha_local(now());

-- -----------------------------------------------------------------------------
-- 5. Permisos del rol de mínimo privilegio (si existe)
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_campus') THEN
        GRANT SELECT ON campus.verificaciones_faciales, campus.vw_bitacora, campus.vw_alertas_faciales TO app_campus;
        GRANT EXECUTE ON FUNCTION campus.fn_registrar_verificacion(BIGINT, DOUBLE PRECISION, INT) TO app_campus;
    END IF;
END $$;
