# carro-freecad-mcp

Servidor MCP propio para manejar **FreeCAD** desde Claude.
Hermano de [carro-inventor-mcp](https://github.com/leonarpro68-cmd/carro-inventor-mcp): mismas ideas
(sketch → pad/pocket/revolve, redondeos, patrones, parámetros, exportar y capturar), pero sobre
FreeCAD, que es **gratis y de código abierto**. Probado en FreeCAD 1.1.

## Inicio rápido

**Requisitos:** Windows 10/11 · [FreeCAD](https://www.freecad.org/downloads.php) 0.21 o más nuevo (probado en 1.1) ·
Python 3.10+ (el instalador lo busca o lo instala con winget) · Claude Desktop o Claude Code.

```powershell
git clone https://github.com/leonarpro68-cmd/carro-freecad-mcp.git
cd carro-freecad-mcp
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

El instalador crea el venv en `%LOCALAPPDATA%\carro-freecad-mcp\.venv`, instala `mcp[cli]<2` y copia
el addon **CarroMCP** a la carpeta `Mod` de FreeCAD (`%APPDATA%\FreeCAD\v1-1\Mod` y `%APPDATA%\FreeCAD\Mod`).

Registrar el MCP en la IA:

- **Claude Desktop:** Settings → Extensiones → "Instalar extensión sin empaquetar" → elegí la carpeta `carro-freecad-mcp`.
- **Claude Code:**
  ```powershell
  claude mcp add carro-freecad --scope user -- "$env:LOCALAPPDATA\carro-freecad-mcp\.venv\Scripts\python.exe" "$PWD\src\server.py"
  ```

Abrí FreeCAD (en *Ver → Paneles → Vista de informe* aparece `Carro MCP: escuchando en 127.0.0.1:9875`),
reiniciá Claude y pedile: `corre fc_status`.

## Cómo funciona

```
Claude ──stdio──► src/server.py ──XML-RPC 127.0.0.1:9875──► addon CarroMCP (dentro de FreeCAD)
                  (FastMCP)                                  hilo principal vía QTimer
```

- El addon (`addon/CarroMCP`) arranca solo al abrir FreeCAD y escucha **solo en localhost**.
- Cada tool arma un pedacito de Python que corre en el **hilo principal** de FreeCAD (un `QTimer`
  vacía la cola), así no hay choques de hilos con Qt ni con el documento.
- FreeCAD trabaja nativo en **mm y grados**: no hay conversiones.
- Si no querés el autoarranque, en la consola Python de FreeCAD: `import carro_rpc; carro_rpc.start()`.

## Tools

| Tool | Para qué |
|---|---|
| `fc_status` | conectar, versión, documentos abiertos |
| `fc_new_document` / `fc_open` / `fc_save` | ciclo de vida del documento (abre .FCStd, importa STEP/IGES/STL) |
| `fc_export` | STEP / IGES / STL / OBJ / BREP por extensión |
| `fc_screenshot` | PNG de la vista (isométrica, frente, arriba…) para revisar a ojo |
| `fc_list_objects` / `fc_list_edges` / `fc_list_faces` | inspección |
| `fc_sketch` | sketch completo de una: rect, círculo, arco, polilínea, línea, ranura |
| `fc_pad` / `fc_pocket` / `fc_revolve` | sólidos PartDesign (agregar, quitar, revolucionar o ranurar) |
| `fc_fillet` / `fc_chamfer` | acabados de aristas |
| `fc_pattern_polar` | patrón circular (agujeros de brida, lóbulos, rayos) |
| `fc_primitive` / `fc_boolean` / `fc_set_placement` | Part: cubo, cilindro, esfera, cono, toro + cortar/unir/intersectar |
| `fc_parameters` / `fc_set_parameter` / `fc_bind` | paramétrico con hoja de cálculo `Parametros` |
| `fc_mass_properties` | volumen, área, centro de masa, masa (PLA por defecto) |
| `fc_delete` / `fc_recompute` | corregir y recalcular |
| `fc_execute` | escotilla: Python crudo dentro de FreeCAD, namespace persistente |

### Ejemplo: brida paramétrica

```
fc_new_document(name="Brida")
fc_set_parameter(name="alto", value="8 mm")
fc_sketch(geometry=[{"type":"circle","cx":0,"cy":0,"d":80},
                    {"type":"circle","cx":0,"cy":0,"d":30}], name="Disco")
fc_pad(sketch="Disco", length_mm=8)
fc_bind(object="Pad", property="Length", expression="Parametros.alto")
fc_sketch(geometry=[{"type":"circle","cx":30,"cy":0,"d":8}], name="Agujero")
fc_pocket(sketch="Agujero", through_all=True)
fc_pattern_polar(feature="Pocket", count=6)
fc_set_parameter(name="alto", value="12 mm")      # toda la pieza se actualiza
fc_export(path="C:\\temp\\brida.step")
```

### `fc_sketch`: formato de geometría

```json
[
  {"type":"rect","cx":0,"cy":0,"w":60,"h":40},
  {"type":"circle","cx":0,"cy":0,"d":20},
  {"type":"arc","cx":0,"cy":0,"r":10,"start_deg":0,"end_deg":90},
  {"type":"polyline","points":[[0,0],[10,0],[10,5]],"closed":true},
  {"type":"line","x1":0,"y1":0,"x2":10,"y2":0},
  {"type":"slot","x1":0,"y1":0,"x2":20,"y2":0,"w":6}
]
```

`plane` = `XY | XZ | YZ` del Body, con `offset_mm` opcional para subir el sketch.

## Trampas conocidas

- **Índices de aristas y caras cambian** después de cada operación. Listá con `fc_list_edges` y aplicá enseguida.
- **Redondeos y chaflanes al final.** Si después cambiás un parámetro que cambia la forma, el fillet
  puede perder sus aristas (es el problema de *nombres topológicos* de FreeCAD) y queda en error:
  borralo con `fc_delete` y volvé a hacerlo.
- `fc_pocket` **se da vuelta solo** si el corte no saca material (`auto_flipped: true` en la respuesta).
- Las capturas necesitan FreeCAD con interfaz (no `freecadcmd`).
- Si una tool tarda 300 s, casi siempre hay un **diálogo abierto en FreeCAD** esperando un clic.

## Si algo falla

| Síntoma | Qué hacer |
|---|---|
| `No encuentro FreeCAD en 127.0.0.1:9875` | abrí FreeCAD; si igual falla, en su consola Python: `import carro_rpc; carro_rpc.start()` |
| No aparece `Carro MCP: escuchando` | ¿está `CarroMCP` en `%APPDATA%\FreeCAD\v1-1\Mod`? volvé a correr `install.ps1` |
| `no pude abrir el puerto 9875` | otro FreeCAD ya lo usa: cerrá las ventanas de FreeCAD que sobran |
| El server no aparece en Claude | Desktop: instalalo como extensión. Code: `claude mcp list` |
| `ModuleNotFoundError: mcp.server.fastmcp` | `<venv>\Scripts\python.exe -m pip install "mcp[cli]<2"` |

Puerto distinto: variable de entorno `CARRO_FREECAD_PORT` en el server y `carro_rpc.start(puerto)` en FreeCAD.

## Licencia

MIT.
