"""
carro-freecad-mcp — servidor MCP para manejar FreeCAD desde Claude.

Claude ──stdio──► este server (FastMCP) ──XML-RPC 127.0.0.1:9875──► addon CarroMCP
                                                                     (dentro de FreeCAD)

Todo en MILIMETROS y GRADOS (las unidades nativas de FreeCAD).
Requisitos: FreeCAD 0.21+ (probado en 1.1) con el addon CarroMCP + Python 3.10+ + mcp[cli]<2.
"""
from __future__ import annotations

import json
import os
import socket
import xmlrpc.client
from typing import Any, Optional

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError as _exc:  # mcp 2.x renombró FastMCP
    raise SystemExit(
        "Este servidor necesita mcp 1.x (FastMCP). Arreglo:\n"
        "  <venv>\\Scripts\\python.exe -m pip install \"mcp[cli]<2\""
    ) from _exc

HOST = os.environ.get("CARRO_FREECAD_HOST", "127.0.0.1")
PORT = int(os.environ.get("CARRO_FREECAD_PORT", "9875"))
MAX_CHARS = 40000

mcp = FastMCP("carro-freecad")


# ==========================================================================
# Puente
# ==========================================================================
def _proxy() -> xmlrpc.client.ServerProxy:
    return xmlrpc.client.ServerProxy("http://%s:%d" % (HOST, PORT), allow_none=True)


def _offline(exc: BaseException) -> str:
    return json.dumps({
        "ok": False,
        "error": "No encuentro FreeCAD en %s:%d (%s)." % (HOST, PORT, exc),
        "fix": "Abrí FreeCAD (el addon CarroMCP arranca solo). Si no, en la "
               "consola Python de FreeCAD: import carro_rpc; carro_rpc.start()",
    }, ensure_ascii=False)


# Helpers que viven en el namespace de FreeCAD (se envían una sola vez por sesión).
PRELUDE = r'''
import json, math
import FreeCAD as App
import Part
try:
    import FreeCADGui as Gui
except Exception:
    Gui = None

def _doc(create=True):
    d = App.ActiveDocument
    if d is None and create:
        d = App.newDocument("Carro")
    if d is None:
        raise RuntimeError("No hay documento abierto")
    return d

def _obj(name):
    o = _doc(False).getObject(name) or (_doc(False).getObjectsByLabel(name) or [None])[0]
    if o is None:
        raise RuntimeError("No existe el objeto %r" % name)
    return o

def _body(name=""):
    d = _doc()
    if name:
        b = d.getObject(name) or (d.getObjectsByLabel(name) or [None])[0]
        if b is None:
            b = d.addObject("PartDesign::Body", name)
        return b
    bodies = [o for o in d.Objects if o.TypeId == "PartDesign::Body"]
    if bodies:
        if Gui is not None:
            try:
                act = Gui.ActiveDocument.ActiveView.getActiveObject("pdbody")
                if act is not None:
                    return act
            except Exception:
                pass
        return bodies[-1]
    return d.addObject("PartDesign::Body", "Body")

def _origin_feature(body, role):
    for f in body.Origin.OriginFeatures:
        if f.Role == role or f.Name.startswith(role) or role in f.Name:
            return f
    raise RuntimeError("No encontré %s en el origen de %s" % (role, body.Name))

def _attach(obj, support):
    if hasattr(obj, "AttachmentSupport"):
        obj.AttachmentSupport = support
    else:
        obj.Support = support

def _placement(x=0, y=0, z=0, rx=0, ry=0, rz=0):
    return App.Placement(App.Vector(x, y, z), App.Rotation(rz, ry, rx))

def _vec(v):
    return [round(v.x, 4), round(v.y, 4), round(v.z, 4)]

def _summary(o):
    out = {"name": o.Name, "label": o.Label, "type": o.TypeId}
    shp = getattr(o, "Shape", None)
    if shp is not None and not shp.isNull():
        bb = shp.BoundBox
        out["bbox_mm"] = [round(bb.XLength, 3), round(bb.YLength, 3), round(bb.ZLength, 3)]
        try:
            out["volume_mm3"] = round(shp.Volume, 3)
        except Exception:
            pass
    st = getattr(o, "State", [])
    if st:
        out["state"] = list(st)
    return out

def _com(s):
    if hasattr(s, "CenterOfMass"):
        return _vec(s.CenterOfMass)
    sol = s.Solids
    if not sol:
        return None
    tot = sum(x.Volume for x in sol)
    c = App.Vector()
    for x in sol:
        c += x.CenterOfMass * (x.Volume / tot)
    return _vec(c)

def _recompute():
    d = _doc(False)
    d.recompute()
    bad = [o.Name for o in d.Objects if "Invalid" in o.State or "Error" in o.State]
    return bad
'''

