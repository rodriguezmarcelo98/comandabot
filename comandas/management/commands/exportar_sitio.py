"""
Exporta el sitio público (portada + páginas legales) como HTML estático a despliegue/sitio/.

    python manage.py exportar_sitio --dominio comandabot.cl

despliegue/sitio/ es el repo git publicado en Render (github.com/rodriguezmarcelo98/comandabot-sitio):
después de exportar, revisa con `git diff` y publica con `git commit` + `git push` dentro de esa carpeta.
Se conservan .git y render.yaml; el resto se regenera.
El panel NO se incluye: los enlaces a /panel/ se quitan de la versión estática.
"""

import re
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.test import RequestFactory, override_settings
from django.urls import resolve

from comandas.sitio import Pagina

PAGINAS = {
    "/": "sitio/inicio.html",
    "/privacidad/": "sitio/privacidad.html",
    "/terminos/": "sitio/terminos.html",
    "/cookies/": "sitio/cookies.html",
    "/encargo-de-datos/": "sitio/encargo.html",
}
# Lo que no se genera y hay que conservar al regenerar la carpeta
CONSERVAR = {".git", "render.yaml"}


def sin_panel(html):
    """Quita los enlaces al panel: en el sitio estático no existe."""
    html = re.sub(r'\s*<a class="ingresar" href="/panel/">.*?</a>', "", html)
    html = re.sub(r'\s*<li><a href="/panel/">Ingresar al panel</a></li>', "", html)
    return re.sub(r'<a href="/panel/">(.*?)</a>', r"\1", html)


class Command(BaseCommand):
    help = "Exporta el sitio público a HTML estático en despliegue/sitio/ (repo publicado en Render)"

    def add_arguments(self, parser):
        parser.add_argument("--dominio", default="comandabot.cl")
        parser.add_argument("--salida", default=str(Path(settings.BASE_DIR) / "despliegue"))

    def handle(self, *args, dominio, salida, **opts):
        sitio = Path(salida) / "sitio"
        sitio.mkdir(parents=True, exist_ok=True)
        for item in sitio.iterdir():
            if item.name in CONSERVAR:
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()

        fabrica = RequestFactory()
        with override_settings(SITIO_URL=f"https://{dominio}", ALLOWED_HOSTS=["*"]):
            for ruta, plantilla in PAGINAS.items():
                # Cada página con su fecha (términos y encargo tienen la suya: ver sitio.py)
                actualizado = resolve(ruta).func.view_initkwargs.get("actualizado", Pagina.actualizado)
                html = render_to_string(plantilla, {"actualizado": actualizado}, request=fabrica.get(ruta))
                destino = sitio / ruta.strip("/") / "index.html"
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_text(sin_panel(html), encoding="utf-8")

        estaticos = Path(settings.BASE_DIR) / "comandas" / "static" / "sitio"
        (sitio / "static" / "sitio").mkdir(parents=True, exist_ok=True)
        shutil.copy(estaticos / "sitio.css", sitio / "static" / "sitio" / "sitio.css")
        shutil.copytree(estaticos / "fuentes", sitio / "static" / "sitio" / "fuentes")

        self.stdout.write(self.style.SUCCESS(f"Listo: {sitio} ({len(PAGINAS)} páginas)"))
        self.stdout.write(f"  Para publicar: cd {sitio} && git add -A && git commit -m '...' && git push")
