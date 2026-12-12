"""
carro_rpc — puente XML-RPC que corre DENTRO de FreeCAD.

Escucha en 127.0.0.1:9875 (solo local). Cada pedido trae código Python que se
ejecuta en el hilo principal de FreeCAD (el de la GUI) mediante un QTimer, así
no hay problemas de hilos con Qt ni con el documento.

El código puede dejar su respuesta en la variable `_result`; se devuelve como
JSON junto con lo que haya impreso por stdout.
"""
from __future__ import annotations

import contextlib
import io
import json
import queue
import threading
import traceback
from xmlrpc.server import SimpleXMLRPCServer

import FreeCAD as App

HOST = "127.0.0.1"
PORT = 9875
TIMEOUT_S = 300

_queue: "queue.Queue" = queue.Queue()
_namespace: dict = {}
_state = {"server": None, "thread": None, "timer": None}


def _execute(code: str) -> str:
    ns = _namespace
    ns.setdefault("App", App)
    ns.setdefault("FreeCAD", App)
    if App.GuiUp:
        import FreeCADGui as Gui
        ns.setdefault("Gui", Gui)
        ns.setdefault("FreeCADGui", Gui)
    ns["_result"] = None
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<carro-mcp>", "exec"), ns)
        out = {"ok": True, "result": ns.get("_result"), "stdout": buf.getvalue()}
    except Exception as exc:  # noqa: BLE001
        out = {"ok": False,
               "error": "%s: %s" % (type(exc).__name__, exc),
               "trace": traceback.format_exc(limit=6).splitlines()[-8:],
               "stdout": buf.getvalue()}
    return json.dumps(out, ensure_ascii=False, default=str)


def _drain() -> None:
    """Corre en el hilo principal: procesa los pedidos pendientes."""
    while True:
        try:
            code, done, box = _queue.get_nowait()
        except queue.Empty:
            return
        box.append(_execute(code))
        done.set()


def _run(code: str) -> str:
    """Método XML-RPC: lo llama el servidor MCP desde afuera."""
    if not App.GuiUp:  # freecadcmd: no hay bucle Qt, se ejecuta directo
        return _execute(code)
    done, box = threading.Event(), []
    _queue.put((code, done, box))
    if not done.wait(TIMEOUT_S):
        return json.dumps({"ok": False, "error":
                           "FreeCAD no respondió en %d s (¿hay un diálogo abierto?)" % TIMEOUT_S})
    return box[0]


def _ping() -> str:
    return json.dumps({"ok": True, "version": ".".join(App.Version()[:3]),
                       "gui": bool(App.GuiUp)})


def start(port: int = PORT) -> bool:
    if _state["server"] is not None:
        return True
    try:
        srv = SimpleXMLRPCServer((HOST, port), allow_none=True, logRequests=False)
    except OSError as exc:
        App.Console.PrintWarning("Carro MCP: no pude abrir el puerto %d (%s)\n" % (port, exc))
        return False
    srv.register_function(_run, "run")
    srv.register_function(_ping, "ping")
    th = threading.Thread(target=srv.serve_forever, name="carro-mcp-rpc", daemon=True)
    th.start()
    _state.update(server=srv, thread=th)
    if App.GuiUp:
        try:
            from PySide import QtCore
        except ImportError:
            from PySide6 import QtCore
        timer = QtCore.QTimer()
        timer.timeout.connect(_drain)
        timer.start(50)
        _state["timer"] = timer
    App.Console.PrintMessage("Carro MCP: escuchando en %s:%d\n" % (HOST, port))
    return True


def stop() -> None:
    srv = _state.get("server")
    if srv is not None:
        srv.shutdown()
        srv.server_close()
    timer = _state.get("timer")
    if timer is not None:
        timer.stop()
    _state.update(server=None, thread=None, timer=None)
    App.Console.PrintMessage("Carro MCP: detenido\n")