_prelude_sent = {"done": False}


def run(_code: str, **args: Any) -> str:
    """Ejecuta `_code` dentro de FreeCAD con `_a` = args. Devuelve JSON."""
    code = "_a = json.loads(%r)\n%s" % (json.dumps(args), _code)
    try:
        p = _proxy()
        if not _prelude_sent["done"]:
            r = json.loads(p.run(PRELUDE))
            if not r.get("ok"):
                return json.dumps(r, ensure_ascii=False)
            _prelude_sent["done"] = True
        raw = p.run(code)
    except (ConnectionError, socket.error, OSError) as exc:
        _prelude_sent["done"] = False
        return _offline(exc)
    except xmlrpc.client.Fault as exc:
        return json.dumps({"ok": False, "error": str(exc)})
    data = json.loads(raw)
    if data.get("ok") and isinstance(data.get("result"), dict):
        res = data.pop("result")
        if not data.get("stdout"):
            data.pop("stdout", None)
        data.update(res)
    return json.dumps(data, ensure_ascii=False, default=str)[:MAX_CHARS]


# ==========================================================================
# 1. Conexión y documentos
# ==========================================================================
@mcp.tool()
def fc_status() -> str:
    """Verifica la conexión con FreeCAD y lista los documentos abiertos."""
    try:
        info = json.loads(_proxy().ping())
    except (ConnectionError, socket.error, OSError) as exc:
        return _offline(exc)
    _prelude_sent["done"] = False
    res = json.loads(run(r'''
_result = {"documents": [{"name": d.Name, "label": d.Label, "path": d.FileName or None,
                          "objects": len(d.Objects)} for d in App.listDocuments().values()],
           "active": App.ActiveDocument.Name if App.ActiveDocument else None}
'''))
    res.update(version=info.get("version"), gui=info.get("gui"))
    return json.dumps(res, ensure_ascii=False)


@mcp.tool()
def fc_new_document(name: str = "Pieza") -> str:
    """Crea un documento nuevo y lo activa."""
    return run(r'''
d = App.newDocument(_a["name"])
App.setActiveDocument(d.Name)
if Gui is not None:
    try:
        Gui.activateWorkbench("PartDesignWorkbench")
    except Exception:
        pass
_result = {"document": d.Name}
''', name=name)


@mcp.tool()
def fc_open(path: str) -> str:
    """Abre un archivo .FCStd (o importa STEP/IGES/STL en un documento nuevo)."""
    return run(r'''
p = _a["path"]
ext = p.lower().rsplit(".", 1)[-1]
if ext == "fcstd":
    d = App.openDocument(p)
else:
    import Import, Mesh
    d = App.newDocument("Importado")
    if ext in ("stl", "obj"):
        Mesh.insert(p, d.Name)
    else:
        Import.insert(p, d.Name)
    d.recompute()
App.setActiveDocument(d.Name)
_result = {"document": d.Name, "objects": [o.Name for o in d.Objects]}
''', path=path)


