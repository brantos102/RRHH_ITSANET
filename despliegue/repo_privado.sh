#!/usr/bin/env bash
# Prepara este servidor para traer el código cuando el repositorio de GitHub
# sea PRIVADO.
#
# Hoy el servidor hace «git pull» sin identificarse porque el repositorio es
# público. Al hacerlo privado, GitHub le pedirá credenciales y actualizar.sh
# dejará de funcionar. La solución es una «llave de despliegue»: una llave
# SSH que vive solo en este servidor y que GitHub acepta SOLO PARA LEER este
# repositorio (no puede subir cambios ni ver otros repositorios).
#
#     bash despliegue/repo_privado.sh            # 1. crea la llave y la muestra
#     bash despliegue/repo_privado.sh --probar   # 2. la prueba y cambia el origen
#
# Entre el paso 1 y el 2, en GitHub: el repositorio › Settings › Deploy keys ›
# Add deploy key, pegar la llave y NO marcar «Allow write access».
#
# No toca IV ITSANET ni otros repositorios: crea su propia llave y su propio
# alias («github-rrhh») en ~/.ssh/config, y solo cambia el origen de ESTE
# repositorio, y solo si la prueba sale bien. Se puede repetir sin riesgo.

set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
LLAVE="$HOME/.ssh/rrhh_itsanet_github"
ALIAS="github-rrhh"
CONFIG="$HOME/.ssh/config"
# Huella pública de GitHub (docs.github.com › «GitHub's SSH key fingerprints»).
# Si la que responde no es esta, alguien está en medio: no se continúa.
HUELLA_GITHUB="SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"

VERDE=$'\e[32m'; ROJO=$'\e[31m'; AMARILLO=$'\e[33m'; FIN=$'\e[0m'
paso()  { printf '\n%s== %s ==%s\n' "$VERDE" "$1" "$FIN"; }
aviso() { printf '%s%s%s\n' "$AMARILLO" "$1" "$FIN"; }
error() { printf '%s%s%s\n' "$ROJO" "$1" "$FIN" >&2; exit 1; }

[ "$(id -u)" = 0 ] && error "Ejecútelo con su usuario, no con sudo."
cd "$RAIZ"

ORIGEN="$(git remote get-url origin)"
# owner/repo a partir de https://github.com/owner/repo(.git) o git@…:owner/repo(.git)
REPO="$(printf '%s' "$ORIGEN" | sed -E 's#^(https://github\.com/|git@[^:]+:)##; s#\.git$##')"
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || error "No entiendo el origen actual: $ORIGEN"
NUEVO_ORIGEN="git@$ALIAS:$REPO.git"

# ------------------------------------------------------------------ la llave
paso "1. Llave de despliegue de este servidor"
install -d -m 700 "$HOME/.ssh"
if [ ! -f "$LLAVE" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "rrhh-itsanet@$(hostname) (solo lectura)" -f "$LLAVE"
  echo "  Creada: $LLAVE"
else
  echo "  Ya existe: $LLAVE (se usa la misma)"
fi
chmod 600 "$LLAVE"

# ¿Sale por el puerto 22? Si el cortafuegos lo cierra, GitHub atiende SSH
# también por el 443 (ssh.github.com).
if timeout 6 bash -c 'exec 3<>/dev/tcp/github.com/22' 2>/dev/null; then
  HOST=github.com; PUERTO=22
else
  HOST=ssh.github.com; PUERTO=443
  aviso "  El puerto 22 hacia GitHub está cerrado: se usa ssh.github.com por el 443."
fi

# Huella de GitHub, comprobada antes de confiar en ella.
CONOCIDOS="$HOME/.ssh/known_hosts"
touch "$CONOCIDOS"; chmod 600 "$CONOCIDOS"
ENTRADA="$( [ "$PUERTO" = 22 ] && echo "$HOST" || echo "[$HOST]:$PUERTO" )"
if ! ssh-keygen -F "$ENTRADA" -f "$CONOCIDOS" >/dev/null; then
  ESCANEO="$(ssh-keyscan -p "$PUERTO" -t ed25519 "$HOST" 2>/dev/null)"
  [ -n "$ESCANEO" ] || error "GitHub no respondió por $HOST:$PUERTO. ¿El servidor tiene salida a internet?"
  HUELLA="$(printf '%s\n' "$ESCANEO" | ssh-keygen -lf - | awk '{print $2}')"
  [ "$HUELLA" = "$HUELLA_GITHUB" ] || error "La huella de $HOST no es la de GitHub ($HUELLA). No se continúa.
Compárela con la publicada en docs.github.com («GitHub's SSH key fingerprints») y avise a TI."
  printf '%s\n' "$ESCANEO" >> "$CONOCIDOS"
  echo "  Huella de GitHub comprobada y guardada."
fi

if ! grep -qE "^Host $ALIAS\$" "$CONFIG" 2>/dev/null; then
  {
    echo ""
    echo "# RRHH ITSANET: llave de despliegue, solo lectura (despliegue/repo_privado.sh)"
    echo "Host $ALIAS"
    echo "    HostName $HOST"
    echo "    Port $PUERTO"
    echo "    User git"
    echo "    IdentityFile $LLAVE"
    echo "    IdentitiesOnly yes"
  } >> "$CONFIG"
  chmod 600 "$CONFIG"
  echo "  Alias «$ALIAS» agregado a ~/.ssh/config."
fi

if [ "${1:-}" != "--probar" ]; then
  cat <<EOF

${VERDE}Ahora, en GitHub (una sola vez):${FIN}
  1. Abra https://github.com/$REPO/settings/keys
  2. «Add deploy key». Title: Servidor RRHH $(hostname)
  3. En «Key» pegue esta línea completa:

$(cat "$LLAVE.pub")

  4. NO marque «Allow write access». «Add key».

Después vuelva aquí y corra:
  bash despliegue/repo_privado.sh --probar
EOF
  exit 0
fi

# ------------------------------------------------------------------- prueba
paso "2. Prueba de la llave"
if ! GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes" \
     git ls-remote "$NUEVO_ORIGEN" HEAD >/dev/null 2>&1; then
  error "GitHub todavía no acepta la llave. Revise que la pegó en
https://github.com/$REPO/settings/keys (Deploy keys) y vuelva a probar.
El origen NO se cambió: el servidor sigue trayendo el código como antes."
fi
echo "  GitHub acepta la llave (solo lectura)."

paso "3. Origen del código"
if [ "$ORIGEN" = "$NUEVO_ORIGEN" ]; then
  echo "  Ya usaba la llave: $ORIGEN"
else
  git remote set-url origin "$NUEVO_ORIGEN"
  echo "  Antes: $ORIGEN"
  echo "  Ahora: $NUEVO_ORIGEN"
fi
GIT_TERMINAL_PROMPT=0 git fetch --quiet origin
echo "  ${VERDE}git fetch funciona con la llave.${FIN} El repositorio ya puede hacerse privado."
