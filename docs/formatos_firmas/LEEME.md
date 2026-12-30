# Formatos de los documentos de firmas

Modelos de los dos documentos que el sistema genera en PDF
(`servidor/app/documentos.py`), **llenos con datos ficticios de ejemplo**.
No contienen datos de ningún colaborador.

- `FORMATO_solicitud_aprobacion_y_constancia_de_vacaciones.pdf`: se emite
  con cada solicitud de vacaciones. Firman el colaborador, el jefe inmediato y
  Recursos Humanos.
- `FORMATO_constancia_goce_y_registro_de_vacaciones.pdf`: es el historial
  completo. Firman el jefe inmediato, el trabajador y el responsable de
  Talento Humano.

Los documentos reales los imprime el sistema con los datos de cada persona.