@mcp.tool()
def fc_save(path: str = "") -> str:
    """Guarda el documento activo. Con path (.FCStd) hace 'guardar como'."""
    return run(r'''
d = _doc(False)
if _a["path"]:
    d.saveAs(_a["path"])
else:
    if not d.FileName:
        raise RuntimeError("El documento nunca se guardó: pasá path=...FCStd")
    d.save()
_result = {"path": d.FileName}
''', path=path)


@mcp.tool()
def fc_export(path: str, objects: Optional[list[str]] = None) -> str:
    """Exporta a STEP, IGES, STL, OBJ o BREP según la extensión.

    objects: nombres a exportar. Por defecto, los objetos visibles con forma.
    """
    return run(r'''
import os
p = _a["path"]
ext = p.lower().rsplit(".", 1)[-1]
d = _doc(False)
if _a["objects"]:
    objs = [_obj(n) for n in _a["objects"]]
else:
    objs = [o for o in d.Objects if hasattr(o, "Shape") and not o.Shape.isNull()
            and (o.Visibility if hasattr(o, "Visibility") else True)
            and o.TypeId not in ("Sketcher::SketchObject",) and not o.TypeId.startswith("App::")]
    tops = [o for o in objs if o.TypeId == "PartDesign::Body"]
    if tops:
        objs = tops
if not objs:
    raise RuntimeError("Nada para exportar")
os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
if ext in ("stl", "obj"):
    import Mesh
    Mesh.export(objs, p)
elif ext == "brep":
    Part.makeCompound([o.Shape for o in objs]).exportBrep(p)
else:
    import Import
    Import.export(objs, p)
_result = {"path": p, "exists": os.path.exists(p), "objects": [o.Name for o in objs]}
''', path=path, objects=objects or [])


@mcp.tool()
def fc_screenshot(path: str, width: int = 1200, height: int = 900,
                  view: str = "isometric", fit: bool = True) -> str:
    """Captura la vista 3D a PNG para revisar el modelo a ojo.

    view: isometric | front | top | right | rear | bottom | left | current
    """
    return run(r'''
import os
if Gui is None or Gui.ActiveDocument is None:
    raise RuntimeError("La captura necesita FreeCAD con interfaz y un documento abierto")
v = Gui.ActiveDocument.ActiveView
m = {"isometric": "viewIsometric", "front": "viewFront", "top": "viewTop",
     "right": "viewRight", "rear": "viewRear", "bottom": "viewBottom", "left": "viewLeft"}
if _a["view"] in m:
    getattr(v, m[_a["view"]])()
if _a["fit"]:
    v.fitAll()
p = os.path.abspath(_a["path"])
os.makedirs(os.path.dirname(p), exist_ok=True)
v.saveImage(p, int(_a["width"]), int(_a["height"]), "White")
_result = {"image": p, "exists": os.path.exists(p)}
''', path=path, width=width, height=height, view=view, fit=fit)


# ==========================================================================
# 2. Inspección
# ==========================================================================
@mcp.tool()
def fc_list_objects() -> str:
    """Árbol del documento activo: nombre, tipo, caja envolvente y volumen."""
    return run(r'''
d = _doc(False)
_result = {"document": d.Name, "objects": [_summary(o) for o in d.Objects]}
''')


@mcp.tool()
def fc_list_edges(object: str, limit: int = 200) -> str:
    """Lista aristas (índice 1-based, tipo, punto medio, largo) de un objeto.

    Los índices cambian después de cada operación: listá y usalos enseguida.
    """
    return run(r'''
o = _obj(_a["object"])
out = []
for i, e in enumerate(o.Shape.Edges, 1):
    if i > _a["limit"]:
        break
    mid = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
    item = {"i": i, "type": type(e.Curve).__name__, "mid": _vec(mid), "len": round(e.Length, 3)}
    if hasattr(e.Curve, "Radius"):
        item["r"] = round(e.Curve.Radius, 3)
    out.append(item)
_result = {"object": o.Name, "count": len(o.Shape.Edges), "edges": out}
''', object=object, limit=limit)


