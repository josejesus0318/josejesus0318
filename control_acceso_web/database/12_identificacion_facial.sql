-- =============================================================================
-- Control de Acceso Campus ITVH  ·  12_identificacion_facial.sql
-- IDENTIFICACIÓN SOLO CON EL ROSTRO en el kiosco de alumnos (requiere 10).
--
-- El alumno ya no necesita teclear su número de control: se para frente a la
-- cámara y el kiosco lo busca entre los alumnos que tienen fotografía.
--
--   1. El kiosco descarga los "descriptores" (128 números por rostro) de las
--      fotos registradas. Si una foto todavía no tiene descriptor, el kiosco lo
--      calcula una vez y lo guarda en descriptores_faciales.
--   2. Compara el rostro de la cámara con todos y elige el más parecido.
--   3. Si la distancia es menor o igual al umbral (facial_umbral), envía el
--      número de control y la distancia; fn_kiosco_por_rostro vuelve a comprobar
--      el umbral, registra la entrada con las reglas de siempre y guarda la
--      verificación con modo 'identificacion'.
--
-- Se puede ejecutar sobre una base ya instalada y repetir. No borra datos.
-- En Neon: SQL Editor → pegar este archivo → Run.
-- =============================================================================
SET search_path TO campus, public;

-- -----------------------------------------------------------------------------
-- 1. Descriptores faciales de las fotos (uno por persona)
--    foto_actualizada guarda la fecha de la foto con la que se calculó: si la
--    foto cambia, el descriptor queda viejo y el kiosco lo vuelve a calcular.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS descriptores_faciales (
    id_persona        INT          PRIMARY KEY REFERENCES fotos_personas(id_persona) ON DELETE CASCADE,
    descriptor        REAL[]       NOT NULL,
    foto_actualizada  TIMESTAMPTZ  NOT NULL,
    calculado         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT ck_descriptor_128 CHECK (array_length(descriptor, 1) = 128)
);

-- -----------------------------------------------------------------------------
-- 2. Las verificaciones distinguen cómo se usó el rostro:
--    'verificacion'   → el alumno tecleó su número y se comparó con su foto
--    'identificacion' → el alumno fue reconocido solo por su rostro
-- -----------------------------------------------------------------------------
ALTER TABLE verificaciones_faciales ADD COLUMN IF NOT EXISTS modo VARCHAR(14) NOT NULL DEFAULT 'verificacion';
ALTER TABLE verificaciones_faciales DROP CONSTRAINT IF EXISTS ck_verif_modo;
ALTER TABLE verificaciones_faciales ADD CONSTRAINT ck_verif_modo CHECK (modo IN ('verificacion', 'identificacion'));

-- -----------------------------------------------------------------------------
-- 3. Rostros que puede reconocer el kiosco: alumnos con fotografía
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_rostros_alumnos AS
SELECT a.id_persona, a.numero_control,
       concat_ws(' ', p.nombre, p.apellido_paterno, p.apellido_materno) AS nombre,
       f.actualizada                                                      AS foto_actualizada,
       CASE WHEN d.foto_actualizada = f.actualizada THEN d.descriptor END AS descriptor
  FROM alumnos a
  JOIN personas p        ON p.id_persona = a.id_persona
  JOIN fotos_personas f  ON f.id_persona = a.id_persona
  LEFT JOIN descriptores_faciales d ON d.id_persona = a.id_persona;

-- -----------------------------------------------------------------------------
-- 4. Registrar una entrada identificando al alumno por su rostro
--   p_numero_control  el alumno que el kiosco reconoció
--   p_distancia       distancia entre el rostro de la cámara y su foto
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_kiosco_por_rostro(
    p_numero_control TEXT,
    p_distancia      DOUBLE PRECISION,
    p_punto          INT,
    p_usuario        INT)
RETURNS TABLE (
    resultado       TEXT,
    mensaje         TEXT,
    id_persona      INT,
    persona         TEXT,
    numero_control  TEXT,
    carrera         TEXT,
    semestre        INT,
    hora            TEXT,
    id_registro     BIGINT,
    similitud       NUMERIC)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = campus, public AS $$
