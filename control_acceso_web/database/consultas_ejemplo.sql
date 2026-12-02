-- =============================================================================
-- Control de Acceso Campus ITVH  ·  consultas_ejemplo.sql
-- Consultas de ejemplo en PostgreSQL sobre la base del proyecto (esquema campus).
--
-- Solo LEEN datos, salvo la sección 6, que corre dentro de BEGIN … ROLLBACK
-- y no deja nada guardado. Se pueden ejecutar en Neon (SQL Editor) una por una:
-- seleccione la consulta y presione Run.
-- =============================================================================
SET search_path TO campus, public;


-- =============================================================================
-- 1. CONSULTAS BÁSICAS (SELECT, WHERE, ORDER BY, LIMIT)
-- =============================================================================

-- 1.1 Alumnos de prueba y del equipo, ordenados por número de control
SELECT a.numero_control, p.nombre, p.apellido_paterno, p.apellido_materno, a.semestre, p.activo
  FROM alumnos a
  JOIN personas p ON p.id_persona = a.id_persona
 WHERE a.numero_control LIKE '1000000%' OR a.numero_control LIKE '2000000%'
 ORDER BY a.numero_control;

-- 1.2 Personas dadas de baja (baja lógica: activo = FALSE)
SELECT id_persona, nombre, apellido_paterno, fecha_alta::date AS alta
  FROM personas
 WHERE NOT activo
 ORDER BY apellido_paterno;

-- 1.3 Los 10 movimientos más recientes de la bitácora
SELECT fecha_hora, punto, persona, metodo, evento, resultado, motivo
  FROM vw_bitacora
 ORDER BY fecha_hora DESC
 LIMIT 10;


-- =============================================================================
-- 2. JOIN ENTRE VARIAS TABLAS
-- =============================================================================

-- 2.1 Alumnos con su carrera y el estado de su credencial
--     (estado_credencial es una función del proyecto: vigente, vencida, inactiva…)
SELECT a.numero_control,
       concat_ws(' ', p.nombre, p.apellido_paterno, p.apellido_materno) AS alumno,
       ca.nombre                                                       AS carrera,
       c.token                                                         AS qr,
       estado_credencial(c)                                            AS estado
  FROM alumnos a
  JOIN personas p      ON p.id_persona = a.id_persona
  JOIN carreras ca     ON ca.id_carrera = a.id_carrera
  JOIN credenciales c  ON c.id_persona = a.id_persona
 ORDER BY a.numero_control;

-- 2.2 Docentes y personal con su departamento y puesto
SELECT e.numero_empleado,
       concat_ws(' ', p.nombre, p.apellido_paterno) AS empleado,
       d.nombre                                     AS departamento,
       e.puesto
  FROM empleados e
  JOIN personas p      ON p.id_persona = e.id_persona
  JOIN departamentos d ON d.id_departamento = e.id_departamento
 ORDER BY d.nombre, p.apellido_paterno;

-- 2.3 LEFT JOIN: personas que NO tienen fotografía (el kiosco no las reconoce)
SELECT p.id_persona, concat_ws(' ', p.nombre, p.apellido_paterno) AS persona, t.nombre AS tipo
  FROM personas p
  JOIN tipos_persona t       ON t.id_tipo = p.id_tipo
  LEFT JOIN fotos_personas f ON f.id_persona = p.id_persona
 WHERE f.id_persona IS NULL
 ORDER BY t.nombre, persona;

-- 2.4 Qué puertas puede usar cada perfil de acceso y con qué horario
SELECT pa.nombre AS perfil, pt.nombre AS puerta, h.nombre AS horario
  FROM perfiles_acceso pa
  JOIN perfil_puntos pp  ON pp.id_perfil = pa.id_perfil
  JOIN puntos_acceso pt  ON pt.id_punto = pp.id_punto
  LEFT JOIN horarios h   ON h.id_horario = pa.id_horario
 ORDER BY pa.nombre, pt.nombre;


-- =============================================================================
-- 3. AGRUPACIONES (GROUP BY, HAVING, COUNT, FILTER)
-- =============================================================================

