-- =============================================================================
-- Control de Acceso Campus ITVH  ·  08_datos_prueba.sql
-- DATOS PARA PRUEBAS: cinco alumnos con números de control fáciles, uno por cada
-- caso que se quiere revisar en la caseta y en el kiosco.
--
--   No. control  Nombre en pantalla                  Resultado esperado
--   20000001     Prueba 01 Acceso Permitido          Entrada permitida (cualquier día y hora)
--   20000002     Prueba 02 Credencial Desactivada    Denegado: credencial desactivada
--   20000003     Prueba 03 Dado de Baja              Denegado: alumno dado de baja
--   20000004     Prueba 04 Fuera de Horario          Denegado: fuera del horario permitido
--   20000005     Prueba 05 Credencial Vencida        Denegado: credencial vencida
--
--   * No tienen NIP: en la caseta se registran solo con su número de control
--     (pestaña "No. de control"), igual que en el kiosco.
--   * Todos pueden usar el Acceso principal (peatonal); los alumnos no tienen
--     permiso en el Acceso vehicular.
--   * La credencial de 20000003 se deja activa a propósito: así se comprueba que
--     la persona dada de baja no entra aunque su credencial siga activa.
--   * El código de su QR es ITVH-20000001 … ITVH-20000005 (caseta → "Teclear código").
--
-- Además cambia a 12345678 la contraseña de los usuarios que todavía tienen la
-- contraseña de demostración Campus#2026.
--
-- Se puede ejecutar sobre una base ya instalada y repetir cuantas veces se quiera:
-- no borra datos y deja a los cinco alumnos otra vez en su estado de prueba.
-- En Neon: SQL Editor → pegar este archivo → Run.
-- =============================================================================
SET search_path TO campus, public;

-- Horarios de prueba ------------------------------------------------------------
INSERT INTO horarios (nombre, descripcion) VALUES
('Pruebas 24 h',          'Pruebas: permite el acceso todos los días a cualquier hora'),
('Sin acceso (pruebas)',  'Pruebas: horario sin franjas, nunca permite entrar')
ON CONFLICT (nombre) DO NOTHING;

INSERT INTO horario_franjas (id_horario, dia_semana, hora_inicio, hora_fin)
SELECT h.id_horario, d, time '00:00', time '23:59:59'
  FROM horarios h, generate_series(1, 7) d
 WHERE h.nombre = 'Pruebas 24 h'
ON CONFLICT (id_horario, dia_semana, hora_inicio) DO NOTHING;

-- Alumnos de prueba ---------------------------------------------------------------
DO $$
DECLARE
    v_tipo     SMALLINT := (SELECT id_tipo FROM tipos_persona WHERE clave = 'ALU');
    v_carrera  SMALLINT := (SELECT id_carrera FROM carreras WHERE clave = 'ISC');
    v_perfil   SMALLINT := (SELECT id_perfil FROM perfiles_acceso WHERE nombre = 'Alumno');
    v_24h      INT      := (SELECT id_horario FROM horarios WHERE nombre = 'Pruebas 24 h');
    v_nunca    INT      := (SELECT id_horario FROM horarios WHERE nombre = 'Sin acceso (pruebas)');
    v_persona  INT;
    r          RECORD;
BEGIN
    FOR r IN
        SELECT * FROM (VALUES
            -- control,    nombre,      ap. paterno,    ap. materno,     activo, cred. activa, horario, vencida
            ('20000001', 'Prueba 01', 'Acceso',       'Permitido',     TRUE,  TRUE,  'normal', FALSE),
            ('20000002', 'Prueba 02', 'Credencial',   'Desactivada',   TRUE,  FALSE, 'normal', FALSE),
            ('20000003', 'Prueba 03', 'Dado',         'de Baja',       FALSE, TRUE,  'normal', FALSE),
            ('20000004', 'Prueba 04', 'Fuera',        'de Horario',    TRUE,  TRUE,  'nunca',  FALSE),
            ('20000005', 'Prueba 05', 'Credencial',   'Vencida',       TRUE,  TRUE,  'normal', TRUE)
        ) AS t(control, nombre, ap_pat, ap_mat, activo, cred_activa, horario, vencida)
    LOOP
        -- La persona: se crea la primera vez; después solo se restablece su estado
        SELECT a.id_persona INTO v_persona FROM alumnos a WHERE a.numero_control = r.control;
        IF v_persona IS NULL THEN
            INSERT INTO personas (id_tipo, nombre, apellido_paterno, apellido_materno, correo, activo)
            VALUES (v_tipo, r.nombre, r.ap_pat, r.ap_mat, 'l' || r.control || '@villahermosa.tecnm.mx', r.activo)
            RETURNING id_persona INTO v_persona;
            INSERT INTO alumnos (id_persona, numero_control, id_carrera, semestre)
            VALUES (v_persona, r.control, v_carrera, 5);
        ELSE
            UPDATE personas SET nombre = r.nombre, apellido_paterno = r.ap_pat, apellido_materno = r.ap_mat,
                                activo = r.activo
             WHERE id_persona = v_persona;
        END IF;

        -- Su credencial, con un código QR fácil de teclear: ITVH-<número de control>
        INSERT INTO credenciales (token, tipo, id_persona, id_perfil)
        VALUES ('ITVH-' || r.control, 'personal', v_persona, v_perfil)
        ON CONFLICT (token) DO NOTHING;

        UPDATE credenciales
           SET activa          = r.cred_activa,
               id_persona      = v_persona,
               nip_hash        = NULL,                 -- sin NIP
               id_horario      = CASE r.horario WHEN 'nunca' THEN v_nunca ELSE v_24h END,
               vigencia_inicio = CASE WHEN r.vencida THEN now() - interval '180 days'
                                      ELSE now() - interval '1 day' END,
               vigencia_fin    = CASE WHEN r.vencida THEN now() - interval '1 day'
                                      ELSE now() + interval '2 years' END
         WHERE token = 'ITVH-' || r.control;
    END LOOP;
END $$;

-- Contraseñas para pruebas -----------------------------------------------------------
-- Solo cambia a los usuarios que siguen con la contraseña de demostración Campus#2026.
UPDATE usuarios
   SET password_hash = cifrar('12345678')
 WHERE password_hash = public.crypt('Campus#2026', password_hash);

-- Resultado: los cinco alumnos de prueba y el estado de su credencial
SELECT a.numero_control, p.nombre_completo, p.activo AS persona_activa,
       c.token, c.estado AS credencial, c.horario
  FROM alumnos a
  JOIN vw_personas p     ON p.id_persona = a.id_persona
  JOIN vw_credenciales c ON c.id_persona = a.id_persona AND c.token LIKE 'ITVH-2000000_'
 WHERE a.numero_control LIKE '2000000_'
 ORDER BY a.numero_control;
