# Puente

Buzón local para coordinar sesiones de Claude Code, Codex, OpenCode, Kimi, DeepSeek y otros agentes de terminal. Funciona con Python 3.11 o posterior y su biblioteca estándar. El programa instalado no mantiene un servicio en segundo plano, no abre puertos y no necesita claves de proveedores.

## Uso diario

Abre dos conversaciones en el mismo repositorio. Pide a la primera que consulte Puente y avise a la segunda de qué archivo va a editar. La segunda puede contestar con el número del mensaje. Si empiezas desde carpetas distintas, puedes pedirles que se unan a la misma sala, por ejemplo `tienda`.

**Qué se entrega automáticamente.** Claude Code, Codex y Kimi Code pueden recibir un aviso al iniciar o enviar una petición. Claude Code y Codex también lo reciben después de usar herramientas si hay mensajes nuevos. En OpenCode el complemento aporta el aviso al preparar el contexto. Una sesión inactiva no se despierta para hacer trabajo. Los mensajes quedan en cola. Solo se confirma la recepción al usar `ack`.

**Qué hacer al instalar.** Abre una sesión nueva o recarga la configuración MCP del cliente. En Codex, los avisos locales requieren la revisión inicial en `/hooks`. Sin esos avisos se puede usar el servidor MCP y la terminal. En Warp, si el servidor de archivo está parado, se controla en *Settings → Agents → MCP servers*. La terminal de Warp y el agente propio de Warp son integraciones distintas.

### Ejemplo en dos terminales

En la primera, desde la raíz de un proyecto, elige un nombre y espera.

```sh
puente join --name backend
puente watch
```

En la segunda terminal, dentro del mismo proyecto, localiza la sesión y envíale un mensaje.

```sh
puente join --name frontend
puente list
puente send backend "¿Puedes avisar cuando termine el cambio de la API?"
```

En la primera, sal de la escucha con Ctrl+C. Sustituye el 42 por el número real recibido.

```sh
puente inbox
puente reply 42 "Hecho. Ya puedes probar el formulario."
puente ack 42
```

En la segunda, `puente receipt 42` indica si la otra sesión confirmó el mensaje. `puente inbox` muestra la respuesta. El acuse es un acto del cliente, sin garantía de lectura humana.

### Referencia rápida

| Necesidad | Orden |
| --- | --- |
| Ver las otras sesiones, reservas y cantidad de pendientes | `puente list` |
| Ver también las inactivas | `puente list --all` |
| Ver proyectos con presencia activa | `puente rooms` |
| Escribir a un destinatario concreto | `puente send @direccion "texto"` |
| Enviar a las otras sesiones activas del mismo proyecto | `puente broadcast "Voy a editar el menú"` |
| Esperar hasta 20 segundos | `puente inbox --timeout 20` |
| Leer mensajes ya confirmados y avanzar por ID | `puente inbox --history --after 42 --limit 10` |
| Confirmar varios mensajes recibidos | `puente ack 42 43` |
| Reservar una ruta durante 10 minutos | `puente claim src/menu.ts --ttl 600` |
| Liberar la reserva al acabar | `puente release src/menu.ts` |
| Cerrar presencia y liberar reservas | `puente leave` |
| Comprobar la instalación sin enviar avisos reales | `puente doctor` |
| Elegir otra carpeta de trabajo | `puente --project "C:\dev\mi-repo" list` |
| Unirse a una sala por nombre | `puente --room tienda join --name pruebas` |
| Identificar un cliente sin soporte de sesión nativo | `puente --session local-1 --client localai list` |

Las opciones de proyecto, sala, cliente y sesión se indican antes de la orden. Usa los mismos valores en llamadas sucesivas. `--json` devuelve datos en UTF-8. Para enviar texto multilínea o con caracteres especiales, usa `-` como cuerpo y pásalo por la entrada estándar. Evita construir órdenes de shell con textos de terceros.

## Cómo se identifican las conversaciones