#variable_conflict use_column
DECLARE
    v_umbral NUMERIC := coalesce((SELECT valor::numeric FROM configuracion WHERE clave = 'facial_umbral'), 0.50);
    v_sim    NUMERIC;
    r        RECORD;
BEGIN
    IF p_distancia IS NULL OR p_distancia::numeric > v_umbral OR p_distancia < 0 THEN
        RAISE EXCEPTION 'Rostro no reconocido: escribe tu número de control' USING ERRCODE = 'GS054';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM alumnos a JOIN fotos_personas f USING (id_persona)
                    WHERE a.numero_control = p_numero_control) THEN
        RAISE EXCEPTION 'El alumno no tiene fotografía para reconocer su rostro' USING ERRCODE = 'GS055';
    END IF;

    -- Las mismas reglas que al teclear el número (credencial, baja, horario…)
    SELECT * INTO r FROM fn_kiosco_registrar(p_numero_control, p_punto, p_usuario);
    v_sim := round((100 / (1 + exp(12 * (p_distancia::numeric - v_umbral))))::numeric, 1);

    IF r.resultado = 'permitido' THEN
        INSERT INTO verificaciones_faciales (id_registro, id_persona, distancia, similitud, resultado, modo)
        VALUES (r.id_registro, r.id_persona, round(p_distancia::numeric, 3), v_sim, 'coincide', 'identificacion');
    END IF;

    RETURN QUERY SELECT r.resultado, r.mensaje, r.id_persona, r.persona, r.numero_control, r.carrera,
                        r.semestre, r.hora, r.id_registro, v_sim;
END;
$$;

-- -----------------------------------------------------------------------------
-- 5. Guardar el descriptor que calculó el kiosco para una foto
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_guardar_descriptor(
    p_id_persona       INT,
    p_descriptor       REAL[],
    p_foto_actualizada TIMESTAMPTZ)
RETURNS VOID
LANGUAGE plpgsql SECURITY DEFINER SET search_path = campus, public AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM fotos_personas f
                    WHERE f.id_persona = p_id_persona AND f.actualizada = p_foto_actualizada) THEN
        RETURN;                                      -- la foto cambió mientras tanto: se ignora
    END IF;
    INSERT INTO descriptores_faciales (id_persona, descriptor, foto_actualizada)
    VALUES (p_id_persona, p_descriptor, p_foto_actualizada)
    ON CONFLICT (id_persona) DO UPDATE
       SET descriptor = EXCLUDED.descriptor, foto_actualizada = EXCLUDED.foto_actualizada, calculado = now();
END;
$$;

-- -----------------------------------------------------------------------------
-- 6. La bitácora indica si el alumno fue identificado por su rostro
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
       vf.similitud                                                    AS rostro_similitud,
       vf.modo                                                         AS rostro_modo
  FROM registro_accesos r
  JOIN puntos_acceso pt              ON pt.id_punto = r.id_punto
  LEFT JOIN vw_personas vp           ON vp.id_persona = r.id_persona
  LEFT JOIN credenciales c           ON c.id_credencial = r.id_credencial
  LEFT JOIN usuarios u               ON u.id_usuario = r.id_usuario
  LEFT JOIN verificaciones_faciales vf ON vf.id_registro = r.id_registro;

-- -----------------------------------------------------------------------------
-- 7. Permisos del rol de mínimo privilegio (si existe)
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_campus') THEN
        GRANT SELECT ON campus.descriptores_faciales, campus.vw_rostros_alumnos, campus.vw_bitacora TO app_campus;
        GRANT EXECUTE ON FUNCTION campus.fn_kiosco_por_rostro(TEXT, DOUBLE PRECISION, INT, INT),
                                  campus.fn_guardar_descriptor(INT, REAL[], TIMESTAMPTZ) TO app_campus;
    END IF;
END $$;
