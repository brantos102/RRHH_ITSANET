# Fase 1: seguridad y vigilancia (23/11/2026)

Primera fase de la propuesta «Integración con Google y agente de
mantenimiento». No usa Google ni inteligencia artificial y no tiene costo. Trae
la migración `0024_vigilancia.sql`.

## Qué cambia

- **Respaldo diario** de la base y de los adjuntos a las **02:30**, en
  `~/bryan/rrhh_datos/respaldos/`: `rrhh_diario_AAAA-MM-DD.sql.gz` (se guardan
  14 días) y `adjuntos_diario_AAAA-MM-DD.tar.gz` (7 días), con permisos solo
  para el dueño. Hasta hoy solo había respaldo al actualizar. Los respaldos
  `rrhh_antes_de_actualizar_*` no se tocan. *Copiarlos fuera del servidor,
  cifrados, es la fase 2.*
- **Vigilancia diaria del servidor** a las **06:40**. Revisa:
  - que el sistema responda y la web con su certificado (avisa 30 días antes
    de que venza);
  - la base y las migraciones pendientes;
  - el espacio en disco;
  - que exista el respaldo de anoche;
  - los correos fallidos;
  - el servicio y las tareas programadas;
  - los errores del registro.

  **Avisa a TI por correo** si algo no está bien, y los lunes aunque todo esté
  en orden: si un lunes no llega, la vigilancia misma se cayó. El aviso no lleva
  nombres, cédulas ni correos de colaboradores.
- **Informe semanal de calidad de los datos**, los **lunes** con la tarea
  diaria. A cada persona de Talento Humano le llega lo de su sede, con conteos
  y comparado con la semana anterior:
  - años de servicio sin todos sus días (adicionales);
  - saldos que no cuadran;
  - jefes sin correo y colaboradores sin jefe;
  - personas sin correo o con un correo de relleno;
  - solicitudes atascadas;
  - revisiones del historial sin responder;
  - fichas incompletas y cuentas de prueba.

  Sin nombres en el correo: el detalle está en el sistema.
- **Administración › Salud del sistema** (nueva):
  - la última revisión con «qué hacer» en cada punto;
  - las últimas 30 revisiones;
  - «Revisar ahora»;
  - los correos de TI que reciben el aviso;
  - la calidad de los datos por sede, con un enlace a dónde se corrige cada cosa.
- **Pruebas automáticas en GitHub**: con cada cambio que se sube corren todas
  las pruebas sobre una base vacía con datos inventados. El resultado se ve en
  la pestaña **Actions** del repositorio y junto a cada commit (✓ verde o ✗
  roja). Si sale en rojo, **no se actualiza el servidor** hasta corregirlo.
- **El manual de usuario** se sirve desde el propio sistema:
  `https://192.168.4.94:8444/manual/`. Con el repositorio privado, GitHub Pages
  deja de publicarlo gratis.
- **Preparación para el repositorio privado**: `despliegue/repo_privado.sh` le
  da al servidor una llave de solo lectura para seguir trayendo el código.
  `actualizar.sh` ya no se queda esperando una clave: si GitHub no le deja
  entrar, lo dice y no cambia nada.
- **Diagnóstico de ingreso**: un correo de relleno de la carga inicial ahora se
  marca como problema («no le llega a nadie»), no como correo válido.

## Comandos, uno por uno

Todos en la terminal de VS Code conectada al servidor (`enicolalde@apps`).

### A. Actualizar (con el repositorio todavía público)

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Debe terminar con «El sistema responde». Después, en el navegador, pulse
**Ctrl+F5** una vez.

### B. Primer respaldo y primera revisión, sin esperar a mañana

```bash
sudo systemctl start rrhh-itsanet-respaldo.service
```
```bash
ls -lh ~/bryan/rrhh_datos/respaldos/ | tail -5
```

Debe aparecer `rrhh_diario_…sql.gz` de hoy. Luego compruebe los cuatro
temporizadores (deben salir respaldo, vigilancia, tareas y retención):

```bash
systemctl list-timers 'rrhh-itsanet-*'
```

### C. Que la vigilancia pueda leer los errores del sistema (opcional, una vez)

Sin esto, el punto «Errores del sistema» sale como «sin dato»; lo demás
funciona igual.

```bash
sudo usermod -aG systemd-journal enicolalde
```
```bash
sudo systemctl restart rrhh-itsanet-api
```

### D. A quién le llega el aviso

En el sistema: **Administración › Salud del sistema**:

1. En «¿A quién le llega el aviso?», escriba el o los correos de TI (separados
   por coma) y pulse **Guardar**.
2. Pulse **Enviar el resultado a TI ahora** y confirme que llegó (revise también
   el correo no deseado).
3. Pulse **Revisar ahora**: todo debe salir en verde. Si algo sale en ámbar o
   rojo, debajo dice qué hacer.

### E. Hacer privado el repositorio

El orden importa: **primero la llave, después privado**. Si se hace al revés,
`actualizar.sh` deja de traer el código hasta completar estos pasos.

1. Cree la llave del servidor. Muestra una línea que empieza con `ssh-ed25519`:

   ```bash
   bash despliegue/repo_privado.sh
   ```

2. En GitHub, abra el repositorio › **Settings** › **Deploy keys** › **Add deploy
   key**. Ponga como título «Servidor RRHH», pegue la línea y **no marque**
   «Allow write access». Pulse **Add key**.
3. Pruebe la llave. Debe decir «git fetch funciona con la llave»:

   ```bash
   bash despliegue/repo_privado.sh --probar
   ```

4. En GitHub, en el repositorio › **Settings** › **General** › **Danger Zone** ›
   **Change repository visibility** › **Make private**. Esto lo hace el dueño
   del repositorio.
5. Compruebe que el servidor sigue actualizando. Debe decir «El código ya está
   al día»:

   ```bash
   bash despliegue/actualizar.sh
   ```

Si el paso 3 dice que GitHub no acepta la llave, el origen **no** se cambió y el
servidor sigue como antes. Revise que la llave quedó pegada completa.

## Qué probar

1. **Administración › Salud del sistema**: aparece la revisión con sus 8 puntos
   y, debajo, la calidad de los datos. Cambie la sede en el selector: cambian
   los números.
2. En una tarjeta de calidad con número mayor que 0, pulse «Corregir en …»:
   debe abrir esa sección.
3. Mañana a las 06:40 debe quedar una revisión nueva («programada»). Si algo no
   está bien, a TI le llega el correo y en la campana de administración aparece
   «El servidor necesita atención».
4. El lunes, Talento Humano recibe «Calidad de los datos: …».
5. Abra `https://192.168.4.94:8444/manual/`: debe verse el manual de usuario.
6. Tras subir cualquier cambio, la pestaña **Actions** de GitHub debe mostrar
   «Pruebas» en verde.

## Si algo sale mal

- Para ver el último respaldo o la última revisión:

  ```bash
  journalctl -u rrhh-itsanet-respaldo -n 30
  ```
  ```bash
  journalctl -u rrhh-itsanet-vigilancia -n 30
  ```
- Para apagar solo la vigilancia (el resto sigue igual):

  ```bash
  sudo systemctl disable --now rrhh-itsanet-vigilancia.timer
  ```
- Para apagar solo el respaldo diario (no tiene efecto sobre el respaldo de
  `actualizar.sh`):

  ```bash
  sudo systemctl disable --now rrhh-itsanet-respaldo.timer
  ```
