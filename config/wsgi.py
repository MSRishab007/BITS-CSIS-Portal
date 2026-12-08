import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_wsgi_application()


def _accept_prefixed_paths(app):
    """With URL_PREFIX=/assets the web server may forward requests either with
    the prefix removed (/purchases/) or kept (/assets/purchases/), depending on
    how its proxy_pass line is written. Accept both: drop a leading prefix so
    Django always sees /purchases/ (links still get /assets from
    FORCE_SCRIPT_NAME)."""
    from django.conf import settings

    prefix = getattr(settings, "URL_PREFIX", "")
    if not prefix:
        return app

    def wrapped(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == prefix or path.startswith(prefix + "/"):
            environ["PATH_INFO"] = path[len(prefix):] or "/"
        return app(environ, start_response)

    return wrapped


application = _accept_prefixed_paths(application)