@mcp.tool()
def fc_list_faces(object: str, limit: int = 200) -> str:
    """Lista caras (índice 1-based, tipo, centro, normal, área) de un objeto."""
    return run(r'''
o = _obj(_a["object"])
out = []
for i, f in enumerate(o.Shape.Faces, 1):
    if i > _a["limit"]:
        break
    item = {"i": i, "type": type(f.Surface).__name__, "center": _vec(f.CenterOfMass),
            "area": round(f.Area, 3)}
    try:
        u0, u1, v0, v1 = f.ParameterRange
        item["normal"] = _vec(f.normalAt((u0 + u1) / 2, (v0 + v1) / 2))
    except Exception:
        pass
    out.append(item)
_result = {"object": o.Name, "count": len(o.Shape.Faces), "faces": out}
''', object=object, limit=limit)


@mcp.tool()
def fc_mass_properties(object: str, density_g_cm3: float = 1.24) -> str:
    """Volumen, área, centro de masa y masa estimada (densidad por defecto: PLA 1.24)."""
    return run(r'''
s = _obj(_a["object"]).Shape
vol = s.Volume
_result = {"volume_mm3": round(vol, 3), "area_mm2": round(s.Area, 3),
           "center_of_mass_mm": _com(s),
           "mass_g": round(vol / 1000.0 * _a["density_g_cm3"], 3),
           "bbox_mm": [round(s.BoundBox.XLength, 3), round(s.BoundBox.YLength, 3),
                       round(s.BoundBox.ZLength, 3)]}
''', object=object, density_g_cm3=density_g_cm3)


# ==========================================================================
# 3. Part: sólidos primitivos y booleanas (rápido para piezas simples)
# ==========================================================================
@mcp.tool()
def fc_primitive(kind: str, name: str = "", length: float = 10, width: float = 10,
                 height: float = 10, radius: float = 5, radius2: float = 0,
                 x: float = 0, y: float = 0, z: float = 0,
                 rx: float = 0, ry: float = 0, rz: float = 0) -> str:
    """Crea un sólido Part: box | cylinder | sphere | cone | torus.

    box usa length/width/height; cylinder radius/height; sphere radius;
    cone radius (base), radius2 (punta), height; torus radius (mayor), radius2 (tubo).
    Posición en mm y rotación en grados (rx, ry, rz).
    """
    return run(r'''
d = _doc()
k = _a["kind"].lower()
types = {"box": "Part::Box", "cylinder": "Part::Cylinder", "sphere": "Part::Sphere",
         "cone": "Part::Cone", "torus": "Part::Torus"}
if k not in types:
    raise RuntimeError("kind debe ser uno de %s" % list(types))
o = d.addObject(types[k], _a["name"] or k.capitalize())
if k == "box":
    o.Length, o.Width, o.Height = _a["length"], _a["width"], _a["height"]
elif k == "cylinder":
    o.Radius, o.Height = _a["radius"], _a["height"]
elif k == "sphere":
    o.Radius = _a["radius"]
elif k == "cone":
    o.Radius1, o.Radius2, o.Height = _a["radius"], _a["radius2"], _a["height"]
elif k == "torus":
    o.Radius1, o.Radius2 = _a["radius"], _a["radius2"] or 1
o.Placement = _placement(_a["x"], _a["y"], _a["z"], _a["rx"], _a["ry"], _a["rz"])
_recompute()
_result = _summary(o)
''', kind=kind, name=name, length=length, width=width, height=height, radius=radius,
        radius2=radius2, x=x, y=y, z=z, rx=rx, ry=ry, rz=rz)


