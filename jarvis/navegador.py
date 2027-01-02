"""Navegador propio de Jarvis: un Chromium con su perfil, manejado por dentro.

No usa el ratón, el teclado ni el foco del usuario. Corre en la pantalla virtual o,
con `donde = "escritorio"`, en una ventana que i3 manda a otro escritorio."""
import asyncio
import concurrent.futures
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote_plus, unquote, urlparse

from .config import DATOS, Cancelado

PERFIL = DATOS / "navegador"
CLASE = "JarvisFondo"
PROGRAMAS = ("chromium", "google-chrome-stable", "google-chrome", "brave", "vivaldi-stable")
MAX_ARCHIVO = 300 * 1024 * 1024

# Numera lo que se puede usar y devuelve su nombre.
LEER = """(desde) => {
  const ve = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const nombre = e => (e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText) || e.innerText
    || e.placeholder || e.title || e.alt || (e.querySelector && e.querySelector('img[alt]') || {}).alt || e.name || '').replace(/\\s+/g, ' ').trim();
  document.querySelectorAll('[data-jarvis]').forEach(e => e.removeAttribute('data-jarvis'));
  const sel = 'a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=option],[contenteditable=true],summary';
  const res = [];
  for (const e of document.querySelectorAll(sel)) {
    if (res.length >= 400) break;
    if (!ve(e)) continue;
    const t = e.tagName.toLowerCase(), tipo = (e.type || '').toLowerCase();
    const clase = t === 'a' ? 'enlace' : t === 'select' ? 'desplegable'
      : t === 'textarea' || e.isContentEditable || (t === 'input' && !['button','submit','checkbox','radio','image','reset','file'].includes(tipo)) ? (tipo === 'password' ? 'contraseña' : 'campo')
      : tipo === 'checkbox' || tipo === 'radio' ? 'casilla' : 'botón';
    let n = nombre(e); if (!n && (tipo === 'submit' || tipo === 'button')) n = e.value || '';
    if (!n && clase !== 'campo' && clase !== 'contraseña') continue;
    const id = desde + res.length; e.setAttribute('data-jarvis', id);
    res.push({id, tipo: clase, nombre: n.slice(0, 100), href: t === 'a' ? e.href : '', valor: clase === 'campo' ? (e.value || '').slice(0, 60) : ''});
  }
  return {els: res, texto: (document.body ? document.body.innerText : '').replace(/\\n\\s*\\n+/g, '\\n').slice(0, 6000)};
}"""


# Milisegundos desde el último cambio de la página, o 0 si aún se está cargando.
SIN_CAMBIOS = """() => {
  if (!window.__jarvis) {
    window.__jarvis = performance.now();
    new MutationObserver(() => { window.__jarvis = performance.now(); }).observe(document, {subtree: true, childList: true, characterData: true});
  }
  return document.readyState === 'loading' ? 0 : performance.now() - window.__jarvis;
}"""
PESAN = {"document", "script", "xhr", "fetch"}         # las peticiones que pueden traer contenido; fuera imágenes, vídeo y anuncios


def ejecutable(cfg):
    if cfg["programa"]:
        return shutil.which(cfg["programa"])
    return next((r for r in map(shutil.which, PROGRAMAS) if r), None)


def carpeta_descargas():
    try:
        r = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5).stdout.strip()
        if r and Path(r) != Path.home():
            return Path(r)
    except OSError:
        pass
    return next((p for p in (Path.home() / "Descargas", Path.home() / "Downloads") if p.is_dir()), Path.home() / "Descargas")


def nombre_limpio(n, defecto="archivo"):
    n = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", "_", unquote(n or "")).strip(" ._")
    return n[:150] or defecto


def libre(ruta):
    """La misma ruta, o con (2), (3)... si ya existe."""
    r, n = ruta, 2
    while r.exists():
        r, n = ruta.with_name(f"{ruta.stem} ({n}){ruta.suffix}"), n + 1
    return r