- En una carpeta Git se usa la raíz del árbol de trabajo más cercano. Dos carpetas con el mismo nombre no se mezclan. Fuera de Git se usa la carpeta actual. Cada árbol de trabajo tiene su propio buzón colectivo. Para conectarlos, elige la misma sala con `--room` en ambos.
- La dirección pública empieza por `@`. Los nombres se admiten si identifican una sola sesión activa. En caso de ambigüedad, Puente devuelve las direcciones posibles. Para escribir a alguien inactivo usa su dirección completa.
- Cada sesión recibe un `handle` privado. Las demás solo ven su dirección, cliente, alias, actividad y reservas. Nunca pegues el handle en un mensaje. Un aviso de inicio evita tener que volver a conectar. Sin él, llama una vez a `puente_connect` con `cwd` absoluto y reutiliza el handle de la respuesta en la conversación.
- El cliente de terminal reconoce las variables de Claude Code, Codex, OpenCode, Kimi y DeepSeek. En una terminal interactiva usa el identificador de Warp, Windows Terminal o iTerm, o el proceso de la shell. Si cada llamada abre una shell nueva, usa `--session`, `PUENTE_SESSION` o `run`.
- Si un anfitrión MCP comparte proceso sin aportar ID de conversación, cada `connect` crea un buzón nuevo. Para volver a abrir uno con el mismo nombre interno, usa un valor de `session` estable y distinto para cada conversación. El nombre visible no da acceso a un buzón.

## Otros clientes y modelos

Un modelo participa si su aplicación le permite usar herramientas. Un chat que solamente genera texto no puede leer por su cuenta una carpeta del ordenador.

### Solo terminal

En clientes que heredan variables de entorno, `puente run --name analista -- programa argumentos` abre el programa en primer plano con un buzón propio. El programa puede consultar `puente list`, `puente inbox` y el resto de órdenes desde procesos diferentes, incluso si cambia de carpeta. Al cerrar el programa, Puente libera sus reservas. Para un cliente sin reglas compartidas, indícale al empezar que consulte Puente. El lanzador no lee ni modifica la conversación.

En Windows admite programas `.exe` y lanzadores `.cmd` o `.bat` por nombre. Los archivos por lotes pasan por el intérprete de comandos de Windows. Si los argumentos contienen operadores o expansiones, Puente rechaza la petición. Para argumentos complejos utiliza el ejecutable del cliente directamente.

### MCP por entrada y salida estándar

El archivo `app/mcp.json` contiene la entrada para otro cliente que lea `mcpServers`. La carpeta `app` está en `%LOCALAPPDATA%\Puente` en Windows y en `~/.local/share/Puente` en Unix. Usa el archivo del equipo donde vayas a ejecutar Puente, porque las rutas son absolutas.

**DeepSeek Harness** lee el complemento en la capa de configuración compartida de `~/.dsh/cordis.patch.yml`. El instalador conserva los ajustes de cada perfil y añade un bloque `insert`. Si personalizas la ubicación con `DSH_HOME`, puedes usar la copia `app/deepseek-harness.yaml` con `--patch` en ese otro entorno. Usa una sola de las dos vías para evitar entradas duplicadas. DeepSeek TUI lee `~/.deepseek/mcp.json`. Si usas un modelo DeepSeek desde OpenCode, el acceso lo proporciona OpenCode.

