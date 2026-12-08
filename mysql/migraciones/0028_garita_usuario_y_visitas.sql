-- =====================================================================
-- 0028 · Guardias con usuario y contraseña; visitas por tipo y con placa
--
-- 1. Los guardias son de una empresa contratada y rotan; muchos no tienen
--    un correo al que llegue el código de acceso. Pueden entrar con un
--    USUARIO y una CONTRASEÑA propios (la contraseña se guarda cifrada con
--    scrypt, nunca en claro). Un guardia nuevo puede pedir su acceso desde
--    la pantalla de ingreso; queda inactivo hasta que Talento Humano lo
--    aprueba.
-- 2. Visitas: de qué tipo es (courier que retira paquetes, cliente,
--    proveedor, evaluación de la empresa, otro) y la placa del vehículo, que
--    es lo que se anota en la garita cuando viene un camión de reparto.
--
-- Idempotente.
-- =====================================================================

DELIMITER $$

DROP PROCEDURE IF EXISTS _migracion_0028 $$
CREATE PROCEDURE _migracion_0028()
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'users'
                    AND column_name = 'usuario') THEN
    ALTER TABLE users
      ADD COLUMN usuario VARCHAR(40) NULL
        COMMENT 'Usuario para entrar con contraseña (guardias). Nulo: entra con cédula y código.',
      ADD COLUMN contrasena_hash VARCHAR(200) NULL COMMENT 'scrypt$n$r$p$sal$hash. Nunca la contraseña en claro.',
      ADD COLUMN contrasena_temporal BOOLEAN NOT NULL DEFAULT FALSE
        COMMENT 'La puso Talento Humano: se cambia en el primer ingreso.',
      ADD COLUMN acceso_solicitado_en DATETIME(6) NULL
        COMMENT 'El guardia pidió acceso desde la pantalla de ingreso; espera aprobación.',
      ADD CONSTRAINT users_usuario_key UNIQUE (usuario);
  END IF;

  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'visitors'
                    AND column_name = 'tipo_visita') THEN
    ALTER TABLE visitors
      ADD COLUMN tipo_visita VARCHAR(20) NULL
        COMMENT 'courier | cliente | proveedor | evaluacion | otro',
      ADD COLUMN placa VARCHAR(12) NULL COMMENT 'Placa del vehículo, si vino en uno',
      ADD CONSTRAINT visitors_tipo_valido
        CHECK (tipo_visita IS NULL OR tipo_visita IN ('courier', 'cliente', 'proveedor', 'evaluacion', 'otro'));
  END IF;
END $$

CALL _migracion_0028() $$
DROP PROCEDURE IF EXISTS _migracion_0028 $$

DELIMITER ;