class Navegador:
    def __init__(self, cfg, virtual):
        self.cfg, self.virtual = cfg, virtual
        self.loop = None
        self.pw = self.ctx = self.musica_pag = None
        self.abriendo = None
        self.pestanas = 0
        self.prestado = None            # Chromium normal, mientras el usuario inicia sesión
        self.usado = time.time()
        self.lock = threading.Lock()

    # ---- puente entre hilos y asyncio ----
    def corre(self, coro, cancel=None, limite=180):
        with self.lock:
            if not self.loop:
                self.loop = asyncio.new_event_loop()
                threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.usado = time.time()
        f = asyncio.run_coroutine_threadsafe(coro, self.loop)
        fin = time.time() + limite
        while True:
            try:
                return f.result(0.05)
            except concurrent.futures.TimeoutError:
                if f.done():
                    raise RuntimeError("la página tarda demasiado")
                if cancel is not None and cancel.is_set():
                    f.cancel()
                    raise Cancelado()
                if time.time() > fin:
                    f.cancel()
                    raise RuntimeError("la página tarda demasiado")

    async def contexto(self):
        if self.prestado and self.prestado.poll() is None:
            raise RuntimeError("el usuario tiene abierto el navegador de Jarvis para iniciar sesión; que lo cierre")
        if self.ctx:
            return self.ctx
        if not self.abriendo:
            self.abriendo = asyncio.ensure_future(self._abre())
        try:
            return await asyncio.shield(self.abriendo)
        finally:
            if self.abriendo and self.abriendo.done():
                self.abriendo = None

    async def _abre(self):
        from playwright.async_api import async_playwright
        exe = ejecutable(self.cfg)
        if not exe:
            raise RuntimeError("falta Chromium: sudo pacman -S chromium")
        env = dict(os.environ)
        if self.cfg["donde"] == "virtual":
            env = await asyncio.get_running_loop().run_in_executor(None, self.virtual.entorno)
        PERFIL.mkdir(exist_ok=True, mode=0o700)
        if not self.pw:
            self.pw = await async_playwright().start()
        self.ctx = await self.pw.chromium.launch_persistent_context(
            str(PERFIL), executable_path=exe, headless=False, env=env, no_viewport=True, accept_downloads=True,
            chromium_sandbox=os.geteuid() != 0, locale="es-ES",
            args=[f"--class={CLASE}", "--window-size=1500,950", "--no-first-run", "--autoplay-policy=no-user-gesture-required",
                  "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding"])
        self.ctx.on("close", lambda _: self._cerrado())
        self.ctx.set_default_timeout(12000)
        return self.ctx

    def _cerrado(self):
        self.ctx = self.musica_pag = None
        self.pestanas = 0

    async def cierra(self):
        if self.ctx:
            c = self.ctx
            self._cerrado()
            await c.close()

    def descansa(self):
        """Cierra el navegador si lleva un rato sin nada que hacer."""
        if self.ctx and not self.pestanas and not self.musica_pag and time.time() - self.usado > 300:
            self.corre(self.cierra())

    def presta(self, url, env):
        """Abre el mismo perfil en la pantalla del usuario, para que inicie sesión él."""
        exe = ejecutable(self.cfg)
        if not exe:
            return "Falta Chromium: sudo pacman -S chromium"
        if self.pestanas:
            return "Jarvis está usando su navegador; inténtalo cuando termine."
        if self.ctx:
            self.corre(self.cierra())
        PERFIL.mkdir(exist_ok=True, mode=0o700)
        self.prestado = subprocess.Popen(
            [exe, f"--user-data-dir={PERFIL}", "--password-store=basic", "--no-first-run", *(["--no-sandbox"] if os.geteuid() == 0 else []), url],
            env=env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "Inicia sesión donde quieras y cierra esa ventana al acabar."

    # ---- pestañas ----
    async def nueva(self, carpeta=None):
        ctx = await self.contexto()
        p = await ctx.new_page()
        self.pestanas += 1
        p.on("close", lambda _: setattr(self, "pestanas", max(0, self.pestanas - 1)))
        p.bajadas = []
        self._vigila(p)

        async def baja(d):
            destino = libre((carpeta or carpeta_descargas()) / nombre_limpio(d.suggested_filename))
            destino.parent.mkdir(parents=True, exist_ok=True)
            await d.save_as(destino)
            p.bajadas.append(str(destino))
        p.on("download", lambda d: asyncio.ensure_future(baja(d)))
        return p

    @staticmethod
    def _vigila(p):
        """Apunta qué contenido está pidiendo la página, para saber si ha terminado (`_quieta`)."""
        p.pedidas, p.veces = {}, {}

        def pide(r):
            if r.resource_type in PESAN:
                u = r.url.split("?")[0]
                if r.is_navigation_request() and r.frame == p.main_frame:
                    p.pedidas.clear()
                    p.veces.clear()
                p.pedidas[r] = u, time.monotonic()
                p.veces[u] = p.veces.get(u, 0) + 1
        p.on("request", pide)
        for fin in ("requestfinished", "requestfailed"):
            p.on(fin, lambda r: p.pedidas.pop(r, None))

    async def ir(self, p, url):
        if urlparse(url).scheme not in ("http", "https"):
            raise ValueError("solo direcciones http o https")
        try:
            r = await p.goto(url, wait_until="domcontentloaded", timeout=30000)
            if r and "application/pdf" in r.headers.get("content-type", ""):
                return "Es un PDF. Para guardarlo usa web_descargar con su url."
        except Exception as e:
            if "Download is starting" in str(e) or "ERR_ABORTED" in str(e):
                await asyncio.sleep(1.5)
                return "Era un archivo: descargado en " + ", ".join(p.bajadas) if p.bajadas else "Es un archivo; se está descargando"
            raise RuntimeError(str(e).split("\n")[0][:200])
        await self._quieta(p)
        return await self.leer(p)

    @staticmethod
    async def _quieta(p, maximo=2.5, calma=0.35):
        """Espera a que la página termine de pintarse: ni cambia ni espera contenido. «networkidle» no sirve con las que
        preguntan al servidor sin parar (correo, música, chats): agotaba siempre el tiempo."""
        fin, limpia = time.monotonic() + maximo, None
        while (ahora := time.monotonic()) < fin:
            # Lo que se repite cada poco o lleva rato abierto es un sondeo, no contenido que esté por llegar.
            esperando = any(ahora - t < maximo and p.veces.get(u, 0) < 4 for u, t in p.pedidas.values())
            limpia = None if esperando else limpia or ahora
            try:
                quieta = await p.evaluate(SIN_CAMBIOS) >= calma * 1000
            except Exception:               # está cambiando de página
                quieta, limpia = False, None
            if quieta and limpia and ahora - limpia >= calma:
                return
            await asyncio.sleep(0.05)

    async def leer(self, p, buscar="", maximo=110):
        p.els, textos = {}, []
        for marco in p.frames[:8]:
            try:
                r = await marco.evaluate(LEER, len(p.els) + 1)
            except Exception:
                continue
            for e in r["els"]:
                p.els[e["id"]] = (marco, e)
            if r["texto"]:
                textos.append(r["texto"])
        els = [e for _, e in p.els.values()]
        if buscar:
            b = buscar.lower()
            els = [e for e in els if b in e["nombre"].lower() or b in e["href"].lower()]
        texto = "\n".join(textos)
        lineas = [f"{e['id']} {e['tipo']} «{e['nombre']}»" + (f" = «{e['valor']}»" if e["valor"] else "") for e in els[:maximo]]
        if len(els) > maximo:
            lineas.append(f"(y {len(els) - maximo} más: usa buscar)")
        return (f"Página: «{(await p.title())[:100]}» {p.url[:200]}\n--- Texto\n{texto[:2500]}{'…' if len(texto) > 2500 else ''}"
                f"\n--- Elementos\n" + ("\n".join(lineas) or "(ninguno)"))

    @staticmethod
    def elemento(p, n):
        if int(n) not in getattr(p, "els", {}):
            raise ValueError("ese número no existe; usa web_leer")
        return p.els[int(n)]

    async def clic(self, p, n):
        marco, e = self.elemento(p, n)
        ctx, antes = p.context, set(p.context.pages)
        await marco.locator(f'[data-jarvis="{int(n)}"]').first.click(timeout=8000)
        await asyncio.sleep(0.1)        # que le dé tiempo a empezar a pedir lo que sea
        await self._quieta(p)
        nuevas = [x for x in ctx.pages if x not in antes]
        if nuevas:                      # abrió otra pestaña: se sigue en la misma
            url = nuevas[0].url
            await nuevas[0].close()
            if url.startswith("http"):
                return await self.ir(p, url)
        return await self.leer(p)

    async def escribir(self, p, n, texto, intro):
        marco, e = self.elemento(p, n)
        c = marco.locator(f'[data-jarvis="{int(n)}"]').first
        if e["tipo"] == "desplegable":
            await c.select_option(label=texto)
        else:
            await c.fill(texto)
        if intro:
            await c.press("Enter")
            await asyncio.sleep(0.1)
            await self._quieta(p)
            return await self.leer(p)
        return "Escrito"

    async def descargar(self, p, enlaces, carpeta, avance):
        """Baja una lista de direcciones con la sesión de la página. Devuelve (guardados, fallos)."""
        carpeta.mkdir(parents=True, exist_ok=True)
        turno, bien, mal, hechos = asyncio.Semaphore(4), [], [], 0
        reservados = set()

        async def una(url, texto):
            nonlocal hechos
            async with turno:
                try:
                    r = await p.context.request.get(url, headers={"Referer": p.url}, timeout=120000)
                    if not r.ok:
                        raise RuntimeError(f"error {r.status}")
                    if int(r.headers.get("content-length") or 0) > MAX_ARCHIVO:
                        raise RuntimeError("demasiado grande")
                    tipo = r.headers.get("content-type", "")
                    ext = Path(urlparse(url).path).suffix.lower()
                    if "text/html" in tipo and ext not in ("", ".html", ".htm", ".php", ".aspx"):
                        raise RuntimeError("la web devuelve una página, no el archivo (¿hace falta iniciar sesión?)")
                    datos = await r.body()
                    await r.dispose()
                    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)|filename=\"?([^\";]+)", r.headers.get("content-disposition", ""), re.I)
                    n = nombre_limpio((m[1] or m[2]) if m else Path(urlparse(url).path).name, nombre_limpio(texto))
                    if "pdf" in tipo and not n.lower().endswith(".pdf"):
                        n += ".pdf"
                    destino = libre(carpeta / n)
                    while destino in reservados:
                        destino = destino.with_name(f"{destino.stem}_{destino.suffix}")
                    reservados.add(destino)
                    destino.write_bytes(datos)
                    bien.append(destino)
                except Exception as e:
                    mal.append(f"{texto or url}: {str(e).splitlines()[0][:120]}")
                hechos += 1
                avance(hechos, len(enlaces))
        await asyncio.gather(*(una(u, t) for u, t in enlaces))
        return bien, mal

    # ---- música ----
    async def musica(self, consulta):
        """Busca en YouTube Music y reproduce el primer resultado. Devuelve el título."""
        ctx = await self.contexto()
        if not self.musica_pag or self.musica_pag.is_closed():
            self.musica_pag = await ctx.new_page()
        p = self.musica_pag
        await p.goto("https://music.youtube.com/search?q=" + quote_plus(consulta), wait_until="domcontentloaded", timeout=30000)
        if "consent." in p.url:
            await p.get_by_role("button", name=re.compile("rechazar todo|reject all", re.I)).first.click()
        enlace = p.locator('a[href*="watch?v="]').first
        await enlace.wait_for(state="attached", timeout=15000)
        await p.goto("https://music.youtube.com/" + (await enlace.get_attribute("href")).split("music.youtube.com/")[-1].lstrip("/"),
                     wait_until="domcontentloaded", timeout=30000)
        if "/sorry/" in p.url:
            raise RuntimeError("Google pide comprobar que no eres un robot: ábrelo tú con «jarvis navegador»")
        for _ in range(40):
            if await self._suena(p):
                # Más baja que la voz de Jarvis, que ya no puede subir más.
                await p.evaluate("() => { const m = document.querySelector('#movie_player'); if (m && m.setVolume) m.setVolume(40); else document.querySelector('video').volume = 0.4; }")
                return await self.cancion()
            await asyncio.sleep(0.5)
        raise RuntimeError("YouTube Music no arranca; puede que pida iniciar sesión (jarvis navegador)")

    @staticmethod
    async def _suena(p):
        return await p.evaluate("() => { const v = document.querySelector('video'); return !!v && !v.paused && v.currentTime > 0.3; }")

    async def cancion(self):
        t = await self.musica_pag.evaluate("() => { const m = navigator.mediaSession.metadata; return m ? [m.title, m.artist] : null; }")
        return " de ".join(filter(None, t)) if t else (await self.musica_pag.title()).replace(" - YouTube Music", "")

    async def mando(self, accion):
        p = self.musica_pag
        if not p or p.is_closed():
            return None
        if accion == "cierra":
            self.musica_pag = None
            await p.close()
        elif accion in ("pausa", "sigue"):
            await p.evaluate("a => { const v = document.querySelector('video'); a === 'pausa' ? v.pause() : v.play(); }", accion)
        else:
            await p.locator(".next-button" if accion == "siguiente" else ".previous-button").first.click(timeout=5000)
            await asyncio.sleep(1.5)
            return await self.cancion()
        return "hecho"
