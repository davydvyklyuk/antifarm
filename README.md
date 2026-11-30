# AntiFarm · Bot Anti-AFK para Discord con Voice CAPTCHA

[![Pruebas](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![discord.py](https://img.shields.io/badge/discord.py-2.7.1-5865F2)
![Licencia](https://img.shields.io/badge/licencia-MIT-green)

> Bot de código abierto que puedes alojar **gratis**. Cada servidor usa **su propia copia**
> del bot: lo creas en el Discord Developer Portal, pones tu token y lo despliegas. Lo tienes
> en marcha en unos 10 minutos (ver [Instalación](#4-instalación-local) y
> [DEPLOY_FADEHOST.md](DEPLOY_FADEHOST.md)).

AntiFarm detecta a usuarios que se quedan en canales de voz para farmear estadísticas
de actividad y desconecta solo a los que de verdad están ausentes. Está diseñado para
dar los menos falsos positivos posibles.

- **Voice CAPTCHA**: el bot entra al canal **ensordecido** y dice en voz alta, en español de
  España, cuántas veces hay que silenciar y desilenciar el micrófono (2, 3 o 4, al azar).
  Si hay audio pregenerado con el nombre del usuario, lo nombra: *«Control de actividad.
  Miguel, silencia y desilencia tu micrófono dos veces…»*.
- **Botón «Sigo aquí»**: alternativa accesible que llega por MD o por un canal alternativo.
- **Privacidad**: el bot **nunca recibe, graba ni analiza audio** de los miembros. Solo lee
  `VoiceState.self_mute`.
- Todo se configura desde Discord: comandos slash y un panel interactivo.
- Usa SQLite, ocupa unos 55 MB de RAM y no necesita FFmpeg.

---

## 1. Cómo funciona

| Paso | Detalle |
|---|---|
| Indicios | Sin señales de actividad durante *X* minutos, o solo en el canal 15 min. Cuentan como actividad: entrar o cambiar de canal, silenciarse, ensordecerse, compartir pantalla o cámara, escribir en el servidor, usar comandos o botones. **Un micrófono abierto no cuenta.** |
| Inspección | Una por servidor a la vez, porque un bot solo puede estar en un canal de voz por servidor. Todos los participantes reciben el **mismo desafío**. |
| Aviso | Botón por MD o canal alternativo, con las instrucciones por escrito. Después, el aviso hablado. |
| Plazo | 90 s por defecto. Segundo aviso hablado cuando quedan 30 s. |
| Validación | Contador de ciclos propio por usuario. Un ciclo es cambiar el micro y volver al estado inicial. Si el usuario empezó silenciado, vale la secuencia inversa. Se ignoran los eventos duplicados, los anteriores al desafío, los silencios de servidor puestos por administradores y el silencio que provoca ensordecerse. |
| Fin | Mensaje de despedida y el bot sale del canal. |

### Cuándo se desconecta a alguien (reglas de seguridad)

| Situación | Resultado |
|---|---|
| Voz OK **y** botón entregado, sin respuesta | Acción configurada: advertir, mover o desconectar |
| Voz OK, pero **no** se le pudo entregar el botón | **Sin sanción** (no tenía alternativa accesible) |
| Falla la voz (UDP, permisos, DAVE…) | Se **cancela la desconexión automática**: solo advertencia, vía botón |
| Fallan la voz y el botón | **Sin sanción** («no entregada») |
| El usuario sale o cambia de canal | Verificación **cancelada** |
| Reinicio del bot o caída de Discord | Todo lo pendiente se **anula** y la inactividad vuelve a contar desde cero |
| **Modo simulación** activo | Se registra lo que *se habría hecho*, pero no se aplica ni sube la reincidencia |

### Reincidencias
Cada inspección fallida sube un nivel. El intervalo entre inspecciones se multiplica por
`factor^nivel` (por ejemplo ×0,5), con un mínimo absoluto configurable. El nivel vuelve a 0 tras
*N* horas sin infracciones (72 h por defecto). Nunca hay sanciones permanentes automáticas.

---

## 2. Comandos (todos en español)

| Comando | Uso |
|---|---|
| `/afk setup` | Configuración inicial (canal de registros, canal alternativo, empezar en simulación) |
| `/afk panel` | Panel interactivo (General · Voice CAPTCHA · Canales · Objetivos · Exclusiones) |
| `/afk config` | Ver o cambiar ajustes rápidos (acción, tiempos, ciclos, volumen, simulación, modo de objetivos) |
| `/afk status` · `/afk stats` | Estado, inspección en curso, permisos, estadísticas, memoria y latencia |
| `/afk enable` · `/afk disable` | Activar o desactivar |
| `/afk check usuario` | Inspección manual inmediata |
| `/afk historial usuario` · `/afk reset usuario` | Historial y reinicio de reincidencias |
| `/afk whitelist add/remove/list` | Excluir usuarios o roles |
| `/afk objetivos add/remove/list` | Lista de usuarios a los que se aplica el sistema (modo «Sólo lista») |
| `/afk nombre usuario nombre` · `/afk nombres` | Nombre que dirá el bot en voz y exportación a JSON |
| `/afk help` | Ayuda (visible para todos) |

Para administrar hace falta el permiso **Gestionar servidor** o uno de los roles de
administración configurados en el panel. Solo quien tiene «Gestionar servidor» puede
delegar esos roles.

### Modo de objetivos
- **Todos**: se vigila a todo el mundo, salvo la whitelist y los roles excluidos.
- **Sólo lista**: se vigila únicamente a los usuarios que añadas con `/afk objetivos add`
  o desde el panel. Por ejemplo, si de 5 personas solo una se queda AFK, añades solo a esa.

---

## 3. Nombres hablados («Miguel, silencia…»)

FadeHost gratuito solo da 256 MB de RAM, y un motor de voz funcionando dentro del bot no cabe.
Por eso cada nombre se genera **una sola vez en tu PC** y se sube como audio.

1. En Discord: `/afk nombre usuario:@Miguel nombre:Miguel`
2. `/afk nombres`: copia el JSON que te muestra en `voice_names.json`
   (formato en [voice_names.example.json](voice_names.example.json)).
3. En tu PC:
   ```powershell
   python tools/generate_voice.py --only-names
   python tools/build_zip.py
   ```
4. Sube `antifarm-fadehost.zip` a tu hosting y despliega.

`voice_names.json`, `assets/voice/names/` y `config_seed.json` contienen datos de **tu**
servidor (IDs y nombres de miembros). Por eso están en `.gitignore` y no se suben al repositorio
público. `tools/build_zip.py` los incluye solo en tu ZIP de despliegue.

**`config_seed.json`** (opcional): configuración inicial que se aplica al primer arranque en un
servidor sin configurar. Es útil para llevar tu configuración local al hosting sin repetir
`/afk setup`. Tiene el mismo formato que `GuildConfig` en `database/models.py`, con el ID del
servidor como clave.

Si un usuario no tiene audio con su nombre, el bot usa el mensaje genérico y le menciona en el aviso escrito.

---

## 4. Instalación local

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env   # y pon tu DISCORD_TOKEN
python main.py
```

> En Windows, si la ruta del proyecto es muy larga, pip puede fallar por el límite de 260
> caracteres. Crea el entorno virtual en una ruta corta, por ejemplo `C:\venvs\antifarm`.

### Crear el bot en Discord
1. <https://discord.com/developers/applications> → *New Application* → *Bot* → *Reset Token*
   (cópialo en `.env`, **nunca** en el código).
2. **No** hace falta activar ningún *Privileged Gateway Intent*.
3. Invitación, con solo los permisos imprescindibles (sin «Administrador»):
   `https://discord.com/oauth2/authorize?client_id=TU_CLIENT_ID&scope=bot+applications.commands&permissions=19942400`
   Eso concede: Ver canales, Enviar mensajes, Insertar enlaces, **Conectar**, **Hablar** y **Mover miembros**.
4. En Discord: `/afk setup canal_registros:#logs canal_alternativo:#avisos`. Empieza en simulación;
   cuando veas en los registros que todo va bien, desactívala desde el panel.

### Regenerar todos los audios (opcional)
```powershell
pip install -r requirements-tools.txt
python tools/generate_voice.py           # descarga la voz Piper es_ES-davefx-medium (~60 MB, solo en local)
```
- Motor de voz: [Piper](https://github.com/rhasspy/piper), local, gratuito y de código abierto.
  Consulta la licencia de la voz en el *MODEL_CARD* de `rhasspy/piper-voices` antes de cambiarla.
- Formato: Ogg Opus, 48 kHz, 64 kbps, 6 niveles de volumen (25–150 %). Unos 2,2 MB en total.

### Pruebas
```powershell
pip install -r requirements-dev.txt
python -m pytest -q
```
34 pruebas: micrófono abierto pero ausente, usuario hablando o escribiendo, escuchando sin
hablar, solo en el canal, responde a tiempo (también con la secuencia inversa), no responde,
MD desactivados, cambio de canal, abandono, reinicio, caída de Discord, persistencia,
permisos insuficientes, botón de otro usuario, fallo de voz, simulación, objetivos, eventos
duplicados o de administrador, reincidencias y formato Opus.

---

## 5. Alojamiento gratuito 24/7

Investigado el 30/11/2026 en las webs oficiales de cada proveedor:

| Proveedor | RAM / CPU / disco | 24/7 sin dormir | Renovación | Tarjeta | Comentario |
|---|---|---|---|---|---|
| **FadeHost** ✅ elegido | 256 MB · 0,25 vCPU · 3 GB persistente | Sí («never sleeps») | Ninguna | No | Python y discord.py soportados |
| Quaxly | 512 MB compartidos (hasta 3 bots) | Sí | Ninguna | No | Buena alternativa; no indican el disco |
| CoalByte | 3 GB · 2 vCPU · 8 GB (según su web) | Sí, según su web | «Forever free» | No | Web con mucho marketing e incoherencias en las versiones de Python |
| bot-hosting.net | 256 MB · 25 % CPU · 512 MB | Sí | **Manual cada 4 días** | No | Descartado por la renovación |
| Oracle Cloud Always Free | 1 GB (AMD micro) o hasta 2 OCPU/12 GB (A1) | Sí | Ninguna | **Sí** (solo verificación) | Recupera instancias con uso de CPU, red y memoria < 20 % durante 7 días: un bot ligero corre riesgo |
| Google Cloud e2-micro | 1 GB · 30 GB disco | Sí | Ninguna | **Sí** | Solo 1 GB/mes de tráfico gratis |

### Despliegue en FadeHost

**Guía paso a paso: [DEPLOY_FADEHOST.md](DEPLOY_FADEHOST.md).** En el plan gratuito no se usa
el Dockerfile: solo está disponible en los planes de pago. El bot guarda sus datos en `/data`
automáticamente.

Resumen:
1. `python tools/build_zip.py`, o conecta en FadeHost tu *fork* de GitHub.
2. En FadeHost: **Bots → Host a bot**. Sube el ZIP o elige el repositorio, y añade la variable `DISCORD_TOKEN`.
3. Deploy. En el registro debe aparecer `Conectado como …`.
4. Ejecuta `/afk check` sobre ti mismo y comprueba que el bot entra al canal y habla.
   - **Si no habla**, el bot sigue funcionando solo con el botón y **sin desconexiones
     automáticas**, por seguridad. Revisa la pestaña *Firewall* del panel.

Otros hostings (VPS, Oracle, Docker): `python main.py` con `DISCORD_TOKEN` en el entorno.
Hay un `Dockerfile` listo, que guarda los datos en `/app/data`.

### Compatibilidad de voz verificada
- discord.py 2.7.1 añade soporte del protocolo **DAVE** (cifrado E2EE de voz, obligatorio
  desde marzo de 2026) mediante el paquete `davey`, que viene incluido en `discord.py[voice]`.
- **Importante:** `davey` tiene que ser la versión **0.1.7**. Con la 0.2.0 la sesión DAVE nunca
  llega a estar lista, el audio sale sin cifrar y Discord lo descarta sin dar error: el bot entra
  al canal, pero no se oye. El bot espera a que DAVE esté listo antes de hablar y, si no lo está,
  recurre al botón. Probado en un servidor real el 30/11/2026: el aviso se oye correctamente.
- PyNaCl 1.5.0 está instalado. discord.py fija `PyNaCl<1.6`.
- FFmpeg **no hace falta**: los audios se envían como paquetes Opus ya codificados (`is_opus()`).
- El cortafuegos gratuito de FadeHost permite la voz de Discord (UDP 50000-65535, según su documentación).
  Si la voz falla en tu hosting, se usa el sistema de botones automáticamente.
- discord.py **no permite recibir audio**, y este bot tampoco lo intenta.

### Estadísticas de bots externos
No existe una integración oficial para modificar las estadísticas de bots de actividad de
voz de terceros, así que AntiFarm no la tiene. Al desconectar a los usuarios ausentes, el
tiempo que esos bots registren será más real, pero AntiFarm no toca sus datos.

---

## 6. Seguridad
- El token solo va en `.env` o en variables de entorno. `.env` está en `.gitignore` y en `.dockerignore`.
- Usa solo intents no privilegiados, sin «Administrador» ni selfbots.
- Todos los comandos administrativos se validan en el servidor, no solo en la interfaz de Discord.
- Solo la persona afectada puede pulsar su botón; a cualquier otra se le rechaza.
- `pip-audit`: se actualizó `python-dotenv` a 1.2.2. Queda un aviso sobre **PyNaCl 1.5.0**
  (PYSEC-2026-3002, en `crypto_core_ed25519_is_valid_point`). discord.py no usa esa función
  para la voz, y discord.py 2.7.1 exige `PyNaCl<1.6`. Actualízalo cuando discord.py lo permita.

---

## Contribuir, licencia y créditos
- Contribuciones: [CONTRIBUTING.md](CONTRIBUTING.md) · Seguridad: [SECURITY.md](SECURITY.md)
- Licencia: [MIT](LICENSE).
- Voz: [Piper](https://github.com/rhasspy/piper), con la voz `es_ES-davefx-medium` de
  [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices). Sus datos de
  entrenamiento proceden de [OHF-Voice/voice-datasets](https://github.com/OHF-Voice/voice-datasets),
  con licencia CC0. Gracias a sus autores.

---

## 7. Estructura
```
main.py                  arranque, intents mínimos, sincronización de comandos
cogs/events.py           eventos de voz, mensajes, reconexión y ciclo de 5 s
cogs/admin.py            comandos /afk
services/monitor.py      núcleo: sesiones, inspecciones, Voice CAPTCHA, reincidencias
services/discord_platform.py   acciones reales en Discord (voz, MD, desconexión)
services/platform.py     interfaz (permite probar sin Discord)
services/audio.py        lector y escritor Ogg Opus, composición del mensaje con nombres
database/                SQLite (WAL) y modelos
utils/                   panel, embeds, permisos, botón persistente y logging
tools/generate_voice.py  generación de los audios TTS (solo en desarrollo)
tools/build_zip.py       ZIP de despliegue (incluye tus datos privados locales)
assets/voice/            audios Opus pregenerados
tests/                   pruebas con Discord simulado
```
