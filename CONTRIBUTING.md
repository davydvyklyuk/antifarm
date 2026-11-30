# Cómo contribuir

¡Gracias por querer mejorar AntiFarm!

1. Abre primero un *issue* explicando el fallo o la mejora.
2. Haz un *fork*, crea una rama y escribe pruebas para tu cambio en `tests/`. Toda la lógica
   se prueba sin Discord gracias a `tests/fakes.py`.
3. Ejecuta `python -m pytest -q` antes de abrir el *pull request*.
4. La interfaz del bot está en **español**. Mantén los textos en español y con tono neutro.

## Principios que no se negocian
- **Nunca** recibir, grabar ni analizar audio de los miembros.
- No sancionar sin un aviso entregado y sin una alternativa accesible (el botón).
- Ante la duda, no desconectar: reinicios, caídas y fallos de voz nunca sancionan.
- Solo APIs oficiales de Discord, sin selfbots y con los mínimos permisos.

## Añadir o cambiar mensajes de voz
Edita `CLIPS` en `services/audio.py` y ejecuta `python tools/generate_voice.py`.
Para eso necesitas `pip install -r requirements-tools.txt`, que solo se usa en local.