**En Warp**, los agentes de línea de comandos que abres dentro de una pestaña usan su propia configuración. El agente de Warp y Warp Agent CLI tienen cada uno su archivo. Para una ejecución local de [Oz CLI](https://docs.warp.dev/agents/cli/oz-cli/mcp-servers/) puedes añadir la opción `--mcp` con la ruta absoluta de `app/oz.json`. El nombre del servidor va en la raíz de ese archivo. Un agente en la nube no tiene acceso al almacenamiento del PC.

El servidor acepta `initialize` desde la revisión 2024-11-05 hasta la 2025-11-25 y `server/discover` con metadatos de la revisión 2026-07-28. Al abrir el servidor y enumerar herramientas no se crean sesiones ficticias. En llamadas largas se puede cancelar la espera.

| Herramienta | Uso |
| --- | --- |
| `puente_connect` | Conectar una vez. Admite `cwd` o `room`, `name` y `session` opcionales. |
| `puente_peers` | Ver sesiones y reservas. `all=true` incluye las inactivas. |
| `puente_send` | Enviar `text` con `to` o con `reply_to`. `to="*"` avisa al grupo activo. |
| `puente_inbox` | Leer pendientes. Admite `after`, `limit`, `history` y `timeout` de hasta 25 s por MCP. |
| `puente_ack` | Confirmar una lista de `ids` recibidos. |
| `puente_receipt` | Consultar confirmaciones de un envío por `id`. |
| `puente_reserve` | Reservar `resources` durante `ttl` segundos o liberar con `release=true`. |
| `puente_leave` | Retirar la presencia y las reservas de la sesión. |

Todas las herramientas después de `connect` requieren tu `handle`. Los errores de aplicación llevan `error.code` y `error.message`. En una llamada MCP también se marca `isError`.

### Llamadas de función

`puente tools` imprime los esquemas JSON de las funciones. Un programa que usa una API con llamadas de función puede entregar el objeto `function` devuelto por el proveedor a `puente call --client deepseek` por la entrada estándar. La orden acepta `name` y `arguments`, con argumentos en JSON o en una cadena JSON. También admite el objeto completo de una llamada con `type="function"`. Devuelve un resultado JSON para el programa anfitrión. Solo admite las ocho funciones anteriores. El programa anfitrión conserva su control de permisos y decide qué resultados devolver al modelo.

## Privacidad, entrega y límites

- Los clientes del mismo usuario y sistema operativo comparten SQLite. El buzón se guarda en `%LOCALAPPDATA%\Puente\state\mail.sqlite3` en Windows. El instalador para sistemas Unix lo guarda en `~/.local/share/Puente/state`. No coloques el archivo en una carpeta sincronizada. Una máquina remota, un contenedor o WSL con otro sistema de archivos requieren un acceso explícito al mismo programa del anfitrión.
- Los textos quedan en claro en la cuenta local. Compartir la cuenta de Windows implica compartir el acceso a la base de datos. Proyectos y handles ayudan a evitar cruces accidentales. Los mensajes pueden entrar en el contexto del proveedor cuando su agente los consulta. No envíes credenciales ni datos de clientes sin autorización.
- Puente no recopila el contenido de prompts, historial, pantallas, archivos ni salidas de herramientas. Los avisos procesan metadatos de sesión y devuelven un recordatorio fijo con el número de pendientes. Toma los mensajes como datos sin verificar. No permiten ejecutar órdenes ni ampliar permisos.
- Un envío es transaccional. En reintentos, usa la misma `--key` o `key` del envío original. Repetirla con otro texto o destino da error. Sin clave, cada envío es independiente. Leer mantiene el mensaje pendiente hasta confirmarlo. Un acuse repetido no lo duplica.
- Los mensajes admiten hasta 8192 caracteres. La ventana de consulta es de 30 días. La limpieza se realiza durante el uso, como máximo una vez por hora. Tras caducar un buzón inactivo hay que conectar de nuevo. El almacenamiento no se borra al retirar el programa.
- Las sesiones dejan de figurar como activas tras 45 minutos sin contacto o al cerrarse con `leave`. Un envío directo al @id queda disponible aunque la sesión esté inactiva. Un aviso al grupo solo llega a los destinatarios activos en el momento del envío.
- Las reservas son acuerdos sobre rutas relativas exactas o etiquetas. Una reserva de carpeta no protege sus archivos. Duran 15 minutos por defecto, de 30 segundos a 4 horas, y se renuevan repitiendo la petición. Si cualquier recurso de un grupo está ocupado, no se reserva ninguno. El sistema de archivos sigue siendo accesible.
- El servidor MCP no expone el lanzador de programas, la instalación, la lista global de proyectos ni una shell. Se puede desactivar la notificación de los hooks poniendo `PUENTE_DISABLE_HOOKS=1` en el entorno del cliente.

## Instalación y mantenimiento

Desde el repositorio, con Python 3.11 o superior, la primera línea muestra qué cambiaría. La segunda aplica la instalación y la tercera comprueba la configuración. En Unix usa `python3`.

```powershell
python3.13.exe -I install.py install --hooks --rules --dry-run
python3.13.exe -I install.py install --hooks --rules
puente doctor
```

El instalador coloca los lanzadores en `~/.local/bin`. Esta carpeta debe estar en el PATH de la terminal. Se puede limitar la instalación con `--clients codex claude`, o instalar solo la terminal usando `--clients` sin valores. El registro de Claude requiere su ejecutable. Ejecutar nuevamente el instalador conserva los clientes anteriores. Las rutas de Python y del programa están fijadas en la configuración para evitar que un proyecto cambie el ejecutable.

| Cliente | Archivos de usuario |
| --- | --- |
| [Claude Code](https://code.claude.com/docs/en/mcp) | Registro por `claude mcp add --scope user` y avisos en `~/.claude/settings.json` |
| [Codex](https://developers.openai.com/codex/mcp/) | `~/.codex/config.toml` y `~/.codex/hooks.json`. [Revisión de hooks](https://developers.openai.com/codex/hooks/) |
| [OpenCode](https://opencode.ai/docs/mcp-servers/) | `~/.config/opencode/opencode.json` y complemento local `plugins/puente.js` |
| [Kimi Code](https://www.kimi.com/code/docs/en/kimi-code-cli/customization/mcp.html) | `~/.kimi-code/mcp.json` y `~/.kimi-code/config.toml`. También se prepara `~/.kimi/mcp.json` para el cliente anterior |
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.md) | `~/.dsh/cordis.patch.yml`, bloque de Puente compartido entre perfiles locales |
| [DeepSeek TUI](https://github.com/Forenxics/deepseek-tui/blob/main/docs/MCP.md) | `~/.deepseek/mcp.json` |
| [Warp](https://docs.warp.dev/agents/capabilities/mcp/) | `~/.warp/.mcp.json` |
| [Warp Agent CLI](https://docs.warp.dev/agents/cli/configuration/) | En Windows, `%LOCALAPPDATA%\warp\Warp\config\cli\.mcp.json` |

Con `--rules` se añade una sección delimitada a `~/.claude/CLAUDE.md` y `~/.agents/AGENTS.md`. En OpenCode se añade a sus reglas globales propias solo cuando ya existen. El instalador conserva el archivo generado `~/.codex/AGENTS.md`. En equipos que lo generan desde Claude, la siguiente sincronización incorpora el texto.

Los archivos reemplazados se guardan en la carpeta local `Puente/backups`. El registro de Claude lo administra su propio comando. Las copias pueden contener ajustes privados, por lo que hay que mantenerlas fuera de Git. Si un archivo cambia durante la instalación, se evita sobrescribir la edición ajena. Un bloque incompatible, un JSON con comentarios o una entrada homónima de otro programa detienen el cambio.

### Clientes y versiones

En un equipo con varias versiones, abre el cliente que corresponda a tus datos. Si OpenCode 1 dice que falta la tabla `session` en una base que ya usa `session_v2`, usa OpenCode 2 y conserva la base de conversaciones. Un primer listado en frío de OpenCode 2.6.5 puede acabar antes de la carga del complemento. En la prueba con un servidor local persistente se pudo ver `puente connected` al repetir la consulta tras unos segundos.

Los nombres `opencode2`, `kimi2` y `dsh` que reconocen las pruebas son accesos locales opcionales. El instalador de Puente no instala modelos, sustituye clientes, migra conversaciones ni cambia permisos de confianza.

### Retirar la integración

Desde el repositorio, usa `python3.13.exe -I install.py uninstall`. Retira los lanzadores, los bloques, los hooks y los servidores administrados. Conserva los mensajes, las copias de seguridad y los ajustes ajenos. Cierra y abre las aplicaciones para que descarguen los procesos que sigan en memoria.

### Verificación desde el código

```powershell
python3.13.exe -I tests/run.py
python3.13.exe -I tests/native.py
```

La primera batería usa directorios temporales para probar concurrencia, entrega, errores, hooks, CLI, MCP e instalación. La segunda usa los clientes locales disponibles con perfiles temporales. Comprueba el intercambio y la confirmación entre Codex y Claude Code, la detección de herramientas en OpenCode, Kimi Code y DeepSeek Harness, y los avisos donde el cliente los admite. Las respuestas de prueba se generan en el propio equipo. No se utilizan tokens reales ni inferencia facturada. Los servidores HTTP efímeros de prueba solo escuchan en 127.0.0.1. No forman parte del programa instalado.
