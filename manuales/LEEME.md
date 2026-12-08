# Manuales

| Manual | Para | Dónde se lee |
|---|---|---|
| [`usuario/index.html`](usuario/index.html) | Colaboradores, jefes, Talento Humano, garita y administración | Servido por el propio sistema: `https://<servidor>:8444/manual/` (lo copia `despliegue/instalar.sh`). GitHub Pages solo lo publica mientras el repositorio sea público |
| [`tecnico/index.html`](tecnico/index.html) | TI | Abrir el archivo en el navegador (no se publica) |

## Publicar el manual de usuario

Lo publica el flujo `.github/workflows/manual-usuario.yml`, que sube **solo**
la carpeta `manuales/usuario/`. Una sola vez, en GitHub:

**Settings › Pages › Build and deployment › Source: GitHub Actions**

Desde entonces se publica solo cada vez que cambia esa carpeta, o a mano en
**Actions › Publicar manual de usuario › Run workflow**.

## Capturas

Se toman de una base de demostración con datos inventados, y antes de cada
captura se tapan cédulas y teléfonos (`09••••••••`). Nunca se usan capturas
del sistema real: son datos personales (LOPDP).
