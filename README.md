# Monitor de pisos – Porta · Congrés · Sagrera · Sant Andreu · Navas · Sant Martí

Cada 10 minutos revisa Fotocasa (que hoy comparte anuncios con Habitaclia), Pisos.com,
Milanuncios y las webs de 8 inmobiliarias de la zona. Cuando aparece un piso nuevo que cumple:

- máximo **1.250 €/mes**
- mínimo **2 habitaciones** (⭐ si tiene 3 o terraza)
- **50 m²** o más (si el anuncio no lo dice, igual avisa)
- **terraza o balcón** (si dice "balcón francés" o "balconcito" avisa con una advertencia)
- **larga estancia** (descarta temporada, Spotahome, "11 meses", etc.)

…crea un *issue* en este repositorio. GitHub te manda un **email** al instante, y si instalás
la app de GitHub en el celular, también una **notificación push**.

Corre en servidores de GitHub, gratis. No hace falta tener ninguna computadora prendida.

## Instalación (10 minutos, una sola vez)

1. Creá una cuenta en https://github.com (gratis) con tu email.
2. Arriba a la derecha: **+ → New repository**.
   - Nombre: `monitor-pisos`
   - Marcá **Public**: así los minutos son ilimitados. El repo no tiene datos personales, solo anuncios públicos.
   - Clic en **Create repository**.
3. En la página del repo nuevo: **uploading an existing file**. Arrastrá **todo el contenido**
   de esta carpeta, incluida la carpeta oculta `.github`.
   En Mac, en el Finder, apretá `Cmd + Shift + .` para ver las carpetas ocultas.
   Después: **Commit changes**.
4. Pestaña **Actions**: si pide habilitarlas, clic en *I understand… enable them*.
5. En Actions → **Monitor de pisos** → **Run workflow**, para la primera pasada.
   Esa primera pasada te avisa de lo que hoy ya cumple los filtros.
6. Revisá que lleguen los emails: en https://github.com/settings/notifications, en
   "Subscriptions → Watching", tiene que estar tildado **Email**.
7. Opcional, para push en el celular: instalá la app **GitHub**. En Notifications activá
   "Participating" y "Watching".

## Ajustar filtros

Editá las primeras líneas de `monitor.py` (`MAX_PRICE`, `MIN_ROOMS`, `MIN_SURFACE`) desde la web
de GitHub (ícono del lápiz) y guardá. Para agregar la web de otra inmobiliaria, sumala a
`agencias_vigiladas.json` con la URL de su listado de alquileres.

## Qué NO cubre (y cómo cubrirlo)

Idealista, Yaencontre e Indomio bloquean los accesos automáticos. Para esos portales creá las
**alertas de la app de cada portal** (ver la guía), que también son casi instantáneas.
