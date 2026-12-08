-- =====================================================================
-- 0027 · Código numérico de salida
--
-- Algunas tabletas de garita tienen una cámara que no logra leer el QR que
-- el colaborador muestra en su teléfono. Cada permiso aprobado tiene además
-- un código de 8 dígitos (junto al QR, en el sistema y en el correo) que el
-- guardia puede escribir: vale exactamente lo mismo que el QR y pasa por las
-- mismas comprobaciones (fechas, horas, ya usado) y la misma bitácora.
--
-- Tabla aparte para no tocar la tabla de solicitudes ni sus disparadores:
-- el código se crea la primera vez que se pide.
-- Idempotente.
-- =====================================================================

CREATE TABLE IF NOT EXISTS codigos_salida (
  request_id CHAR(36) NOT NULL,
  codigo CHAR(8) NOT NULL,
  creado_en DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (request_id),
  CONSTRAINT codigos_salida_codigo_unico UNIQUE (codigo),
  CONSTRAINT codigos_salida_request_fkey FOREIGN KEY (request_id) REFERENCES requests(id) ON DELETE CASCADE,
  CONSTRAINT codigos_salida_formato CHECK (REGEXP_LIKE(codigo, '^[1-9][0-9]{7}$'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='Código de 8 dígitos equivalente al QR de salida de un permiso aprobado.';
