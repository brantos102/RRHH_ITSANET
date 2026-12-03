-- =====================================================================
-- 0024 · Vigilancia del servidor e informe de calidad de datos
--
-- Cada mañana el servidor se revisa solo: que el sistema responda, el
-- espacio en disco, el respaldo de anoche, los correos que fallaron, el
-- certificado y las tareas programadas. Cada lunes se arma el informe de
-- calidad de los datos para Talento Humano. Aquí queda el resultado de
-- cada revisión, para verlo en Administración › Salud del sistema y para
-- comparar una semana con la anterior.
--
-- Guarda solo resultados y conteos: ni nombres, ni cédulas, ni correos.
-- Idempotente.
-- =====================================================================

CREATE TABLE IF NOT EXISTS vigilancia (
  id BIGINT NOT NULL AUTO_INCREMENT,
  tipo VARCHAR(12) NOT NULL COMMENT 'servidor | calidad',
  creado_en DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  estado VARCHAR(12) NOT NULL COMMENT 'ok | advertencia | critico',
  resultados JSON NOT NULL COMMENT 'Lista de revisiones o de indicadores, solo conteos',
  origen VARCHAR(12) NOT NULL DEFAULT 'programada' COMMENT 'programada | manual',
  avisados INT NOT NULL DEFAULT 0 COMMENT 'Correos enviados con este resultado',
  PRIMARY KEY (id),
  KEY idx_vigilancia_tipo_fecha (tipo, creado_en),
  CONSTRAINT vigilancia_tipo_valido CHECK (tipo IN ('servidor', 'calidad')),
  CONSTRAINT vigilancia_estado_valido CHECK (estado IN ('ok', 'advertencia', 'critico'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='Resultado de la vigilancia diaria del servidor y del informe semanal de calidad de datos.';

INSERT INTO app_config (clave, valor, descripcion)
VALUES ('ti_correos', '',
        'Correos de TI (separados por coma) que reciben la vigilancia diaria del servidor')
ON DUPLICATE KEY UPDATE clave = clave;
