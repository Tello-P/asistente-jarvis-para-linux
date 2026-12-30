"""Servidor MCP mínimo (stdio): reenvía las herramientas al demonio de Jarvis."""
import json
import os
import sys

from .cliente import pide


def atiende(m):
    met = m.get("method")
    if met == "initialize":
        return {"protocolVersion": m["params"].get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "jarvis", "version": "1"}}
    if met == "ping":
        return {}
    if met == "tools/list":
        return {"tools": pide({"op": "herramientas", "papel": os.environ.get("JARVIS_PAPEL", "coordinador")})["herramientas"]}
    if met == "tools/call":
        r = pide({"op": "usar", "token": os.environ.get("JARVIS_TOKEN"), "nombre": m["params"]["name"],
                  "args": m["params"].get("arguments", {})}, espera=3700)
        c = [{"type": "text", "text": r.get("texto") or r.get("error") or ""}]
        if r.get("imagen"):
            c.append({"type": "image", "data": r["imagen"], "mimeType": "image/jpeg"})
        return {"content": c, "isError": "error" in r}
    return None


def main():
    for linea in sys.stdin:
        if not linea.strip():
            continue
        m = json.loads(linea)
        if "id" not in m:
            continue
        try:
            r = atiende(m)
            sal = {"result": r} if r is not None else {"error": {"code": -32601, "message": "no existe"}}
        except Exception as e:
            sal = {"error": {"code": -32000, "message": f"Jarvis no responde: {e}"}}
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], **sal}), flush=True)


if __name__ == "__main__":
    main()