@mcp.tool()
def fc_boolean(operation: str, base: str, tools: list[str], name: str = "") -> str:
    """Booleana Part entre objetos: cut | fuse | common. Oculta los originales."""
    return run(r'''
d = _doc(False)
op = _a["operation"].lower()
b = _obj(_a["base"])
ts = [_obj(n) for n in _a["tools"]]
if op == "cut":
    t = ts[0] if len(ts) == 1 else d.addObject("Part::MultiFuse", "Herramientas")
    if len(ts) > 1:
        t.Shapes = ts
    o = d.addObject("Part::Cut", _a["name"] or "Corte")
    o.Base, o.Tool = b, t
elif op == "fuse":
    o = d.addObject("Part::MultiFuse", _a["name"] or "Union")
    o.Shapes = [b] + ts
elif op == "common":
    o = d.addObject("Part::MultiCommon", _a["name"] or "Interseccion")
    o.Shapes = [b] + ts
else:
    raise RuntimeError("operation: cut | fuse | common")
for s in [b] + ts:
    if hasattr(s, "Visibility"):
        s.Visibility = False
_recompute()
_result = _summary(o)
''', operation=operation, base=base, tools=tools, name=name)


@mcp.tool()
def fc_set_placement(object: str, x: float = 0, y: float = 0, z: float = 0,
                     rx: float = 0, ry: float = 0, rz: float = 0) -> str:
    """Mueve/rota un objeto (posición absoluta en mm, rotación en grados)."""
    return run(r'''
o = _obj(_a["object"])
o.Placement = _placement(_a["x"], _a["y"], _a["z"], _a["rx"], _a["ry"], _a["rz"])
_recompute()
_result = _summary(o)
''', object=object, x=x, y=y, z=z, rx=rx, ry=ry, rz=rz)