-- 3.1 Alumnos por carrera
SELECT ca.nombre AS carrera, count(*) AS alumnos
  FROM alumnos a
  JOIN carreras ca ON ca.id_carrera = a.id_carrera
 GROUP BY ca.nombre
 ORDER BY alumnos DESC;

-- 3.2 Accesos de hoy por puerta: permitidos y denegados en columnas separadas
SELECT punto,
       count(*) FILTER (WHERE resultado = 'permitido') AS permitidos,
       count(*) FILTER (WHERE resultado = 'denegado')  AS denegados,
       count(*)                                        AS total
  FROM vw_bitacora
 WHERE fecha = fecha_local(now())
 GROUP BY punto
 ORDER BY total DESC;

-- 3.3 Motivos de rechazo más frecuentes (de todos los días)
SELECT motivo, count(*) AS veces
  FROM registro_accesos
 WHERE resultado = 'denegado'
 GROUP BY motivo
 ORDER BY veces DESC;

-- 3.4 HAVING: personas a las que se les negó el acceso 2 veces o más
SELECT persona, count(*) AS rechazos, max(fecha_hora) AS ultimo_rechazo
  FROM vw_bitacora
 WHERE resultado = 'denegado' AND id_persona IS NOT NULL
 GROUP BY persona
HAVING count(*) >= 2
 ORDER BY rechazos DESC;

-- 3.5 Cómo se registran las entradas: QR, número de control, NIP, manual o kiosco
SELECT metodo, count(*) AS registros,
       round(100.0 * count(*) / sum(count(*)) OVER (), 1) AS porcentaje
  FROM registro_accesos
 GROUP BY metodo
 ORDER BY registros DESC;


-- =============================================================================
-- 4. SUBCONSULTAS, EXISTS Y CTE (WITH)
-- =============================================================================

-- 4.1 Subconsulta: alumnos que nunca han registrado una entrada
SELECT a.numero_control, concat_ws(' ', p.nombre, p.apellido_paterno) AS alumno
  FROM alumnos a
  JOIN personas p ON p.id_persona = a.id_persona
 WHERE NOT EXISTS (SELECT 1 FROM registro_accesos r
                    WHERE r.id_persona = a.id_persona AND r.resultado = 'permitido')
 ORDER BY a.numero_control;

-- 4.2 Subconsulta en el SELECT: cada alumno del equipo con su última entrada
SELECT a.numero_control,
       concat_ws(' ', p.nombre, p.apellido_paterno) AS alumno,
       (SELECT max(r.fecha_hora) FROM registro_accesos r
         WHERE r.id_persona = a.id_persona AND r.evento = 'entrada') AS ultima_entrada
  FROM alumnos a
  JOIN personas p ON p.id_persona = a.id_persona
 WHERE a.numero_control LIKE '1000000%'
 ORDER BY a.numero_control;

-- 4.3 CTE: credenciales que vencen en los próximos 30 días
WITH por_vencer AS (
    SELECT c.id_credencial, c.token, c.id_persona, c.vigencia_fin
      FROM credenciales c
     WHERE c.activa
       AND c.vigencia_fin BETWEEN now() AND now() + interval '30 days'
)
SELECT v.token, concat_ws(' ', p.nombre, p.apellido_paterno) AS persona,
       v.vigencia_fin::date AS vence,
       v.vigencia_fin::date - current_date AS dias_restantes
  FROM por_vencer v
  LEFT JOIN personas p ON p.id_persona = v.id_persona
 ORDER BY v.vigencia_fin;

-- 4.4 CTE: tiempo que cada persona pasó hoy en el campus (de la vista de asistencia)
WITH hoy AS (
    SELECT persona, tipo, hora_llegada, hora_salida, tiempo_en_campus, estado
      FROM vw_asistencia
     WHERE fecha = fecha_local(now())
)
SELECT * FROM hoy ORDER BY hora_llegada;


-- =============================================================================
-- 5. FUNCIONES DE VENTANA, CASE Y FECHAS
-- =============================================================================

-- 5.1 Número de movimiento de cada persona en el día (ROW_NUMBER)
SELECT persona, fecha, hora, evento,
       row_number() OVER (PARTITION BY id_persona, fecha ORDER BY fecha_hora) AS movimiento
  FROM vw_bitacora
 WHERE resultado = 'permitido' AND id_persona IS NOT NULL
 ORDER BY fecha DESC, persona, movimiento
 LIMIT 30;

