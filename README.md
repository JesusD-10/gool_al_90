# Gool al 90

Ejecuta desde esta carpeta en PowerShell:

```powershell
python -m pip install --target .deps -r requirements.txt
python app.py
```

La web local abre en http://127.0.0.1:8090. Para actualizar el catálogo desde un nuevo respaldo, ejecuta `python datos.py RUTA_DEL_DUMP --fecha AAAA-MM-DD --salida partidos.json` y reinicia el servidor. El catálogo es una foto de la base en la fecha de corte. Los antecedentes y probabilidades proceden del archivo. El registro de usuarios del nuevo proyecto es independiente.

## API para apps móviles

El mismo servidor expone una API JSON en `/api/v1` para las apps Android e iOS, con login por token. Consulta [API.md](API.md).

## Operación

Configura `GOOL_TELEGRAM` con la URL HTTPS oficial del canal. Las probabilidades y selecciones se muestran gratis al iniciar. El editor puede guardar una selección por partido con `python app.py --seleccion ID_PARTIDO --mercado "Texto del mercado" --motivo "Análisis" --stake 2 --pro`. El ID está en la dirección de la ficha. Omite `--pro` para las selecciones gratuitas.

Para activar suscripciones coloca el QR real en `privado/yape.png`, configura `GOOL_PRECIO` en soles y `GOOL_PRO_PAGO=1`, y reinicia la aplicación. El período inicial configurado es de 30 días. El comprobante queda pendiente hasta que el administrador confirme el abono en Yape. Desde la carpeta del servidor:

```powershell
python app.py --pendientes
python app.py --captura ID_PAGO
python app.py --aprobar ID_PAGO
```

Para denegar una solicitud usa `--rechazar ID_PAGO`. La copia de la captura se abre desde el directorio privado. Las cuentas, comprobantes, selecciones y la clave de sesión se guardan en `privado`. Para cambiar la ubicación configura `GOOL_DATA`. El servidor solo publica archivos de `static`. El alojamiento de producción requiere almacenamiento persistente, HTTPS, `GOOL_HTTPS=1` y un proxy al proceso local.