# ==========================================================================
# 4. PartDesign: modelado paramétrico (sketch → pad/pocket/revolve)
# ==========================================================================
@mcp.tool()
def fc_sketch(geometry: list[dict], plane: str = "XY", offset_mm: float = 0,
              name: str = "", body: str = "") -> str:
    """Crea un sketch dentro de un Body de PartDesign con toda su geometría.

    plane: XY | XZ | YZ (planos de origen del Body).
    geometry (mm, grados):
      {"type":"rect","cx":0,"cy":0,"w":60,"h":40}
      {"type":"circle","cx":0,"cy":0,"d":20}          (o "r")
      {"type":"arc","cx":0,"cy":0,"r":10,"start_deg":0,"end_deg":90}
      {"type":"polyline","points":[[0,0],[10,0],[10,5]],"closed":true}
      {"type":"line","x1":0,"y1":0,"x2":10,"y2":0}
      {"type":"slot","x1":0,"y1":0,"x2":20,"y2":0,"w":6}
    Los perfiles cerrados quedan listos para fc_pad / fc_pocket / fc_revolve.
    """
    return run(r'''
import Sketcher
b = _body(_a["body"])
d = b.Document
pl = _a["plane"].upper()
if pl not in ("XY", "XZ", "YZ"):
    raise RuntimeError("plane: XY | XZ | YZ")
sk = b.newObject("Sketcher::SketchObject", _a["name"] or "Sketch")
_attach(sk, [(_origin_feature(b, pl + "_Plane"), "")])
sk.MapMode = "FlatFace"
sk.AttachmentOffset = App.Placement(App.Vector(0, 0, _a["offset_mm"]), App.Rotation())
V = App.Vector

def poly(pts, closed):
    pts = [V(p[0], p[1], 0) for p in pts]
    if closed and (pts[0] - pts[-1]).Length > 1e-9:
        pts.append(pts[0])
    ids = []
    for p, q in zip(pts[:-1], pts[1:]):
        ids.append(sk.addGeometry(Part.LineSegment(p, q), False))
    for i, j in zip(ids[:-1], ids[1:]):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, j, 1))
    if closed and len(ids) > 1:
        sk.addConstraint(Sketcher.Constraint("Coincident", ids[-1], 2, ids[0], 1))
    return ids

count = 0
for g in _a["geometry"]:
    t = g.get("type")
    if t == "rect":
        cx, cy, w, h = g.get("cx", 0), g.get("cy", 0), g["w"], g["h"]
        ids = poly([[cx - w/2, cy - h/2], [cx + w/2, cy - h/2], [cx + w/2, cy + h/2],
                    [cx - w/2, cy + h/2]], True)
        for k in (0, 2):
            sk.addConstraint(Sketcher.Constraint("Horizontal", ids[k]))
        for k in (1, 3):
            sk.addConstraint(Sketcher.Constraint("Vertical", ids[k]))
    elif t == "circle":
        r = g.get("r", g.get("d", 0) / 2.0)
        sk.addGeometry(Part.Circle(V(g.get("cx", 0), g.get("cy", 0), 0), V(0, 0, 1), r), False)
    elif t == "arc":
        c = Part.Circle(V(g.get("cx", 0), g.get("cy", 0), 0), V(0, 0, 1), g["r"])
        sk.addGeometry(Part.ArcOfCircle(c, math.radians(g.get("start_deg", 0)),
                                        math.radians(g.get("end_deg", 90))), False)
    elif t == "polyline":
        poly(g["points"], g.get("closed", True))
    elif t == "line":
        sk.addGeometry(Part.LineSegment(V(g["x1"], g["y1"], 0), V(g["x2"], g["y2"], 0)), False)
    elif t == "slot":
        p1, p2, r = V(g["x1"], g["y1"], 0), V(g["x2"], g["y2"], 0), g["w"] / 2.0
        dvec = p2 - p1
        ang = math.atan2(dvec.y, dvec.x)
        n = V(-math.sin(ang), math.cos(ang), 0) * r
        a1 = Part.ArcOfCircle(Part.Circle(p1, V(0, 0, 1), r), ang + math.pi/2, ang + 3*math.pi/2)
        a2 = Part.ArcOfCircle(Part.Circle(p2, V(0, 0, 1), r), ang - math.pi/2, ang + math.pi/2)
        i1 = sk.addGeometry(a1, False); i2 = sk.addGeometry(a2, False)
        l1 = sk.addGeometry(Part.LineSegment(p1 - n, p2 - n), False)
        l2 = sk.addGeometry(Part.LineSegment(p2 + n, p1 + n), False)
        sk.addConstraint(Sketcher.Constraint("Coincident", i1, 2, l1, 1))
        sk.addConstraint(Sketcher.Constraint("Coincident", l1, 2, i2, 1))
        sk.addConstraint(Sketcher.Constraint("Coincident", i2, 2, l2, 1))
        sk.addConstraint(Sketcher.Constraint("Coincident", l2, 2, i1, 1))
    else:
        raise RuntimeError("tipo de geometría desconocido: %r" % t)
    count += 1
bad = _recompute()
_result = {"sketch": sk.Name, "body": b.Name, "plane": pl, "entities": count,
           "geometry_count": sk.GeometryCount, "errors": bad}
''', geometry=geometry, plane=plane, offset_mm=offset_mm, name=name, body=body)


@mcp.tool()
def fc_pad(sketch: str, length_mm: float, reversed: bool = False,
           midplane: bool = False, name: str = "") -> str:
    """Extruye (Pad) un sketch cerrado: agrega material."""
    return run(r'''
sk = _obj(_a["sketch"])
b = sk.getParentGeoFeatureGroup()
f = b.newObject("PartDesign::Pad", _a["name"] or "Pad")
f.Profile = sk
f.Length = _a["length_mm"]
f.Reversed = _a["reversed"]
f.Midplane = _a["midplane"]
b.Tip = f
sk.Visibility = False
bad = _recompute()
_result = dict(_summary(f), errors=bad)
''', sketch=sketch, length_mm=length_mm, reversed=reversed, midplane=midplane, name=name)


