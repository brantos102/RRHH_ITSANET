-- =====================================================================
-- 0026 · Cuenta de garita compartida y guardia de turno
--
-- Los guardias de la contratista rotan: crear y mantener un usuario por
-- guardia no es práctico. Una CUENTA DE GARITA (compartida) queda abierta en
-- la tableta de la garita y cada guardia, al empezar su turno, elige su
-- nombre de una lista (o se registra una vez, la primera). Cada salida,
-- retorno, visita y jornada temporal guarda la cuenta Y el guardia de turno,
-- para que Talento Humano y Finanzas sepan quién lo registró.
--
-- Idempotente.
-- =====================================================================

CREATE TABLE IF NOT EXISTS miembros_garita (
  id CHAR(36) NOT NULL DEFAULT (UUID()),
  cuenta_id CHAR(36) NOT NULL COMMENT 'La cuenta de garita compartida (users, rol guardia)',
  nombre VARCHAR(120) NOT NULL,
  cedula VARCHAR(10) NULL COMMENT 'Opcional: ayuda a distinguir a dos guardias con el mismo nombre',
  activo BOOLEAN NOT NULL DEFAULT TRUE,
  registrado_desde VARCHAR(16) NOT NULL DEFAULT 'garita' COMMENT 'garita | talento_humano',
  creado_en DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  ultimo_turno_en DATETIME(6) NULL,
  PRIMARY KEY (id),
  CONSTRAINT miembros_garita_nombre_unico UNIQUE (cuenta_id, nombre),
  CONSTRAINT miembros_garita_cuenta_fkey FOREIGN KEY (cuenta_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT miembros_garita_origen_valido CHECK (registrado_desde IN ('garita', 'talento_humano'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='Guardias que usan una cuenta de garita compartida. Solo nombre y, si se quiere, cédula.';

DELIMITER $$

DROP PROCEDURE IF EXISTS _migracion_0026 $$
CREATE PROCEDURE _migracion_0026()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'users'
                    AND column_name = 'cuenta_compartida') THEN
    ALTER TABLE users
      ADD COLUMN cuenta_compartida BOOLEAN NOT NULL DEFAULT FALSE
        COMMENT 'Cuenta de garita que usan varios guardias: cada uno elige su nombre al empezar el turno.';
  END IF;

  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'sesiones'
                    AND column_name = 'miembro_garita_id') THEN
    ALTER TABLE sesiones
      ADD COLUMN miembro_garita_id CHAR(36) NULL COMMENT 'Guardia de turno en una cuenta compartida',
      ADD CONSTRAINT sesiones_miembro_fkey
        FOREIGN KEY (miembro_garita_id) REFERENCES miembros_garita(id) ON DELETE SET NULL;
  END IF;

  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'access_logs'
                    AND column_name = 'miembro_garita_id') THEN
    ALTER TABLE access_logs
      ADD COLUMN miembro_garita_id CHAR(36) NULL COMMENT 'Guardia de turno que lo registró (cuenta compartida)',
      ADD CONSTRAINT access_logs_miembro_fkey
        FOREIGN KEY (miembro_garita_id) REFERENCES miembros_garita(id) ON DELETE SET NULL;
  END IF;

  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'jornadas_temporales'
                    AND column_name = 'miembro_entrada') THEN
    ALTER TABLE jornadas_temporales
      ADD COLUMN miembro_entrada CHAR(36) NULL COMMENT 'Guardia de turno que registró la entrada',
      ADD COLUMN miembro_salida CHAR(36) NULL COMMENT 'Guardia de turno que registró la salida',
      ADD CONSTRAINT jornadas_miembro_entrada_fkey
        FOREIGN KEY (miembro_entrada) REFERENCES miembros_garita(id) ON DELETE SET NULL,
      ADD CONSTRAINT jornadas_miembro_salida_fkey
        FOREIGN KEY (miembro_salida) REFERENCES miembros_garita(id) ON DELETE SET NULL;
  END IF;
END $$

CALL _migracion_0026() $$
DROP PROCEDURE IF EXISTS _migracion_0026 $$

DELIMITER ;
