#!/usr/bin/env bash
# Respaldo diario de la base y de los adjuntos, en el propio servidor.
#
# Lo lanza rrhh-itsanet-respaldo.timer cada madrugada (02:30, hora de
# Ecuador). También se puede correr a mano:
#
#     sudo bash despliegue/respaldo_diario.sh
#
# Deja en ~/bryan/rrhh_datos/respaldos/:
#   · rrhh_diario_AAAA-MM-DD.sql.gz      la base completa (se guardan 14 días)
#   · adjuntos_diario_AAAA-MM-DD.tar.gz  certificados, escaneos y fotos (7 días)
#
# Solo legibles por el dueño de la carpeta (permisos 600). La vigilancia de
# cada mañana avisa a TI si falta el de anoche. Copiarlos fuera del servidor,
# cifrados, es la fase 2: mientras tanto, si el disco se daña, se pierden.
#
# Los respaldos que hace actualizar.sh (rrhh_antes_de_actualizar_*) no se
# tocan: se conservan hasta que alguien los borre.

set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
DATOS="$(dirname "$RAIZ")/rrhh_datos"
RESPALDOS="$DATOS/respaldos"
DUENO="$(stat -c %U "$RAIZ")"
GRUPO="$(id -gn "$DUENO")"
HOY="$(date +%F)"
BASE_DIAS=14
ADJUNTOS_DIAS=7

[ "$(id -u)" = 0 ] || { echo "Se corre como root (lo hace el temporizador, o con sudo)." >&2; exit 1; }
install -d -m 700 -o "$DUENO" -g "$GRUPO" "$RESPALDOS"
umask 077

# --------------------------------------------------------------- la base
DESTINO="$RESPALDOS/rrhh_diario_$HOY.sql.gz"
TEMPORAL="$DESTINO.parcial"
mysqldump --single-transaction --routines --triggers --events rrhh | gzip -6 > "$TEMPORAL"
gzip -t "$TEMPORAL"
# Un respaldo de una base con datos nunca pesa menos de unos KB: si salió
# casi vacío, algo falló aunque mysqldump no lo dijera.
[ "$(stat -c %s "$TEMPORAL")" -gt 1024 ] || { rm -f "$TEMPORAL"; echo "El respaldo salió vacío." >&2; exit 1; }
mv -f "$TEMPORAL" "$DESTINO"
chown "$DUENO:$GRUPO" "$DESTINO"; chmod 600 "$DESTINO"
echo "Base: $DESTINO ($(du -h "$DESTINO" | cut -f1))"

# ----------------------------------------------------------- los adjuntos
if [ -d "$DATOS/adjuntos" ]; then
  NECESITA=$(du -sk "$DATOS/adjuntos" | cut -f1)                 # KB, sin comprimir
  LIBRE=$(df -Pk "$RESPALDOS" | awk 'NR==2 {print $4}')
  if [ "$LIBRE" -gt $((NECESITA * 2 + 1048576)) ]; then
    A="$RESPALDOS/adjuntos_diario_$HOY.tar.gz"
    tar -czf "$A.parcial" -C "$DATOS" adjuntos
    mv -f "$A.parcial" "$A"
    chown "$DUENO:$GRUPO" "$A"; chmod 600 "$A"
    echo "Adjuntos: $A ($(du -h "$A" | cut -f1))"
  else
    echo "AVISO: no hay espacio para respaldar los adjuntos hoy (la base sí se respaldó)." >&2
  fi
fi

# --------------------------------------------------- se borran los viejos
# Solo los diarios de este script, y siempre quedan los N más recientes.
ls -1t "$RESPALDOS"/rrhh_diario_*.sql.gz 2>/dev/null | tail -n +$((BASE_DIAS + 1)) | xargs -r rm -f --
ls -1t "$RESPALDOS"/adjuntos_diario_*.tar.gz 2>/dev/null | tail -n +$((ADJUNTOS_DIAS + 1)) | xargs -r rm -f --
rm -f "$RESPALDOS"/*.parcial
echo "Respaldos diarios guardados: $(ls -1 "$RESPALDOS"/rrhh_diario_*.sql.gz | wc -l) de la base."
