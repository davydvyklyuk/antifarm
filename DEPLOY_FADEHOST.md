# Desplegar AntiFarm en FadeHost (gratis, 24/7)

Comprobado en la documentación oficial de FadeHost el 30/11/2026:

- Plan gratuito: 256 MB RAM, 0,25 vCPU, 3 GB de disco persistente en **`/data`**. Sin tarjeta.
- El bot **nunca se detiene por inactividad**, no hay que renovarlo y se reinicia solo si falla.
- **La voz de Discord está permitida**: el cortafuegos gratuito abre UDP 50000-65535 y 19294-19344,
  y TCP 443 y 2053/2083/2087/2096, que son los puertos que usan los servidores de voz de Discord.
- Límite: 1 GB de tráfico al día (entrada y salida). El bot usa muchísimo menos.
- Solo se permite **un bot gratuito por persona**. El Dockerfile solo funciona en los planes de pago,
  pero no hace falta.

## Pasos

1. **Crea tu bot** en <https://discord.com/developers/applications> → *Bot* → **Reset Token** y
   copia el token. No actives ningún *Privileged Intent*. Invítalo con:
   `https://discord.com/oauth2/authorize?client_id=TU_CLIENT_ID&scope=bot+applications.commands&permissions=19942400`
2. **Crea la cuenta** en <https://fadehost.com> con tu email (sin tarjeta) y verifica el correo.
3. Elige cómo subir el código:
   - **ZIP:** ejecuta `python tools/build_zip.py` y, en **Bots → Host a bot → «Upload your code»**,
     arrastra `antifarm-fadehost.zip`.
   - **GitHub:** haz un *fork* y conéctalo con la app de GitHub de FadeHost. Cada `git push` se
     desplegará automáticamente.
4. En **Environment variables**, una línea:
   ```
   DISCORD_TOKEN=tu_token
   ```
   No hace falta nada más: el bot detecta solo `/data` y guarda allí la base de datos y los logs.
5. Comando de arranque: `python main.py`. Suele detectarse solo; si no, ponlo en *Settings → Build & start*.
6. Pulsa **Deploy**. En los logs debe aparecer `Conectado como TuBot#0000`.

> No ejecutes el bot en tu PC y en el hosting a la vez con el mismo token.

## Primer arranque

- Si subiste un `config_seed.json` (lo incluye `tools/build_zip.py` si existe en local), tu
  configuración se aplica sola. Si no, usa `/afk setup canal_registros:#logs`. Arranca en
  **modo simulación**.
- Prueba con `/afk check usuario:@tú` y comprueba que el bot habla.
- Cuando quieras que desconecte de verdad: `/afk config simulacion:False`, o desde el panel.

## Vigilar solo a quien hace AFK

```
/afk config modo_objetivos:Sólo la lista de objetivos
/afk objetivos add usuario:@persona
```
Para que diga su nombre:
1. `/afk nombre usuario:@persona nombre:Nombre`
2. En tu PC: `/afk nombres`, copia el JSON en `voice_names.json`, y ejecuta
   `python tools/generate_voice.py --only-names` y `python tools/build_zip.py`.
3. Sube el ZIP nuevo en FadeHost → *Deploy*. La base de datos de `/data` se conserva.

## Si el bot no habla en FadeHost
Revisa la pestaña **Firewall** del panel, que muestra las conexiones rechazadas. Aunque la voz
falle, el bot sigue funcionando con el botón «Sigo aquí» y **no desconecta a nadie**.
