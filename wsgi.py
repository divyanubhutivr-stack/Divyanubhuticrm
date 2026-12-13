"""
WSGI entry point for production servers.

    gunicorn -c gunicorn.conf.py wsgi:app          (Docker / VPS)
    PythonAnywhere: point the WSGI file at this module (see DEPLOY.md)

Production defaults are set here; anything already in the environment wins.
"""
import os

os.environ.setdefault("CRM_HTTPS", "1")          # the site must be served over https
os.environ.setdefault("CRM_PROXY_COUNT", "1")    # one reverse proxy in front (Caddy / nginx / PythonAnywhere)
os.environ["CRM_DEMO"] = "0"                     # the website never runs password-free demo mode

from app import app  # noqa: E402

application = app    # name PythonAnywhere / mod_wsgi look for
