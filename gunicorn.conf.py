# gunicorn settings for the Divyanubhuti CRM (used by Docker and VPS installs)
import os

bind = os.environ.get("BIND", "0.0.0.0:8000")
workers = int(os.environ.get("WEB_WORKERS", "2"))     # SQLite: keep this small (2-3)
threads = int(os.environ.get("WEB_THREADS", "4"))
worker_class = "gthread"
timeout = 300                 # big SOP video / lead file uploads
graceful_timeout = 30
max_requests = 2000           # recycle workers now and then
max_requests_jitter = 200
accesslog = "-"
errorlog = "-"
forwarded_allow_ips = "*"     # only the proxy can reach the app (see docker-compose.yml)
limit_request_line = 8190