@mcp.tool()
def fc_pocket(sketch: str, length_mm: float = 10, through_all: bool = False,
              reversed: bool = False, name: str = "") -> str:
    """Vacía (Pocket) material con un sketch cerrado. through_all=True atraviesa todo.

    Agujeros: un sketch con círculos + fc_pocket(through_all=True).
    """
    return run(r'''
sk = _obj(_a["sketch"])
b = sk.getParentGeoFeatureGroup()
f = b.newObject("PartDesign::Pocket", _a["name"] or "Pocket")
f.Profile = sk
if _a["through_all"]:
    f.Type = "ThroughAll"
else:
    f.Length = _a["length_mm"]
f.Reversed = _a["reversed"]
b.Tip = f
sk.Visibility = False
bad = _recompute()
base = f.BaseFeature
v0 = base.Shape.Volume if base is not None and not base.Shape.isNull() else None
def _removed():
    return v0 is not None and not f.Shape.isNull() and f.Shape.Volume < v0 - 1e-6
flipped = False
if not _removed():
    f.Reversed = not f.Reversed
    bad = _recompute()
    flipped = True
    if not _removed():
        f.Reversed = not f.Reversed
        bad = _recompute()
        flipped = False
_result = dict(_summary(f), errors=bad, auto_flipped=flipped)
''', sketch=sketch, length_mm=length_mm, through_all=through_all, reversed=reversed, name=name)


@mcp.tool()
def fc_revolve(sketch: str, angle_deg: float = 360, axis: str = "V_Axis",
               subtract: bool = False, name: str = "") -> str:
    """Revoluciona un sketch. axis: V_Axis | H_Axis (ejes del sketch) | X | Y | Z (del Body).

    subtract=True hace un Groove (quita material).
    """
    return run(r'''
sk = _obj(_a["sketch"])
b = sk.getParentGeoFeatureGroup()
f = b.newObject("PartDesign::Groove" if _a["subtract"] else "PartDesign::Revolution",
                _a["name"] or ("Groove" if _a["subtract"] else "Revolution"))
f.Profile = sk
ax = _a["axis"]
if ax in ("V_Axis", "H_Axis"):
    f.ReferenceAxis = (sk, [ax])
else:
    f.ReferenceAxis = (_origin_feature(b, ax.upper() + "_Axis"), [""])
f.Angle = _a["angle_deg"]
b.Tip = f
sk.Visibility = False
bad = _recompute()
_result = dict(_summary(f), errors=bad)
''', sketch=sketch, angle_deg=angle_deg, axis=axis, subtract=subtract, name=name)


def _dress(kind: str, prop: str, object: str, edges: list[int], value: float, name: str) -> str:
    return run(r'''
o = _obj(_a["object"])
subs = ["Edge%d" % int(i) for i in _a["edges"]]
if o.TypeId == "PartDesign::Body":
    o = o.Tip
b = o.getParentGeoFeatureGroup() if hasattr(o, "getParentGeoFeatureGroup") else None
if b is not None and b.TypeId == "PartDesign::Body":
    f = b.newObject("PartDesign::" + _a["kind"], _a["name"] or _a["kind"])
    f.Base = (o, subs)
    setattr(f, _a["prop"], _a["value"])
    b.Tip = f
else:
    d = _doc(False)
    f = d.addObject("Part::" + _a["kind"], _a["name"] or _a["kind"])
    f.Base = o
    f.Edges = [(int(i), _a["value"], _a["value"]) for i in _a["edges"]]
    o.Visibility = False
bad = _recompute()
_result = dict(_summary(f), errors=bad)
''', kind=kind, prop=prop, object=object, edges=edges, value=value, name=name)


@mcp.tool()
def fc_fillet(object: str, edges: list[int], radius_mm: float, name: str = "") -> str:
    """Redondeo de aristas (índices de fc_list_edges). Pasá todas en una sola llamada."""
    return _dress("Fillet", "Radius", object, edges, radius_mm, name)


@mcp.tool()
def fc_chamfer(object: str, edges: list[int], size_mm: float, name: str = "") -> str:
    """Chaflán de aristas (índices de fc_list_edges)."""
    return _dress("Chamfer", "Size", object, edges, size_mm, name)


