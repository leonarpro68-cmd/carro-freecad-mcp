# Arranca el puente de Carro MCP cuando se abre FreeCAD.
import FreeCAD

try:
    import carro_rpc
    carro_rpc.start()
except Exception as _exc:  # noqa: BLE001
    FreeCAD.Console.PrintError("Carro MCP: no arrancó (%s)\n" % _exc)
