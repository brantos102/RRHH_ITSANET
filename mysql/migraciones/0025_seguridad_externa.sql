-- =====================================================================
-- 0025 · Personal de seguridad de una empresa contratada
--
-- Los guardias de garita (área Seguridad Corporativa) son empleados de
-- otra empresa. En este sistema no piden permisos ni vacaciones, no tienen
-- ficha laboral ni jefe, y no cuentan en la planilla: solo habilitan
-- salidas por permiso y registran al personal temporal. Lo que hacen queda
-- a su nombre y lo auditan Talento Humano y Finanzas.
--
-- De ellos se guarda lo mínimo para identificarlos y auditarlos: cédula,
-- nombre, correo para entrar, sede y la empresa a la que pertenecen.
-- Idempotente.
-- =====================================================================

DELIMITER $$

DROP PROCEDURE IF EXISTS _migracion_0025 $$
CREATE PROCEDURE _migracion_0025()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'users'
                    AND column_name = 'empresa_externa') THEN
    ALTER TABLE users
      ADD COLUMN empresa_externa VARCHAR(120) NULL
        COMMENT 'Empresa de seguridad a la que pertenece el guardia (personal externo). Nulo en el personal propio.';
  END IF;
END $$

CALL _migracion_0025() $$
DROP PROCEDURE IF EXISTS _migracion_0025 $$

DELIMITER ;