@mcp.tool()
def fc_pattern_polar(feature: str, count: int, angle_deg: float = 360,
                     axis: str = "Z", name: str = "") -> str:
    """Patrón circular de una feature de PartDesign alrededor de un eje del Body (X|Y|Z)."""
    return run(r'''
src = _obj(_a["feature"])
b = src.getParentGeoFeatureGroup()
f = b.newObject("PartDesign::PolarPattern", _a["name"] or "PolarPattern")
f.Originals = [src]
f.Axis = (_origin_feature(b, _a["axis"].upper() + "_Axis"), [""])
f.Angle = _a["angle_deg"]
f.Occurrences = int(_a["count"])
b.Tip = f
src.Visibility = False
bad = _recompute()
_result = dict(_summary(f), errors=bad)
''', feature=feature, count=count, angle_deg=angle_deg, axis=axis, name=name)


# ==========================================================================
# 5. Parámetros (hoja de cálculo + expresiones)
# ==========================================================================
@mcp.tool()
def fc_parameters() -> str:
    """Lista los parámetros de la hoja 'Parametros' (alias → valor)."""
    return run(r'''
d = _doc(False)
s = d.getObject("Parametros")
out = {}
if s is not None:
    for row in range(1, 200):
        alias = s.getAlias("B%d" % row)
        if alias:
            out[alias] = getattr(s, alias)
_result = {"parameters": out}
''')


@mcp.tool()
def fc_set_parameter(name: str, value: str) -> str:
    """Crea o cambia un parámetro (ej. name='ancho', value='60 mm') y recalcula.

    Usalo en propiedades con fc_bind(object, 'Length', 'Parametros.ancho').
    """
    return run(r'''
d = _doc()
s = d.getObject("Parametros") or d.addObject("Spreadsheet::Sheet", "Parametros")
row = None
for r in range(1, 200):
    if s.getAlias("B%d" % r) == _a["name"]:
        row = r
        break
if row is None:
    row = 1
    while s.getContents("A%d" % row):
        row += 1
    s.set("A%d" % row, _a["name"])
    s.setAlias("B%d" % row, _a["name"])
s.set("B%d" % row, "=" + _a["value"] if not _a["value"].startswith("=") else _a["value"])
bad = _recompute()
_result = {"name": _a["name"], "value": getattr(s, _a["name"], None), "errors": bad}
''', name=name, value=value)


@mcp.tool()
def fc_bind(object: str, property: str, expression: str) -> str:
    """Liga una propiedad a una expresión (ej. 'Parametros.ancho * 2'). Vacío la desliga."""
    return run(r'''
o = _obj(_a["object"])
o.setExpression(_a["property"], _a["expression"] or None)
bad = _recompute()
_result = {"object": o.Name, "property": _a["property"],
           "value": str(getattr(o, _a["property"], None)), "errors": bad}
''', object=object, property=property, expression=expression)


# ==========================================================================
# 6. Corregir y escotilla
# ==========================================================================
@mcp.tool()
def fc_delete(name: str) -> str:
    """Borra un objeto por nombre (o etiqueta)."""
    return run(r'''
o = _obj(_a["name"])
n = o.Name
o.Document.removeObject(n)
bad = _recompute()
_result = {"deleted": n, "errors": bad}
''', name=name)


@mcp.tool()
def fc_recompute() -> str:
    """Fuerza el recálculo y devuelve los objetos con error."""
    return run(r'''
bad = _recompute()
_result = {"errors": bad}
''')


@mcp.tool()
def fc_execute(code: str) -> str:
    """Escotilla: ejecuta Python crudo dentro de FreeCAD (namespace persistente).

    Tenés App, Gui, Part y los helpers _doc(), _obj(n), _body(), _summary(o).
    Dejá la respuesta en la variable `_result`.
    """
    return run(code)


if __name__ == "__main__":
    mcp.run()