-- 5.2 Accesos por hora del día (para ver las horas pico)
SELECT extract(hour FROM fecha_hora AT TIME ZONE zona_horaria())::int AS hora,
       count(*) AS accesos
  FROM registro_accesos
 WHERE resultado = 'permitido'
 GROUP BY hora
 ORDER BY hora;

-- 5.3 CASE: semáforo de las credenciales según los días que les quedan
SELECT c.token,
       coalesce(concat_ws(' ', p.nombre, p.apellido_paterno), c.descripcion) AS titular,
       c.vigencia_fin::date AS vence,
       CASE
           WHEN NOT c.activa                          THEN 'Desactivada'
           WHEN c.vigencia_fin IS NULL                THEN 'Sin vencimiento'
           WHEN c.vigencia_fin < now()                THEN 'Vencida'
           WHEN c.vigencia_fin < now() + interval '7 days' THEN 'Vence esta semana'
           ELSE 'Vigente'
       END AS semaforo
  FROM credenciales c
  LEFT JOIN personas p ON p.id_persona = c.id_persona
 ORDER BY c.vigencia_fin NULLS LAST;

-- 5.4 Reconocimiento facial: similitud promedio por alumno y modo
--     (verificacion = tecleó su número; identificacion = solo su rostro)
SELECT concat_ws(' ', p.nombre, p.apellido_paterno) AS alumno,
       v.modo,
       count(*)                     AS veces,
       round(avg(v.similitud), 1)   AS similitud_promedio,
       count(*) FILTER (WHERE v.resultado = 'no_coincide') AS no_coincide
  FROM verificaciones_faciales v
  JOIN personas p ON p.id_persona = v.id_persona
 GROUP BY alumno, v.modo
 ORDER BY alumno, v.modo;


-- =============================================================================
-- 6. USAR LAS FUNCIONES DEL PROYECTO (dentro de una transacción que se deshace)
--    Ejecute las líneas de BEGIN a ROLLBACK juntas: así se ve el resultado,
--    pero la bitácora no guarda nada.
-- =============================================================================
BEGIN;

-- 6.1 ¿Puede entrar el alumno 20000001 por la puerta 1? (caseta, por número de control)
SELECT resultado, evento, mensaje, persona
  FROM fn_registrar_acceso('numero', '20000001', 1);

-- 6.2 El alumno 20000003 está dado de baja: debe salir denegado con su motivo
SELECT resultado, mensaje, persona
  FROM fn_registrar_acceso('numero', '20000003', 1);

-- 6.3 ¿Su horario le permite entrar ahora? (función auxiliar)
SELECT a.numero_control, h.nombre AS horario, horario_permite(h.id_horario) AS puede_ahora
  FROM alumnos a
  JOIN credenciales c    ON c.id_persona = a.id_persona
  JOIN perfiles_acceso pa ON pa.id_perfil = c.id_perfil
  LEFT JOIN horarios h   ON h.id_horario = coalesce(c.id_horario, pa.id_horario)
 WHERE a.numero_control LIKE '2000000%'
 ORDER BY a.numero_control;

ROLLBACK;


-- =============================================================================
-- 7. CONSULTAS SOBRE LA PROPIA BASE (catálogo de PostgreSQL)
-- =============================================================================

-- 7.1 Cuántas filas tiene cada tabla del esquema campus (aproximado)
SELECT relname AS tabla, n_live_tup AS filas
  FROM pg_stat_user_tables
 WHERE schemaname = 'campus'
 ORDER BY relname;

-- 7.2 Funciones y procedimientos del proyecto
SELECT routine_type AS tipo, routine_name AS nombre
  FROM information_schema.routines
 WHERE routine_schema = 'campus'
 ORDER BY tipo, nombre;

-- 7.3 Triggers y la tabla que vigila cada uno
SELECT DISTINCT trigger_name AS trigger, event_object_table AS tabla, action_timing AS momento
  FROM information_schema.triggers
 WHERE trigger_schema = 'campus'
 ORDER BY tabla, trigger;
